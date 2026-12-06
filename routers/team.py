"""
Team(多智能体)任务路由
作用: team模块的两个接口:
    1. 任务历史列表
    2. 流式执行团队任务
"""
import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core.deps import get_current_user
from db.session import get_db
from schemas.common import ajax_success
from schemas.team import RunTeamBody
from services import team_service
from services.llm_client import LLMServiceError

router = APIRouter(prefix="/api/team", dependencies=[Depends(get_current_user)])


def _sse(payload: dict) -> str:
    """
    dict -> 一帧SSE文本
    """
    # data前缀 + JSON正文 + 空行(\n\n)收尾 = SSE协议里规定的一个完整帧
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/tasks", summary="团队任务历史列表")
def list_tasks(db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    return ajax_success(data=team_service.list_tasks(db, login_user["userId"]))


@router.post("/run", summary="执行团队任务(流式)")
def run(body: RunTeamBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    流式执行多智能体团队任务: SSE协议
    """
    user_id = login_user["userId"]

    task = team_service.create_task(db, user_id, body.task)
    task_id = task["id"]

    def sse():
        # 内部生成器: 引擎帧 -> SSE帧的翻译官, 同时负责各种收尾落库
        sent = []  # 已下发的报告增量

        try:
            for item in team_service.run_team_stream(body.task, body.temperature):
                t = item["type"]
                if t == "team":
                    # 团队帧: 引擎的第一帧, 前端拿它画成员条
                    yield _sse({"team": {"workers": item["workers"]}})
                elif t == "route":
                    # 派单帧: 调度员点将, 前端画一张派单卡
                    yield _sse({"route": {"roundNo": item["roundNo"], "next": item["next"],
                                          "instruction": item["instruction"]}})
                elif t == "member":
                    # 完工帧: 工人交作业, 前端画一张产出卡(trace是工具调用痕迹)
                    yield _sse({"member": {"roundNo": item["roundNo"], "worker": item["worker"],
                                           "content": item["content"], "trace": item["trace"],
                                           "elapsedMs": item["elapsedMs"]}})
                elif t == "delta":
                    # 报告增量帧: 撰写员的打字机
                    sent.append(item["content"])
                    yield _sse({"delta": item["content"]})
                elif t == "done":
                    # 结束帧: 先落库(报告全文+协作实录+账单), 再把总账下发给前端
                    # 口径与单智能体页一致: done是布尔旗标, 账单/耗时/任务id平铺在帧里
                    team_service.save_result(db, task_id, user_id, transcript=item["transcript"],
                                             result=item["content"], status="done",
                                             tokens=item["usage"].get("total_tokens"),
                                             elapsed_ms=item["elapsedMs"])
                    yield _sse({"done": True, "taskId": task_id, "usage": item["usage"],
                                "elapsedMs": item["elapsedMs"]})
                elif t == "error":
                    # 引擎内错误(断流/熔断): 实录与半截报告落库
                    team_service.save_result(db, task_id, user_id, transcript=item.get("transcript"),
                                             result=item.get("result") or "".join(sent), status="failed")
                    yield _sse({"error": item["error"]})
        except LLMServiceError as e:
            # 流已开, 统一JSON回不去了: error帧带人话, 半截内容落库(状态failed)
            team_service.save_result(db, task_id, user_id, result="".join(sent), status="failed")
            yield _sse({"error": e.message})
        except GeneratorExit:
            # 客户端断开(点了停止/关页面): 半截内容尽量落库, 安静退出
            team_service.save_result(db, task_id, user_id, result="".join(sent), status="failed")
            raise

    return StreamingResponse(sse(), media_type="text/event-stream")
