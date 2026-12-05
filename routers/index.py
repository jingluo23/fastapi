"""
首页路由
"""
import time

from fastapi import APIRouter
from starlette.responses import StreamingResponse

from core import logger
from schemas.common import ajax_success
from services import llm_client

# 创建一个路由对象(一个路由对象就代表一个接口)
router = APIRouter()


@router.get("/")
def home():
    logger.info("有人访问了首页")
    # 接口要返回的内容
    return "你好呀, 恭喜你成功启动了后端~"


@router.get("/", summary="后端首页")
def home():
    logger.info("有人访问了首页")

    # 接口要返回的内容
    return "你好呀, 恭喜你成功启动了后端~"


@router.get("/api/llm/ping", summary="大模型连通性测试")
def llm_ping():
    """
    大模型连通性测试接口(改走llm_client服务层)
    路由从此只管"收发", 大模型的事情全部交给服务层
    """
    result = llm_client.chat(
        # 直接传OpenAI风格的dict消息, 转换成LangChain对象是服务层内部应该干的事情
        [{"role": "user", "content": "用一句话介绍你自己"}],
        # 连通性测试用不到深度思考, 关掉思考模式: 又快又省
        thinking=False,
    )

    # 返回 回答 + 账单 + 耗时, 给排查问题使用
    return ajax_success(data={
        "reply": result["content"], # 模型的回答正文
        "usage": result["usage"], # token账单(进/出/合计/思考)
        "elapsedMs": result["elapsed_ms"], # 耗时; 服务层蛇形命名在这里转换成前端习惯的驼峰命名
    })


@router.get("/api/llm/sse-demo", summary="SSE演示")
def sse_demo():
    """
    每秒推一个数字, 共5个
    """
    def numbers():
        for i in range(1, 6):
            time.sleep(1)
            yield f"data: {i}\n\n"

    return StreamingResponse(numbers(), media_type="text/event-stream")