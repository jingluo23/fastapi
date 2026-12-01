"""
LLM客户端服务
作用: 封装ChatOpenAI的调用, 是全项目统一的大模型入口
所有业务代码只跟它打交道, 不直接碰ChatOpenAI(分层思想)
"""


class LLMServiceError(Exception):
    """
    LLM服务异常
    作用: 把各种底层报错翻译成一句人话, 后续由全局异常处理器接住并返回给前端
    """

    def __init__(self, message: str):
        # 把这句人话存到异常的对象身上, 之后全局异常处理器取它返回给前端
        self.message = message
