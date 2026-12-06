"""
LLM客户端服务
作用: 封装ChatOpenAI的调用, 是全项目统一的大模型入口
所有业务代码只跟它打交道, 不直接碰ChatOpenAI(分层思想)
"""
import json
import time

from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
# LangChain版的大模型客户端, 底层会把我们的调用翻译成HTTP请求发给DeepSeek
from langchain_openai import ChatOpenAI
from langchain_openai.chat_models.base import OpenAIAPIError, OpenAIConnectionError, OpenAIRateLimitError, \
    OpenAITimeoutError, OpenAIAuthenticationError, OpenAIInvalidRequestError
from openai import LengthFinishReasonError

from core import logger
from core.config import settings


class LLMServiceError(Exception):
    """
    LLM服务异常
    作用: 把各种底层报错翻译成一句人话, 后续由全局异常处理器接住并返回给前端
    """

    def __init__(self, message: str):
        # 把这句人话存到异常的对象身上, 之后全局异常处理器取它返回给前端
        self.message = message


# 全项目统一的助力模型(默认模型, 以后如果要换模型, 只改这一行)
DEFAULT_MODEL = "deepseek-flash"
# 首次对话超时时间(秒): 模型生成完整回答通常几秒钟, 30秒留足余量又不至于干等
DEFAULT_TIMEOUT = 30
# 出了这些错值得再次尝试(临时性的故障): 限流429/超时/断连6/服务端错误5xx
RETRYABLE_ERRORS = (OpenAIAPIError, OpenAIConnectionError, OpenAIRateLimitError, OpenAITimeoutError)
# 最多重试次数(加上首次尝试, 一共3次机会)
MAX_RETRIES = 2


def _create_client(temperature: float, max_tokens: int, thinking: bool) -> ChatOpenAI:
    """
    创建大模型客户端
    """
    return ChatOpenAI(
        # 用哪个模型: 引用上面的常量, 以后换模型只改那一行
        model=DEFAULT_MODEL,
        # 钥匙从配置中读进来, 绝不写死在代码里
        api_key=settings.deepseek_api_key,
        # 大模型的服务地址: DeepSeek提供的OpenAI兼容接口
        base_url=settings.deepseek_base_url,
        # 随机性: 原样转传调用方给的值
        temperature=temperature,
        # 超时时间(秒): 到点没反应就放弃, 不让用户干瞪眼
        timeout=DEFAULT_TIMEOUT,
        # 关掉SDK自带的内层重试(默认也重试2次): 重试策略统一由本服务层负责, 避免双层叠加
        max_retries=0,
        # deepseek专属的私有参数: 思考模式的开关
        extra_body={
            "max_tokens": max_tokens,
            "thinking": {"type": "enabled" if thinking else 'disabled'}
        }
    )


# 将OpenAI风格的角色名转换为LangChain版的消息类
_MESSAGE_CLASSES = {
    "system": SystemMessage,  # 系统设定: 给AI立的规矩
    "user": HumanMessage,  # 用户说的话
    "assistant": AIMessage  # AI说的话
}


def _to_lc_messages(messages: list[dict]) -> list:
    """
    把OpenAI风格dict消息转换成LangChain版的消息对象
    """
    result = []  # 装转换结果的篮字
    for m in messages:
        # 拿角色名查花名册: "user"能查到HumanMessage, 拼错了查出来就是None
        cls = _MESSAGE_CLASSES.get(m.get("role"))
        if cls is None:
            # 如果碰到脏数据, 直接拦下
            raise LLMServiceError(f"消息角色不合法: {m.get('role')}(只允许 system/user/assistant)")
        # 现场造一个消息对象丢进篮子里; content缺失时给空字符串进行兜底, 防止报KeyError
        result.append(cls(content=m.get("content", "")))

    return result


def chat(messages: list[dict], temperature: float = 0.7, max_tokens: int = 8000, thinking: bool = True) -> dict:
    """
    非流式对话: 发一组消息, 等完整答案会拉
    """
    # 发车前的三件准备: 造客户端 -> 转换消息格式 -> 按下秒表
    llm = _create_client(temperature, max_tokens, thinking)  # 1.造一个专属客户端
    lc_messages = _to_lc_messages(messages)  # 2. dict消息转换成对应的对象
    start = time.perf_counter()  # 3.秒表归零

    last_error = None  # 小本本: 记住最后一次失败的异常, 全军覆没时使用它
    # 一共敲三次门: 第一次调用 + 两次重试调用
    for attempt in range(1 + MAX_RETRIES):
        try:
            resp = llm.invoke(lc_messages)  # 发请求
            break  # 成功拿到回答, 跳出重试循环
        except OpenAIAuthenticationError:
            raise LLMServiceError("大模型认证失败, 请检查大模型密钥相关配置")
        except RETRYABLE_ERRORS as e:
            last_error = e  # 把这次失败的异常记到小本本上
            if attempt < MAX_RETRIES:  # 后面还有重试机会, 才值得等
                # 指数退避: 第一次重试等2秒, 第二次等4秒, 避免连环敲人家的门
                wait = 2 ** (attempt + 1)
                # 日志留痕
                logger.warning(f"LLM调用失败(第{attempt + 1} 次尝试), {wait}秒后重试: {type(e).__name__}")
                time.sleep(wait)  # 原地睡 wait 秒
    else:
        # 循环正常走完才执行 => 重试耗尽仍然失败
        raise LLMServiceError(f"大模型服务暂时不可用(已重试{MAX_RETRIES}次: {type(last_error).__name__})")

    # 秒表暂停: 结束时刻 - 开始时刻 = 秒数, *1000换成毫秒, 通过round取整
    elapsed_ms = round((time.perf_counter() - start) * 1000)
    # token统计(这次调用花了多少token)
    usage = resp.usage_metadata or {}
    # 输出token的细分账目
    output_details = usage.get("output_token_details") or {}

    return {
        # 回答正文: 用户最终看到的文字
        "content": resp.content,
        # 账单: 这次调用烧了多少token
        "usage": {
            "input_tokens": usage.get("input_tokens", 0),  # 我们发出去的字数
            "output_tokens": usage.get("output_tokens", 0),  # 模型写出来的字数
            "total_tokens": usage.get("total_tokens", 0),  # 前两者之和, 对账用
            "thinking_tokens": output_details.get("reasoning", 0)  # 思考用到的token
        },
        # 这次调用从发出到收工的总耗时(毫秒)
        "elapsed_ms": elapsed_ms
    }


def chat_stream(messages: list[dict], temperature: float = 0.7, max_tokens: int = 8000, thinking: bool = True):
    """
    流式对话: 模型一边生成一边返回
    """
    # 发车前的三件准备: 造客户端 -> 转换消息格式 -> 按下秒表
    llm = _create_client(temperature, max_tokens, thinking)  # 1.造一个专属客户端
    lc_messages = _to_lc_messages(messages)  # 2. dict消息转换成对应的对象
    start = time.perf_counter()  # 3.秒表归零
    parts = []  # 列表收集增量, 结束时join成全文
    usage = {}  # 等账单统计完之后装到token统计里

    try:
        # stream(): 流式, 每来一个chunk循环体就跑一趟
        # stream_usage=True: 让账单跟着流式一起下发
        for chunk in llm.stream(lc_messages, stream_usage=True):
            if chunk.content:
                parts.append(chunk.content)
                yield {"type": "delta", "content": chunk.content}

            if chunk.usage_metadata:
                usage = chunk.usage_metadata
    except OpenAIAuthenticationError:
        # 密钥不对的话, 翻译成人话立即抛出
        raise LLMServiceError("大模型认证失败, 请检查密钥配置")
    except RETRYABLE_ERRORS as e:
        # 中途断流: 已收到的增量收不回来, 把半截内容交给调用方处置(落盘 + 提示), 而不是抛出异常裸断
        yield {
            "type": "interrupted",
            "content": "".join(parts),
            "error": f"大模型流式调用中断: {type(e).__name__}"
        }

        return

    # 秒表暂停: 结束时刻 - 开始时刻 = 秒数, *1000换成毫秒, 通过round取整
    elapsed_ms = round((time.perf_counter() - start) * 1000)
    # 输出token的细分账目
    output_details = usage.get("output_token_details") or {}
    yield {
        "type": "done",
        "content": "".join(parts),  # 所有的增量无缝拼接成完整回答
        "usage": {
            "input_tokens": usage.get("input_tokens", 0),  # 我们发出去的字数
            "output_tokens": usage.get("output_tokens", 0),  # 模型写出来的字数
            "total_tokens": usage.get("total_tokens", 0),  # 前两者之和, 对账用
            "thinking_tokens": output_details.get("reasoning", 0)  # 思考用到的token
        },
        "elapsed_ms": elapsed_ms
    }


def structured_chat(messages: list[dict], schema, temperature: float = 0.3, max_tokens: int = 2048,
                    thinking: bool = False, method: str = "json_mode") -> dict:
    """
    结构化对话: 要求模型按schema输出JSON, 并解析成对象
    与chat()的关键区别: 网络失败走异常(服务不可用), 解析失败走字段(留给调用方兜底)
    注意: json_mode模式下DeepSeek要求提示词里必须出现"json"字样, 否则平台直接400
    """
    # with_structured_output三件事: 绑定response_format -> 拿到输出后解析 -> 校验成schema对象
    # include_raw=True: 把原始AIMessage一起带回来(账单和原文都在它身上)
    structured_llm = _create_client(temperature, max_tokens, thinking).with_structured_output(
        schema, method=method, include_raw=True
    )
    lc_messages = _to_lc_messages(messages)  # dict消息转换成对应的对象
    start = time.perf_counter()  # 秒表归零

    last_error = None  # 小本本: 记住最后一次失败的异常, 全军覆没时使用它
    result = None  # 装成功的结果
    for attempt in range(1 + MAX_RETRIES):
        try:
            result = structured_llm.invoke(lc_messages)  # 发请求
            break  # 成功拿到结果, 跳出重试循环
        except OpenAIAuthenticationError:
            raise LLMServiceError("大模型认证失败, 请检查大模型密钥相关配置")
        except OpenAIInvalidRequestError as e:
            # 请求本身被平台拒绝(如提示词缺json字样/json_schema不支持): 重试也没用, 直接翻译抛出
            raise LLMServiceError(f"结构化输出请求被平台拒绝: {str(e)[:200]}")
        except LengthFinishReasonError as e:
            # 输出被max_tokens截断, JSON注定不完整: SDK带着半截内容抛出
            # 翻译成与"解析失败"同命的字段返回, 半截内容和账单照常交给调用方(走兜底修复)
            comp = e.completion  # 被截断的完整响应对象
            return {
                "parsed": None,  # 没能解析出对象
                "raw_content": comp.choices[0].message.content,  # 半截JSON(修复的原料)
                "parsing_error": "输出被max_tokens截断, JSON不完整",
                "finish_reason": "length",
                # 截断分支走的是openai SDK的账单对象, 字段名是prompt/completion口径
                "usage": {
                    "input_tokens": comp.usage.prompt_tokens,
                    "output_tokens": comp.usage.completion_tokens,
                    "total_tokens": comp.usage.total_tokens,
                    "thinking_tokens": 0
                },
                "elapsed_ms": round((time.perf_counter() - start) * 1000)
            }
        except RETRYABLE_ERRORS as e:
            last_error = e  # 把这次失败的异常记到小本本上
            if attempt < MAX_RETRIES:  # 后面还有重试机会, 才值得等
                wait = 2 ** (attempt + 1)  # 指数退避: 2秒/4秒
                logger.warning(f"结构化调用失败(第{attempt + 1} 次尝试), {wait}秒后重试: {type(e).__name__}")
                time.sleep(wait)  # 原地睡 wait 秒
    else:
        # 循环正常走完才执行 => 重试耗尽仍然失败
        raise LLMServiceError(f"大模型服务暂时不可用(已重试{MAX_RETRIES}次: {type(last_error).__name__})")

    # 正常路径: 从结果里拆出三样东西
    raw = result["raw"]  # 原始AIMessage(账单/原文/结束原因都在)
    parsed = result["parsed"]  # 解析并校验通过的对象; 失败时是None
    parsing_error = result["parsing_error"]  # 解析失败的原因; 成功时是None
    # token统计(这次调用花了多少token) - LangChain口径
    usage = raw.usage_metadata or {}
    output_details = usage.get("output_token_details") or {}

    return {
        # 校验通过的对象; 解析/校验失败时为None(不抛异常, 由调用方决定怎么兜底)
        "parsed": parsed,
        # 模型输出的原始文本: 就算解析失败也留着, 它是兜底修复的原料
        "raw_content": raw.content,
        # 解析失败的人话原因; 成功时为None
        "parsing_error": str(parsing_error) if parsing_error else None,
        # stop=正常收尾 / length=被截断 / content_filter=被内容过滤
        "finish_reason": raw.response_metadata.get("finish_reason", ""),
        "usage": {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "thinking_tokens": output_details.get("reasoning", 0)
        },
        "elapsed_ms": round((time.perf_counter() - start) * 1000)
    }


def chat_with_tools(lc_messages: list, tolls: list, temperature: float = 0.0, max_tokens: int = 8000) -> dict:
    """
    工具对话: 把工具说明书随着请求发给请求, 拿回工具集名称或者直接回答
    """
    llm = _create_client(temperature, max_tokens, thinking=False)  # 造一个专属客户端
    bound_llm = llm.bind_tools(tolls) if tolls else llm
    start = time.perf_counter()  # 秒表归零

    last_error = None  # 创建一个小本本: 记住最后一次失败的异常

    for attempt in range(1 + MAX_RETRIES):
        try:
            resp = bound_llm.invoke(lc_messages)  # 发送请求
            break  # 成功拿到回答, 跳出重试循环
        except OpenAIAuthenticationError:
            raise LLMServiceError("大模型认证失败, 请检查密钥相关配置")
        except RETRYABLE_ERRORS as e:
            last_error = e  # 把这次失败的异常记到小本本上
            if attempt < MAX_RETRIES:  # 后面还有重试机会, 才值得等
                wait = 2 ** (attempt + 1)  # 指数退避: 2秒/4秒
                logger.warning(f"结构化调用失败(第{attempt + 1} 次尝试), {wait}秒后重试: {type(e).__name__}")
                time.sleep(wait)  # 原地睡 wait 秒
    else:
        # 循环正常走完才执行 => 重试耗尽仍然失败
        raise LLMServiceError(f"大模型服务暂时不可用(已重试{MAX_RETRIES}次: {type(last_error).__name__})")

    # 花了多少毫秒时间
    elapsed_ms = round((time.perf_counter() - start) * 1000)
    usage = resp.usage_metadata or {}
    output_details = usage.get("output_token_details") or {}

    # 空列表 = 没找到要使用的工具, 模型就直接用正文回答(content就是正文回答)
    tool_calls = [{"name": tc["name"], "args": tc["args"], "id": tc["id"]}
                  for tc in (resp.tool_calls or [])]

    return {
        # 正文
        "content": resp.content,
        # 点菜单
        "tool_calls": tool_calls,
        "ai_msg": resp,
        "usage": {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "thinking_tokens": output_details.get("reasoning", 0)
        },
        "elapsed_ms": elapsed_ms
    }


def chat_with_tools_stream(lc_messages: list, tolls: list, temperature: float = 0.0, max_tokens: int = 8000):
    """
    工具对话(流式): 一边生成一边返回
    流式下模型的"点菜单"不是一次给全, 而是切成碎片逐段送达
    设计取舍: 流式工具调用不做中途重试, 失败时直接抛出, 让前端感知后重新提问
    """
    llm = _create_client(temperature, max_tokens, thinking=False)  # 造一个专属客户端
    bound_llm = llm.bind_tools(tolls) if tolls else llm  # 绑定工具
    start = time.perf_counter()  # 秒表归零

    parts = []  # 正文收集器, 结束时直接join成全文
    # 碎片收集盒
    slots = {}
    usage = {}

    try:
        for chunk in bound_llm.stream(lc_messages, stream_usage=True):
            # 1. 点菜单碎片: 按照index归位拼接
            for tcc in (chunk.tool_call_chunks or []):
                slot = slots.setdefault(tcc["index"], {"id": "", "name": "", "args": ""})
                slot["id"] += tcc.get("id") or ""  # 回执单号: 只在第一片出现
                slot["name"] += tcc.get("name") or ""  # 菜名: 只在第一片出现
                slot["args"] += tcc.get("args") or ""  # 参数json: 一片片挤过来

            # 2. 正文增量: 工具轮一般没有正文; 有的话就照常吐给前端
            if chunk.content:
                parts.append(chunk.content)
                yield {"type": "delta", "content": chunk.content}

            if chunk.usage_metadata:
                usage = chunk.usage_metadata
    except OpenAIAuthenticationError:
        # 密钥不对
        raise LLMServiceError("大模型认证失败, 请检查密钥配置")

    # 流结束: 把收纳盒里的碎片按照序号拼接成完整的点菜单
    tool_calls = []
    for index in sorted(slots):
        slot = slots[index]
        try:
            # 将参数JSON文本 -> dict(挤牙膏拼接回来的json字符串此刻才完整可解析)
            args = json.loads(slot["args"] or "{}")
        except json.JSONDecodeError:
            args = {}  # 理论上不会发生; 要是发生了直接给一个空参数, 让执行层职级报错回传
        tool_calls.append({"name": slot["name"], "args": args, "id": slot["id"]})

    elapsed_ms = round((time.perf_counter() - start) * 1000)
    output_details = usage.get("output_token_details") or {}
    yield {
        "type": "done",
        "content": "".join(parts),
        "tool_calls": tool_calls,
        "usage": {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "thinking_tokens": output_details.get("reasoning", 0)
        },
        "elapsed_ms": elapsed_ms
    }


async def achat_with_tools_stream(lc_messages: list, tolls: list, temperature: float = 0.0, max_tokens: int = 8000):
    """
    工具对话(异步流式)
    与同步版的区别:
    1. 本身是异步生成器, 用async for消费(普通生成器的for在它身上用不了)
    2.底层调用astream(异步流式), 带带模型吐字时不会卡死整个事件循环
    为什么必须有它: MCP客户端是天生异步的, MCP整个工具循环只能住在异步的世界里
        设计取舍: 流式工具调用不做中途重试, 失败时直接抛出, 让前端感知后重新提问
    """
    llm = _create_client(temperature, max_tokens, thinking=False)  # 造一个专属客户端
    bound_llm = llm.bind_tools(tolls) if tolls else llm  # 绑定工具
    start = time.perf_counter()  # 秒表归零

    parts = []  # 正文收集器, 结束时直接join成全文
    # 碎片收集盒
    slots = {}
    usage = {}

    try:
        async for chunk in bound_llm.astream(lc_messages, stream_usage=True):
            # 1. 点菜单碎片: 按照index归位拼接
            for tcc in (chunk.tool_call_chunks or []):
                slot = slots.setdefault(tcc["index"], {"id": "", "name": "", "args": ""})
                slot["id"] += tcc.get("id") or ""  # 回执单号: 只在第一片出现
                slot["name"] += tcc.get("name") or ""  # 菜名: 只在第一片出现
                slot["args"] += tcc.get("args") or ""  # 参数json: 一片片挤过来

            # 2. 正文增量: 工具轮一般没有正文; 有的话就照常吐给前端
            if chunk.content:
                parts.append(chunk.content)
                yield {"type": "delta", "content": chunk.content}
            if chunk.usage_metadata:
                usage = chunk.usage_metadata
    except OpenAIAuthenticationError:
        # 密钥不对
        raise LLMServiceError("大模型认证失败, 请检查密钥配置")

    # 流结束: 把收纳盒里的碎片按照序号拼接成完整的点菜单
    tool_calls = []
    for index in sorted(slots):
        slot = slots[index]
        try:
            # 将参数JSON文本 -> dict(挤牙膏拼接回来的json字符串此刻才完整可解析)
            args = json.loads(slot["args"] or "{}")
        except json.JSONDecodeError:
            args = {}  # 理论上不会发生; 要是发生了直接给一个空参数, 让执行层职级报错回传
        tool_calls.append({"name": slot["name"], "args": args, "id": slot["id"]})

    elapsed_ms = round((time.perf_counter() - start) * 1000)
    output_details = usage.get("output_token_details") or {}
    yield {
        "type": "done",
        "content": "".join(parts),
        "tool_calls": tool_calls,
        "usage": {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "thinking_tokens": output_details.get("reasoning", 0)
        },
        "elapsed_ms": elapsed_ms
    }
