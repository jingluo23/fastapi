"""
Agent任务路由
作用: agent模块的两个接口:
    1. 任务历史列表
    2. 流式执行任务
"""
import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core.deps import get_current_user
from db.session import get_db
from schemas.agent import RunAgentBody
from schemas.common import ajax_success
from services import agent_service
from services.llm_client import LLMServiceError

router = APIRouter(prefix="/api/agent", dependencies=[Depends(get_current_user)])


def _sse(payload: dict) -> str:
    """
    dict -> 一帧SSE文本
    """
    # data前缀 + JSON正文 + 空行(\n\n)收尾" = SSE协议里的规定的一个完整帧
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/tasks", summary="任务历史列表")
def list_tasks(db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    return ajax_success(data=agent_service.list_tasks(db, login_user["userId"]))


@router.post("/run", summary="执行任务(流式)")
def run(body: RunAgentBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    流式执行Agent任务: SSE协议
    """
    user_id = login_user["userId"]

    task = agent_service.create_task(db, user_id, body.task)
    task_id = task["id"]

    def sse():
        # 内部生成器: 引擎帧 -> SSE帧的翻译官, 同时负责各种收尾落库
        sent = []  # 已下发的报告增量

        try:
            for item in agent_service.run_agent_stream(body.task, body.temperature):
                t = item["type"]
                if t == "plan":
                    # 计划帧: 引擎的第一帧, 前端拿它画出整张计划时间线
                    yield _sse({"plan": {"goal": item["goal"], "steps": item["steps"]}})
                elif t == "step_start":
                    # 步骤开始帧: 前端把该步骤图标换成转圈圈
                    yield _sse({"stepStart": item["stepNo"]})
                elif t == "step_done":
                    # 步骤完成帧
                    yield _sse({"stepDone": {"stepNo": item["stepNo"], "ok": item["ok"],
                                             "result": item["result"], "elapsedMs": item["elapsedMs"]}})
                elif t == "replan":
                    # 重规划帧
                    yield _sse({"replan": {"reason": item["reason"], "steps": item["steps"]}})
                elif t == "delta":
                    # 报告增量帧
                    sent.append(item["content"])
                    yield _sse({"delta": item["content"]})
                elif t == "done":
                    # 结束帧: 先落库(报告全文+最终快照+账单), 再把总账下发给前端
                    # 口径与聊天页一致: done是布尔旗标, 账单/耗时/任务id平铺在帧里
                    agent_service.save_result(db, task_id, user_id, plan=item["plan"], result=item["content"],
                                              status="done", tokens=item["usage"].get("total_tokens"),
                                              elapsed_ms=item["elapsedMs"])
                    yield _sse({"done": True, "taskId": task_id, "usage": item["usage"],
                                "elapsedMs": item["elapsedMs"]})
                elif t == "error":
                    # 引擎内错误
                    agent_service.save_result(db, task_id, user_id, plan=item["plan"],
                                              result=item.get("result") or "".join(sent), status="failed")
                    yield _sse({"error": item["error"]})
        except LLMServiceError as e:
            # 流已开, 统一JSON回不去了: error帧带人话, 半截内容落库(状态failed)
            agent_service.save_result(db, task_id, user_id, result="".join(sent), status="failed")
            yield _sse({"error": e.message})
        except GeneratorExit:
            # 客户端断开(点了停止/关页面): 半截内容尽量落库, 安静退出
            agent_service.save_result(db, task_id, user_id, result="".join(sent), status="failed")
            raise

    return StreamingResponse(sse(), media_type="text/event-stream")
