"""
Harness(智能体运行时)任务路由
作用: harness模块的四个接口:
    1. 任务历史列表
    2. 流式执行任务(首发开档)
    3. 流式审批(批准/拒绝后从闸门复活)
    4. 流式断点续跑(翻检查点接着跑)
"""
import json

from fastapi import Depends, APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core.deps import get_current_user
from core.exception_handler import ServiceError
from db.session import get_db
from schemas.common import ajax_success
from schemas.harness import ApproveBody, ResumeBody, RunHarnessBody
from services import harness_service
from services.llm_client import LLMServiceError

router = APIRouter(prefix="/api/harness", dependencies=[Depends(get_current_user)])


def _sse(payload: dict) -> str:
    """
    dict -> 一帧SSE文本
    """
    # data前缀 + JSON正文 + 空行(\n\n)收尾 = SSE协议里规定的一个完整帧
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/tasks", summary="任务历史列表")
def list_tasks(db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    return ajax_success(data=harness_service.list_tasks(db, login_user["userId"]))


def _sse_pipeline(db: Session, user_id: int, task_id: int, engine) -> "object":
    """
    引擎帧 -> SSE帧的翻译官(三个流式接口共用同一套翻译和落库收尾)
    帧协议七种: harness工具清单 / agent轮次 / tool工具实况 / approval审批单 /
               approvalDone审批回执 / delta回答增量 / waiting等签字 / done交账 / error出错
    """
    sent = []  # 已下发的回答增量

    try:
        for item in engine:
            t = item["type"]
            if t == "harness":
                # 工具清单帧: 引擎的第一帧, 前端拿它画工具条(带敏感标记)
                yield _sse({"harness": {"tools": item["tools"]}})
            elif t == "agent":
                # 轮次帧: 新一轮思考开始, 前端画一张思考卡
                yield _sse({"agent": {"roundNo": item["roundNo"]}})
            elif t == "tool":
                # 工具帧: 一道菜出锅, 前端画一张工具卡
                yield _sse({"tool": {"roundNo": item["roundNo"], "name": item["name"],
                                     "args": item["args"], "result": item["result"],
                                     "sensitive": item["sensitive"]}})
            elif t == "approval":
                # 审批单帧: 图停在闸门前, 前端亮审批卡(批准/拒绝按钮)
                yield _sse({"approval": {"roundNo": item["roundNo"], "toolCalls": item["toolCalls"]}})
            elif t == "approval_done":
                # 审批回执帧: 人的决定已生效, 前端给审批卡盖章
                yield _sse({"approvalDone": {"roundNo": item["roundNo"], "approved": item["approved"],
                                             "reason": item["reason"]}})
            elif t == "delta":
                # 回答增量帧: 打字机
                sent.append(item["content"])
                yield _sse({"delta": item["content"]})
            elif t == "waiting":
                # 等签字帧: 流到此为止, 任务停在审批闸门(状态waiting_approval, 检查点已存档)
                harness_service.save_result(db, task_id, user_id, transcript=item["transcript"],
                                            result=item.get("result") or "".join(sent) or None,
                                            status="waiting_approval",
                                            tokens=(item.get("usage") or {}).get("total_tokens"),
                                            elapsed_ms=item.get("elapsedMs"))
                yield _sse({"waiting": True, "taskId": task_id, "usage": item.get("usage") or {},
                            "elapsedMs": item.get("elapsedMs")})
            elif t == "done":
                # 结束帧: 先落库(回答全文+实录+账单), 再把总账下发给前端
                harness_service.save_result(db, task_id, user_id, transcript=item["transcript"],
                                            result=item["content"], status="done",
                                            tokens=item["usage"].get("total_tokens"),
                                            elapsed_ms=item["elapsedMs"])
                yield _sse({"done": True, "taskId": task_id, "usage": item["usage"],
                            "elapsedMs": item["elapsedMs"]})
            elif t == "error":
                # 引擎内错误(断流/熔断): 实录与半截回答落库
                harness_service.save_result(db, task_id, user_id, transcript=item.get("transcript"),
                                            result=item.get("result") or "".join(sent) or None,
                                            status="failed")
                yield _sse({"error": item["error"]})
    except LLMServiceError as e:
        # 流已开, 统一JSON回不去了: error帧带人话, 半截内容落库(状态failed)
        harness_service.save_result(db, task_id, user_id, result="".join(sent) or None, status="failed")
        yield _sse({"error": e.message})
    except GeneratorExit:
        # 客户端断开(点了停止/关页面): 故意不落failed!
        # 任务此刻很可能正停在审批闸门, 检查点已把"等签字"存进档, 状态保留running,
        # 前端历史里点"继续执行"就能凭thread_id把它救回来 -- 这正是Harness的招牌能力
        raise


@router.post("/run", summary="执行任务(流式, 首发开档)")
def run(body: RunHarnessBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    流式首发: 接单(发存档卡号) -> 开图跑任务
    """
    user_id = login_user["userId"]
    # 接单: 落running状态的单, 拿到任务id和存档卡号(thread_id)
    task = harness_service.create_task(db, user_id, body.task)
    engine = harness_service.run_harness_stream(body.task, task["threadId"])

    return StreamingResponse(_sse_pipeline(db, user_id, task["id"], engine),
                             media_type="text/event-stream")


@router.post("/approve", summary="审批(流式, 从闸门复活)")
def approve(body: ApproveBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    流式审批: 人的决定装进Command(resume), 图从闸门前那一格检查点复活接着跑
    """
    user_id = login_user["userId"]
    # 前置校验(开流前抛出, 统一JSON返回): 单子要存在, 且确实停在审批闸门
    task_row = harness_service.get_task(db, body.task_id, user_id)
    if task_row is None:
        raise ServiceError("任务不存在")

    if task_row.status != "waiting_approval":
        raise ServiceError("该任务当前不在等待审批状态")

    engine = harness_service.approve_harness_stream(task_row, body.approved, body.reason)

    return StreamingResponse(_sse_pipeline(db, user_id, task_row.id, engine),
                             media_type="text/event-stream")


@router.post("/resume", summary="断点续跑(流式, 翻检查点接着跑)")
def resume(body: ResumeBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    流式续跑: 凭存档卡号翻检查点 -- 停在闸门的重新弹审批卡, 停在半路的直接接着跑
    """
    user_id = login_user["userId"]
    # 前置校验: 完成单/失败单没有续跑的意义, 只救running和waiting_approval的单
    task_row = harness_service.get_task(db, body.task_id, user_id)
    if task_row is None:
        raise ServiceError("任务不存在")

    if task_row.status not in ("running", "waiting_approval"):
        raise ServiceError("该任务已结束, 无需续跑")

    engine = harness_service.recover_harness_stream(task_row)

    return StreamingResponse(_sse_pipeline(db, user_id, task_row.id, engine),
                             media_type="text/event-stream")
