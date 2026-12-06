"""
DeepResearch 研究路由
作用: 提供研究报告的流式执行接口与历史接口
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
from schemas.research import RunResearchBody
from services import research_service
from services.llm_client import LLMServiceError
from services.web_search_client import SearchServiceError

# 研究路由组: 统一前缀与登录校验
router = APIRouter(prefix="/api/research", dependencies=[Depends(get_current_user)])


def _sse(payload: dict) -> str:
    """
    dict -> 一帧SSE文本
    """
    # data前缀 + JSON正文 + 空行收尾 = 一个完整的SSE帧
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/tasks", summary="研究报告历史")
def list_tasks(db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    当前用户的研究历史, 最新的排最前
    """
    # 统一包成成功响应返回
    return ajax_success(data=research_service.list_reports(db, login_user["userId"]))


def _sse_pipeline(db: Session, user_id: int, report_id: int, engine):
    """
    引擎帧 -> SSE帧的翻译器: 同时负责任务落库
    帧类型: plan规划 / collect采集 / read精读 / reflect反思 /
           write开始写作 / delta写作增量 / done完成 / error错误
    """
    # 规划帧快照: 落库时写进 plan 字段
    plan_snapshot = None

    try:
        # 逐帧消费引擎输出
        for item in engine:
            # 当前帧类型
            t = item["type"]
            if t == "plan":
                # 规划帧: 报告标题与章节大纲
                plan_snapshot = {"title": item["title"], "sections": item["sections"]}
                yield _sse({"plan": plan_snapshot})
            elif t == "collect":
                # 采集帧: 轮次/章节/检索词/候选网页
                yield _sse({"collect": {"roundNo": item["roundNo"], "sectionNo": item["sectionNo"],
                                        "sectionTitle": item["sectionTitle"],
                                        "queries": item["queries"], "items": item["items"]}})
            elif t == "read":
                # 精读帧: 章节材料的成败与字数
                yield _sse({"read": {"roundNo": item["roundNo"], "sectionNo": item["sectionNo"],
                                     "items": item["items"]}})
            elif t == "reflect":
                # 反思帧: 缺口清单与原因
                yield _sse({"reflect": {"roundNo": item["roundNo"], "gaps": item["gaps"],
                                        "reason": item["reason"]}})
            elif t == "write":
                # 开始写作帧: 当前章节
                yield _sse({"write": {"sectionNo": item["sectionNo"], "title": item["title"]}})
            elif t == "delta":
                # 写作增量帧: 带章节序号, 前端按章节拼接
                yield _sse({"delta": {"sectionNo": item["sectionNo"], "content": item["content"]}})
            elif t == "done":
                # 完成帧: 先落库(大纲+轨迹+报告+账单), 再交总账
                research_service.save_result(
                    db, report_id, user_id, plan=plan_snapshot, transcript=item["transcript"],
                    report=item["content"], status="done",
                    tokens=item["usage"].get("total_tokens"), elapsed_ms=item["elapsedMs"])
                # 完成帧带上报告全文与来源列表, 前端无需再拉一次历史
                yield _sse({"done": True, "taskId": report_id, "report": item["content"],
                            "citations": item["transcript"]["citations"],
                            "usage": item["usage"], "elapsedMs": item["elapsedMs"]})
            elif t == "error":
                # 引擎内错误(没有采到资料/搜索接口故障): 任务标记失败
                research_service.save_result(db, report_id, user_id, plan=plan_snapshot, status="failed")
                yield _sse({"error": item["error"]})
    except LLMServiceError as e:
        # 流已开启, 只能通过error帧告知前端
        research_service.save_result(db, report_id, user_id, plan=plan_snapshot, status="failed")
        yield _sse({"error": e.message})
    except SearchServiceError as e:
        # 搜索异常兜底(引擎内已兜住大半)
        research_service.save_result(db, report_id, user_id, plan=plan_snapshot, status="failed")
        yield _sse({"error": e.message})
    except ServiceError as e:
        # 业务异常兜底
        research_service.save_result(db, report_id, user_id, plan=plan_snapshot, status="failed")
        yield _sse({"error": e.message})
    except GeneratorExit:
        # 用户停止或关闭页面: 任务标记为失败
        try:
            research_service.save_result(db, report_id, user_id, plan=plan_snapshot, status="failed")
        except Exception as e:
            # 会话可能已随请求关闭, 这里只记日志, 不影响断开流程
            logger.warning(f"研究报告断流落库失败: {e}")
        raise


@router.post("/run", summary="执行DeepResearch(流式)")
def run(body: RunResearchBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    """
    流式研究: 创建报告 -> 规划/采集/反思/写作/组装 -> 边跑边发帧
    """
    user_id = login_user["userId"]
    # 先建 planning 任务, 保证历史里能看到本次研究
    report = research_service.create_report(db, user_id, body.topic)
    # 创建引擎生成器, 真正执行在流水线启动之后
    engine = research_service.run_research_stream(db, report["id"], user_id, body.topic)

    # 以SSE流式返回, 帧由翻译器逐个产出
    return StreamingResponse(_sse_pipeline(db, user_id, report["id"], engine),
                             media_type="text/event-stream")
