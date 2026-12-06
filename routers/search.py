"""
AI搜索路由
作用: 提供AI搜索的流式执行接口与搜索历史接口
"""
import json

from fastapi import Depends, APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core import logger
from core.deps import get_current_user
from core.exception_handler import ServiceError
from db.session import get_db
from schemas.common import ajax_success
from schemas.search import RunSearchBody
from services import search_service
from services.llm_client import LLMServiceError
from services.web_search_client import SearchServiceError

# AI搜索路由组: 统一前缀与登录校验
router = APIRouter(prefix="/api/search", dependencies=[Depends(get_current_user)])


def _sse(payload: dict) -> str:
    """
    dict -> 一帧SSE文本
    """
    # data前缀 + JSON正文 + 空行收尾 = 一个完整的SSE帧
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/tasks", summary="AI搜索历史")
def list_tasks(db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    当前用户的搜索历史, 最新的排最前
    """
    # 统一包成成功响应返回
    return ajax_success(data=search_service.list_tasks(db, login_user["userId"]))


def _sse_pipeline(db: Session, user_id: int, task_id: int, engine):
    """
    引擎帧 -> SSE帧的翻译器: 同时负责任务落库
    帧类型: understand理解 / search搜索 / read精读 /
           delta回答增量 / done完成 / error错误
    """
    sent = []  # 已下发的回答增量, 断流时用于保存半截答案

    try:
        # 逐帧消费引擎输出
        for item in engine:
            # 当前帧类型
            t = item["type"]
            if t == "understand":
                # 理解帧: 是否搜索/搜索词/时效窗口/理由
                yield _sse({"understand": {"needSearch": item["needSearch"], "query": item["query"],
                                           "freshDays": item["freshDays"], "reason": item["reason"]}})
            elif t == "search":
                # 搜索帧: 实际搜索词与候选网页列表
                yield _sse({"search": {"query": item["query"], "items": item["items"]}})
            elif t == "read":
                # 精读帧: 精读名单的成败与字数
                yield _sse({"read": {"items": item["items"]}})
            elif t == "delta":
                # 回答增量帧
                sent.append(item["content"])
                yield _sse({"delta": item["content"]})
            elif t == "done":
                # 完成帧: 先落库(轨迹+回答+账单), 再交总账
                search_service.save_result(
                    db, task_id, user_id, transcript=item["transcript"], answer=item["content"],
                    status="done", tokens=item["usage"].get("total_tokens"),
                    elapsed_ms=item["elapsedMs"])
                yield _sse({"done": True, "taskId": task_id, "usage": item["usage"],
                            "elapsedMs": item["elapsedMs"]})
            elif t == "error":
                # 引擎内错误(搜索接口故障): 保存已收到的一半回答
                search_service.save_result(db, task_id, user_id, answer="".join(sent) or None,
                                           status="failed")
                yield _sse({"error": item["error"]})
    except LLMServiceError as e:
        # 流已开启, 只能通过error帧告知前端
        search_service.save_result(db, task_id, user_id, answer="".join(sent) or None, status="failed")
        yield _sse({"error": e.message})
    except SearchServiceError as e:
        # 精读等环节抛出的搜索异常(引擎内已兜住大半, 这里统一捕获兜底)
        search_service.save_result(db, task_id, user_id, answer="".join(sent) or None, status="failed")
        yield _sse({"error": e.message})
    except ServiceError as e:
        # 业务异常兜底
        search_service.save_result(db, task_id, user_id, answer="".join(sent) or None, status="failed")
        yield _sse({"error": e.message})
    except GeneratorExit:
        # 用户停止或关闭页面: 任务标记为失败并保留半截答案
        try:
            search_service.save_result(db, task_id, user_id, answer="".join(sent) or None,
                                       status="failed")
        except Exception as e:
            # 会话可能已随请求关闭, 这里只记日志, 不影响断开流程
            logger.warning(f"AI搜索断流落库失败: {e}")
        raise


@router.post("/run", summary="执行AI搜索(流式)")
def run(body: RunSearchBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    流式AI搜索: 创建任务 -> 理解/搜索/精读/合成 -> 边跑边发帧
    """
    user_id = login_user["userId"]
    # 先建running任务, 保证历史里能看到本次搜索
    task = search_service.create_task(db, user_id, body.question)
    # 创建引擎生成器, 真正执行在流水线启动之后
    engine = search_service.run_search_stream(db, body.question)

    # 以SSE流式返回, 帧由翻译器逐个产出
    return StreamingResponse(_sse_pipeline(db, user_id, task["id"], engine),
                             media_type="text/event-stream")
