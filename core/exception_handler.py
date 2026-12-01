"""
全局异常处理
"""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from loguru import logger
from schemas.common import ajax_error
# 引入AI服务的专属异常, 注册成专属的"翻译官"处理器
from services.llm_client import LLMServiceError
from starlette.exceptions import HTTPException as StarletteHTTPException


class ServiceError(Exception):
    """
    业务异常
    作用: 业务逻辑中主动抛出(比如"用户名已存在")
    """

    def __init__(self, message: str):
        self.message = message


def register_exception_handlers(app: FastAPI):
    @app.exception_handler(ServiceError)
    async def handle_service_error(request: Request, exc: ServiceError):
        """
        处理业务异常
        比如: 用户名已存在、密码错误等预期之内的问题
        返回: {code: 500, msg: 错误信息}
        """
        logger.info(f"业务异常: {exc.message}")
        return JSONResponse(status_code=200, content=ajax_error(exc.message))

    @app.exception_handler(LLMServiceError)
    async def handle_llm_service_error(request: Request, exc: LLMServiceError):
        """
        处理LLM服务异常
        比如: API KEY错误 限流重试耗尽 网络不同
        返回: {code: 503, msg: 错误信息}{前端拦截器发现code不是200, 会自动弹出msg}
        """
        # AI出故障非常显眼: 用warning级别, 在日志海里一眼就能定位到它
        logger.warning(f"LLM服务异常: {exc.message}")
        # HTTP状态码仍然是200(阶段0的约定: 前端只认body里的code), 业务code使用503
        # 503 = "我暂时不可用, 依赖的AI服务出现了状况", 而不是"我自己写错了"(500)
        return JSONResponse(status_code=200, content=ajax_error(exc.message, code=503))

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException):
        """
        处理HTTP异常(比如认证依赖中抛出的401)
        返回: {code: 状态码, msg: 错误信息}
        """
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.status_code, "msg": str(exc.detail)}
        )
