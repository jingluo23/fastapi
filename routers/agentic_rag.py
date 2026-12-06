"""
AgenticRAG 智能检索路由
作用: 提供智能检索的流式执行接口与任务历史接口
"""
import json

from fastapi import Depends, APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core import logger
from core.deps import get_current_user
from core.exception_handler import ServiceError
from db.session import get_db
from schemas.agentic_rag import RunAgenticRagBody
from schemas.common import ajax_success
from services import agentic_rag_service
from services.llm_client import LLMServiceError

# 智能检索路由组: 统一前缀与登录校验
router = APIRouter(prefix="/api/agentic-rag", dependencies=[Depends(get_current_user)])


def _sse(payload: dict) -> str:
    """
    dict -> 一帧SSE文本
    """
    # data前缀 + JSON正文 + 空行收尾 = 一个完整的SSE帧
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/tasks", summary="智能检索历史")
def list_tasks(db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    当前用户的智能检索历史, 最新的排最前
    """
    # 统一包成成功响应返回
    return ajax_success(data=agentic_rag_service.list_tasks(db, login_user["userId"]))


def _sse_pipeline(db: Session, user_id: int, task_id: int, engine):
    """
    引擎帧 -> SSE帧的翻译器: 同时负责任务落库
    帧类型: meta知识库清单 / analyze分析 / retrieve检索 / grade评估 / rewrite改写 /
           delta回答增量 / done完成 / error错误
    """
    sent = []  # 已下发的回答增量, 断流时用于保存半截答案

    try:
        # 逐帧消费引擎输出
        for item in engine:
            # 当前帧类型
            t = item["type"]
            if t == "meta":
                # 首帧: 可用知识库清单, 前端据此渲染知识库多选
                yield _sse({"meta": {"kbs": item["kbs"], "auto": item["auto"]}})
            elif t == "analyze":
                # 分析帧: 是否需要检索、选中了哪些库、首轮查询
                yield _sse({"analyze": {"needRetrieval": item["needRetrieval"],
                                        "kbNames": item["kbNames"], "query": item["query"]}})
            elif t == "retrieve":
                # 检索帧: 本轮查询与命中的证据摘要
                yield _sse({"retrieve": {"roundNo": item["roundNo"], "query": item["query"],
                                         "items": item["items"]}})
            elif t == "grade":
                # 评估帧: 资料是否足够、缺什么
                yield _sse({"grade": {"roundNo": item["roundNo"], "sufficient": item["sufficient"],
                                      "missing": item["missing"]}})
            elif t == "rewrite":
                # 改写帧: 下一轮使用的查询
                yield _sse({"rewrite": {"roundNo": item["roundNo"], "query": item["query"]}})
            elif t == "delta":
                # 回答增量帧
                sent.append(item["content"])
                yield _sse({"delta": item["content"]})
            elif t == "done":
                # 完成帧: 先落库(轨迹+回答+账单), 再交总账
                agentic_rag_service.save_result(
                    db, task_id, user_id, transcript=item["transcript"], answer=item["content"],
                    status="done", tokens=item["usage"].get("total_tokens"),
                    elapsed_ms=item["elapsedMs"])
                yield _sse({"done": True, "taskId": task_id, "usage": item["usage"],
                            "elapsedMs": item["elapsedMs"]})
            elif t == "error":
                # 引擎内错误(兜底): 保存已收到的一半回答
                agentic_rag_service.save_result(db, task_id, user_id, answer="".join(sent) or None,
                                                status="failed")
                yield _sse({"error": item["error"]})
    except LLMServiceError as e:
        # 流已开启, 只能通过 error 帧告知前端
        agentic_rag_service.save_result(db, task_id, user_id, answer="".join(sent) or None, status="failed")
        yield _sse({"error": e.message})
    except ServiceError as e:
        # 业务异常(如知识库不存在)
        agentic_rag_service.save_result(db, task_id, user_id, answer="".join(sent) or None, status="failed")
        yield _sse({"error": e.message})
    except GeneratorExit:
        # 用户停止或关闭页面: 本阶段没有断点续跑, 任务标记为失败并保留半截答案
        try:
            agentic_rag_service.save_result(db, task_id, user_id, answer="".join(sent) or None,
                                            status="failed")
        except Exception as e:
            # 会话可能已随请求关闭, 这里只记日志, 不影响断开流程
            logger.warning(f"智能检索断流落库失败: {e}")
        raise


@router.post("/run", summary="执行智能检索(流式)")
def run(body: RunAgenticRagBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    流式智能检索: 创建任务 -> 开图执行 -> 边跑边发帧
    """
    user_id = login_user["userId"]
    # 先建 running 任务, 保证历史里能看到本次检索
    task = agentic_rag_service.create_task(db, user_id, body.question, body.kb_ids)
    # 创建引擎生成器, 真正执行在图构建之后
    engine = agentic_rag_service.run_agentic_rag_stream(db, body.question, body.kb_ids)
    # 以SSE流式返回, 帧由翻译器逐个产出

    return StreamingResponse(_sse_pipeline(db, user_id, task["id"], engine),
                             media_type="text/event-stream")
