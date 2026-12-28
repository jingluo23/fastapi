"""
MCP工具循环引擎
作用: 链接MCP工具服务器拿菜单, 驱动模型"点菜-做菜-上次"直到给出最终回答
"""
import asyncio
import queue
import threading
import time
import warnings
from pathlib import Path

# langchain.mcp 目前是beta状态, 导入时会打一条"beta告警"
# 这里临时屏蔽它, 等langchain.mcp转正后删除这段即可
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message=".*is in beta.*", category=DeprecationWarning)
    from langchain.mcp import MCPAdapter
from langchain_core.messages import AIMessage, ToolMessage

from services import llm_client
from services.tool_agent import _merge_usage, MAX_TOOL_STEPS, _cut

# 工具服务器脚本的绝对路径
_SERVER_SCRIPT = Path(__file__).resolve().parents[2] / "mcp_servers" / "tools_server.py"


def _to_text(result) -> str:
    """
    MCP工具返回值规整成纯文本
    适配器吐回来的不是字符串, 而是MCP口径的内容块列表
    [{ 'type': 'text', 'text': '2026-10-03...' }, ....]
    MCP允许一次返回多块, 并且还能夹带图像等非文本块
    我们的三件套工具都只返回文本, 把所有text块的正文拼接即可
    """
    if isinstance(result, list):
        parts = [b.get("text", "") for b in result if isinstance(b, dict) and b.get("type") == "text"]
        if parts:
            return "\n".join(parts)  # 多块用换行拼接(单块就是它自己)
    return str(result)  # 兜底: 不是列表或者列表没text块, 直接转文本


async def _execute_mcp_tool(tool_map: dict, name: str, args: dict) -> str:
    """
    执行单个MCP工具: 查菜单 -> 远程调用 ->  结果转文本
    铁律: 工具出错了不上抛异常! 翻译成一句人话返回--网络断了才是系统故障
    工具算错了只是"这道菜没有做成", 把原因告诉模型, 模型会自己向用户圆场(道歉/换个方法)
    """
    # 1.查菜单: 模型报的菜名查不到 = 模型幻觉了一个不存在的工具
    tool = tool_map.get(name)
    if tool is None:
        # 也把现有菜单念给它听, 下一轮多半就改成真菜名(工具名)了
        names = ", ".join(tool_map.keys())
        return f"工具执行失败: 没有叫\"{name}\"的工具(可用工具: {names})"
    # 2.远程调用: 请求穿越MCP链接发给工具服务器, 等它做完把结果送回来
    try:
        result = await tool.ainvoke(args)
        return _to_text(result)  # 统一转成文本
    except Exception as e:
        return f"工具执行失败: {type(e).__name__}: {e}"


async def run_mcp_tool_loop_stream(messages: list[dict], temperature: float | None = None) -> dict:
    """
    MCP工具循环引擎(流式)
    """
    # 第一步: dict消息转换成lc对象(工具循环里的通用起手式)
    lc_messages = llm_client._to_lc_messages(messages)
    trace = []  # 证据链
    usage = {}  # 全程账单
    step = 0  # 工具轮计数
    start = time.perf_counter()  # 总秒表

    # 第二步: 连接工具服务器
    async with MCPAdapter(_SERVER_SCRIPT) as adapter:
        # 拿菜单: 返回的是lc工具对象列表, 可以直接bind给模型, 也可以ainvoke调用
        tools = await adapter.list_tools()
        # 按名字键所有
        tool_map = {t.name: t for t in tools}

        while True:
            # 步骤1: 异步流式问模型(带菜单)--要么吐这那个文, 要么吐点菜单
            final = None  # 本轮的none帧
            tool_kwargs = {"temperature": temperature} if temperature is not None else {}
            async for item in llm_client.achat_with_tools_stream(lc_messages, tools,
                                                                 **tool_kwargs):
                if item["type"] == "delta":
                    # 正文增量: 直接转发给消费端(只有最终回答轮才会走到这里)
                    yield item
                else:
                    final = item  # 暂存帧, 循环外再处理
                    usage = _merge_usage(usage, item["usage"])  # 本轮账单入账

            # 步骤2: 没点菜 = 这是最终回答轮, 发送收工帧收摊(elapsed_ms与tool_agent循环口径一致)
            if not final["tool_calls"]:
                yield {
                    "type": "done",
                    "content": final["content"],
                    "usage": usage,
                    "trace": trace,
                    "steps": step,
                    "elapsed_ms": round((time.perf_counter() - start) * 1000)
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

            # 步骤4: 点菜单也要原样记进历史--流式拿不到现成的AImessage, 现场直接重建一个
            rebuilt_calls = [{"name": tc["name"], "args": tc["args"], "id": tc["id"], "type": "tool_call"} for tc in
                             final["tool_calls"]]
            lc_messages.append(AIMessage(content=final["content"], tool_calls=rebuilt_calls))

            # 步骤5: 逐道菜远程执行(请求发往MCP服务器, 厨房不在本线程了)
            for tc in final["tool_calls"]:
                result_text = await _execute_mcp_tool(tool_map, tc["name"], tc["args"])
                lc_messages.append(ToolMessage(content=result_text, tool_call_id=tc["id"]))
                trace.append(f"第{step}轮 {tc['name']}({_cut(tc['args'])}) -> {_cut(result_text)}")
                # 工具实况帧: name/args/result三件套, 前端渲染成工具卡片
                yield {"type": "tool", "name": tc["name"], "args": tc["args"], "result": result_text, "source": "mcp"}

            # 步骤6: 回到步骤1--模型看着上来的菜决定: 再点? 还是开口说话?


def run_mcp_tool_loop_stream_bridge(messages: list[dict], temperature: float | None = None):
    """
    同步桥: 把异步生成器的帧搬运给同步消费端(普通生成器)
    """
    # 线程安全传送带: 生产者和消费者隔着它交换帧
    q = queue.Queue()
    # 哨兵: 一个独一无二的对象, 生产结束的暗号
    _END = object()

    # 生产者: 在自己的后台线程里把整台async引擎跑完, 产出的帧全部送上传送带
    def producer():
        async def engine():
            # 逐帧搬运
            async for item in run_mcp_tool_loop_stream(messages, temperature):
                q.put(item)

        try:
            # 线程里没有现成的事件循环, 自己开一个
            asyncio.run(engine())
        except BaseException as e:
            # 如果引擎半路炸了, 比如大模型认证失败, 异常也当做"特殊帧"送上传送带, 让桥这头原样上抛
            q.put(e)
        finally:
            # 无论是否成功或者失败或者异常, 最后必须发哨兵, 不然桥这头会永远等下去(挂着不动)
            q.put(_END)

    # 后台线程随主进程退出后一同消亡, 不拦着进程关闭
    threading.Thread(target=producer, daemon=True).start()

    # 消费端
    while True:
        item = q.get()  # 传送带上没货的话就原地等待(队列天生阻塞等待)
        if item is _END:
            return  # 哨兵到了, 直接收工

        if isinstance(item, BaseException):
            raise item  # 特殊帧: 引擎抛过的异常在这里原样上抛, 交给上册的except分支

        yield item  # 正常帧: 转发给SSE生成器
