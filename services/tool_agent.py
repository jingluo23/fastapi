"""
工具调用循环引擎
"""
import time

from langchain_core.messages import ToolMessage, AIMessage

from services import tool_registry, llm_client

# 工具最多执行几轮(一轮可以点多道菜)
MAX_TOOL_STEPS = 5

# 证据链里参数/结果只留前120个字, 防止刷屏
_TRACE_LIMIT = 120


def _execute_tool(name: str, args: dict) -> str:
    """
    执行单个工具: 查花名册 -> 调用 ->  结果转文本
    铁律: 工具出错了不上抛异常! 翻译成一句人话返回--网络断了才是系统故障
    工具算错了只是"这道菜没有做成", 把原因告诉模型, 模型会自己向用户圆场(道歉/换个方法)
    """
    # 1.查花名册: 模型报的菜名查不到 = 模型幻觉了一个不存在的工具
    tool = tool_registry.TOOL_MAP.get(name)
    if tool is None:
        # 也把现有菜单念给它听, 下一轮多半就改成真菜名(工具名)了
        names = ", ".join(tool_registry.TOOL_MAP.keys())
        return f"工具执行失败: 没有叫\"{name}\"的工具(可用工具: {names})"

    # 2.调用工具
    try:
        result = tool.invoke(args)
        return str(result)  # 统一转成文本(工具都返回str, 这行是双保险)
    except Exception as e:
        return f"工具执行失败: {type(e).__name__}: {e}"


def _merge_usage(base: dict, extra: dict) -> dict:
    """
    账单累加: 一次工具循环可能调用好几轮模型(点菜轮+说话轮), 账要合起来算
    """
    for key in ("input_tokens", "output_tokens", "total_tokens", "thinking_tokens"):
        base[key] = base.get(key, 0) + extra.get(key, 0)  # 没有就当0(第一轮base是一个空字典)

    return base


def _cut(text: str, limit: int = _TRACE_LIMIT) -> str:
    """
    证据链专用截断: 超长文本只保留前limit个字符 + 省略号, 防止刷屏
    """
    text = str(text)

    return text[:limit] + "..." if len(text) > limit else text


def ask_once(messages: list[dict], temperature: float = 0.0) -> dict:
    """
    最小两段式--一问 -> (可能)点一次菜 -> 最终回答
    """
    # 第1步: dict消息转换成lc对象(工具循环里的通用起手式)
    lc_messages = llm_client._to_lc_messages(messages)

    # 第2步: 第一次问模型(带着菜单)--它可能点菜, 也可能直接回答
    r = llm_client.chat_with_tools(lc_messages, tool_registry.TOOL_LIST, temperature=temperature)
    trace = []  # 证据链小本本

    # 没点菜: 模型直接回答了, 一步到位
    if not r["tool_calls"]:
        return {"content": r["content"], "trace": trace, "usage": r["usage"], "elapsed_ms": r["elapsed_ms"]}

    # 第3步: 点了菜 -> 先把点菜单原样记进历史
    lc_messages.append(r["ai_msg"])

    # 逐道菜做出来装进ToolMessage上菜(id要和点菜单配对, 模型靠它对号入座)
    for tc in r["tool_calls"]:
        result = _execute_tool(tc["name"], tc["args"])
        lc_messages.append(ToolMessage(content=result, tool_call_id=tc["id"]))
        trace.append(f"调用 {tc['name']}({_cut(tc['args'])}) -> {_cut(result)}")

    # 第4步: 带着工具结果再问一次--这一次模型看着真实数据说话
    final = llm_client.chat_with_tools(lc_messages, tool_registry.TOOL_LIST, temperature=temperature)

    return {
        "content": final["content"],
        "trace": trace,
        "usage": _merge_usage(r["usage"], final["usage"]),
        "elapsed_ms": r["elapsed_ms"] + final["elapsed_ms"]
    }


def run_tool_loop(messages: list[dict], temperature: float | None = None) -> dict:
    """
    工具调用循环(非流式):  一个问题驱动模型反复去"点菜-做菜-上菜", 直到它开口给出最终回答
    退出只有三条路: 1.模型不再点菜(正常) 2.步数超限熔断 3.系统故障, 原样上抛
    """
    # 第1步: dict消息转换成lc对象(工具循环里的通用起手式)
    lc_messages = llm_client._to_lc_messages(messages)

    # 结果骨架
    result = {
        "content": "",  # 最终回答
        "trace": [],  # 证据链
        "usage": {},  # 账单
        "elapsed_ms": 0,  # 耗时
        "steps": 0  # 实际执行了几轮工具
    }
    start = time.perf_counter()  # 总秒表
    step = 0  # 工具轮数计数器

    while True:
        # 步骤1: 问模型(带菜单)--它要么点菜(tool_calls非空), 要么直接说话(content有货)
        r = llm_client.chat_with_tools(
            lc_messages, tool_registry.TOOL_LIST,
            **({"temperature": temperature} if temperature is not None else {})
        )
        result["usage"] = _merge_usage(result["usage"], r["usage"])  # 本轮账单入账

        # 步骤2: 没点菜 = 模型已经给出了最终回答, 收工回家
        if not r["tool_calls"]:
            result["content"] = r["content"]
            result["steps"] = step
            result["elapsed_ms"] = round((time.perf_counter() - start) * 1000)

            return result

        # 步骤3: 点了菜 -> 步数+1, 先过保险丝再开工
        step += 1
        if step > MAX_TOOL_STEPS:
            # 熔断: 模型点菜停不下来的(死循环), 强行收工并且老实交代
            result["content"] = (f"抱歉, 本次任务需要连续调用工具超过{MAX_TOOL_STEPS}轮, "
                                 "已强制停止以控制成本, 请换个更具体的问题试试")
            result["steps"] = step - 1
            result["trace"].append(f"熔断: 工具轮数超过{MAX_TOOL_STEPS}, 强制收工")
            result["elapsed_ms"] = round((time.perf_counter() - start) * 1000)

            return result

        # 步骤4: 点菜单也要原样记进历史
        lc_messages.append(r["ai_msg"])

        # 步骤5: 逐道菜执行
        for tc in r["tool_calls"]:
            result_text = _execute_tool(tc["name"], tc["args"])
            lc_messages.append(ToolMessage(content=result_text, tool_call_id=tc["id"]))
            result["trace"].append(f"第{step}轮 {tc['name']}({_cut(tc['args'])}) -> {_cut(result_text)}")

        # 步骤6: 回到步骤1接着问--模型看着上来的菜决定: 再点? 还是开口说话?


def run_tool_loop_stream(messages: list[dict], temperature: float | None = None) -> dict:
    """
    工具调用循环(流式):  与run_tool_loop同款流程, 区别是一边[跑一边发帧
    特点: 工具轮没有正文可流(模型在点菜), 所以delta只会出现在最后一轮; 工具实况可以用tool帧补位
    """
    # 第1步: dict消息转换成lc对象(工具循环里的通用起手式)
    lc_messages = llm_client._to_lc_messages(messages)
    trace = []  # 证据链
    usage = {}  # 全程账单
    step = 0  # 工具轮计数

    while True:
        # 步骤1: 流式问模型--本轮要么吐正文, 要么吐点菜单
        final = None  # 本轮的done帧
        for item in llm_client.chat_with_tools_stream(lc_messages, tool_registry.TOOL_LIST,
                                                      **(
                                                      {"temperature": temperature} if temperature is not None else {})):
            if item["type"] == "delta":
                # 正文增量: 直接转发给前端(只有最终回答轮才会走到这里)
                yield item
            else:
                final = item  # 暂存帧, 循环外再处理
                usage = _merge_usage(usage, item["usage"])  # 本轮账单入账

        # 步骤2: 没点菜 = 这是最终回答轮, 发送收工帧收摊
        if not final["tool_calls"]:
            yield {
                "type": "done",
                "content": final["content"],
                "usage": usage,
                "trace": trace,
                "steps": step
            }

            return

        # 步骤3: 点了菜 -> 步数+1, 过保险丝
        step += 1
        if step > MAX_TOOL_STEPS:
            # 熔断
            yield {"type": "error",
                   "error": f"工具调用超过{MAX_TOOL_STEPS}轮, 已熔断停止(请换个更具体的问题)"
                   }

            return

        # 步骤4: 点菜单回填历史--流式拿不到现成的AIMessage, 现场直接重建一个
        rebuilt_calls = [{"name": tc["name"], "args": tc["args"], "id": tc["id"], "type": "tool_call"} for tc in
                         final["tool_calls"]]
        lc_messages.append(AIMessage(content=final["content"], tool_calls=rebuilt_calls))

        # 步骤5: 逐道菜执行
        for tc in final["tool_calls"]:
            result_text = _execute_tool(tc["name"], tc["args"])
            lc_messages.append(ToolMessage(content=result_text, tool_call_id=tc["id"]))
            trace.append(f"第{step}轮 {tc['name']}({_cut(tc['args'])}) -> {_cut(result_text)}")
            # 工具实况帧: name/args/result三件套, 前端渲染成工具卡片
            yield {"type": "tool", "name": tc["name"], "args": tc["args"], "result": result_text}

        # 步骤6: 回到步骤1--模型看着上来的菜决定: 再点? 还是开口说话?
