"""
Harness智能体运行时引擎
"""
import operator
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Annotated, TypedDict

from langchain_core.messages import ToolMessage, HumanMessage, AIMessage, SystemMessage
from langchain_protocol import Command
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.config import get_stream_writer
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select
from sqlalchemy.orm import Session

from models import HarnessTask
from schemas.harness import HarnessTaskOut
from services import tool_registry, llm_client

# 全图超级步上限(保险丝): agent+tools算2步, 24步约等于最多11轮点菜, 防止点菜死循环
MAX_SUPER_STEPS = 24

# 实录里工具结果的截断长度: 只留摘要防刷屏
_TRACE_LIMIT = 160

# 智能体的岗位说明书
AGENT_PROMPT = (
    "你是运行在Harness(智能体运行时)里的智能体, 根据用户任务决定行动.\n"
    "【工具菜单】get_current_time当前时间 / calculator计算器 / get_weather天气 / send_notice发布公告\n"
    "【行动规矩】\n"
    "- 需要真实数据(时间/天气/计算)必须调用工具, 严禁编造\n"
    "- 任务里只要提到发公告/发通知/提醒大家, 你必须真正调用send_notice, 并把标题(title)和正文(content)填进参数;"
    "绝不能用一句'提交审批'或'已拟好内容'代替工具调用\n"
    "- send_notice是敏感工具: 你照常调用就行, Harness会自动拦下并弹出人工审批, 这是系统流程,"
    "不需要你等待、转交或征求用户同意; 审批通过后工具才真正执行, 被拒绝就按拒绝理由调整方案, 不要重试\n"
    "- 所有工具都调用完、数据齐了, 再用正文给出最终回答(markdown分点, 先结论后依据)\n"
)

# 存档柜文件: 检查点都躺在它肚子里(连同file目录一起天然持久化, 后端重启也还在)
_CHECKPOINT_FILE = Path(__file__).resolve().parents[2] / "file" / "harness_checkpoints.sqlite"

# 图执行串行锁
_GRAPH_LOCK = threading.Lock()

# 图单例: 本图的节点不带任务级闭包参数, 全局一份反复用(与team每单建图相反, 这是可复用的正确姿势)
_GRAPH = None


class HarnessState(TypedDict):
    """
    harness状态: 图上所有节点共享的一块"黑板"
    """
    # 对话黑板: 第一条一定是用户任务, 之后才是模型发言/工具的回执
    messages: Annotated[list, operator.add]
    # 最后一次审批决定
    approval: dict


def _merge_usage(base: dict, extra: dict) -> dict:
    """
    账单累加: 一段流里agent可能被叫醒好几轮, 账要合起来算
    (与agent_service同款逻辑, 自成一份保持模块独立)
    """
    for key in ("input_tokens", "output_tokens", "total_tokens", "thinking_tokens"):
        base[key] = base.get(key, 0) + extra.get(key, 0)

    return base


def _cut(text, limit: int = _TRACE_LIMIT) -> str:
    """
    实际录入里面专用的结果截断
    """
    text = str(text)

    return text[:limit] + "..." if len(text) > limit else text


def _get_checkpointer() -> SqliteSaver:
    """
    存档柜管理员(单例): 进程里只开一扇柜门
    check_same_thread=False: FastAPI的同步端点跑在线程池里, 交接班时连接要能跨线程
    """
    _CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_CHECKPOINT_FILE, check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()  # 首次开柜先建表(已建过也无害)
    return saver


def _config(thread_id: str) -> dict:
    """
    图的运行配置: thread_id是"存档卡号"(检查点按它归档), recursion_limit是保险丝
    """
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": MAX_SUPER_STEPS}


def _execute_tool(name: str, args: dict) -> str:
    """
    执行单个工具: 查花名册 -> 调用 ->  结果转文本
    """
    # 1.查花名册: 模型报的菜名查不到 = 模型幻觉了一个不存在的工具
    tool = tool_registry.TOOL_MAP.get(name)
    if tool is None:
        # 也把现有菜单念给它听, 下一轮多半就改成真菜名(工具名)了
        names = ", ".join(tool_registry.TOOL_MAP.keys())
        return f"工具执行失败: 没有教\"{name}\"的工具(可用工具: {names})"

    # 2.调用工具
    try:
        return str(tool.invoke(args))  # 统一转成文本(工具都返回str, 这行是双保险)
    except Exception as e:
        return f"工具执行失败: {type(e).__name__}: {e}"


def _agent_node(state: HarnessState) -> dict:
    """
    思考节点: 看黑板 -> 要么找工具要么给出最终回答
    """
    sw = get_stream_writer()
    sw({"agent": {}})  # 轮次开始帧

    lc_messages = [SystemMessage(content=AGENT_PROMPT)] + state["messages"]

    final = None  # 本轮的结束帧
    for item in llm_client.chat_with_tools_stream(lc_messages, tool_registry.TOOL_LIST):
        if item["type"] == "delta":
            sw({"delta": item["content"]})
        else:
            final = item

    if final is None:
        return {"messages": [AIMessage(content="(本轮生成终端, 请重试任务)")]}
    sw({"usage": final["usage"]})

    # 流式拿不到现成的AIMessage, 现场重建一个(id/name/args三件套配对齐全)
    rebuilt_calls = [{"name": tc["name"], "args": tc["args"], "id": tc["id"], "type": "tool_call"}
                     for tc in (final.get("tool_calls") or [])]

    return {"messages": [AIMessage(content=final["content"], tool_calls=rebuilt_calls)]}


def _route_after_agent(state: HarnessState) -> str:
    """
    agent后的路由表: 看最后一条发言有没有找到要用的工具, 并且找到的工具是不是敏感工具
    """
    calls = state["messages"][-1].tool_calls or []
    if not calls:
        return END  # 没找到要使用的工具或者没有能使用的工具 = 最终回答

    if any(tc["name"] in tool_registry.SENSITIVE_TOOLS for tc in calls):
        return "approval"  # 点了敏感工具: 因此需要先人工确定

    return "tools"  # 不是敏感工具, 直接使用


def _approval_node(state: HarnessState) -> dict:
    """
    审批闸门: 模型点了敏感菜, 先拦下来问人
    interrupt()第一次跑到: 图在这里暂停, 参数就是递给前端的"审批单"(工具名+参数)
    Command(resume=...)复活时: 节点从头重跑, interrupt()不再弹闸, 直接把人的决定还回来
    """
    sw = get_stream_writer()
    # 从黑板最后一条发言里挑出敏感的点菜单(理论上只有一道, 防御式全挑出来)
    calls = state["messages"][-1].tool_calls or []
    sensitive_calls = [tc for tc in calls if tc["name"] in tool_registry.SENSITIVE_TOOLS]

    # 弹闸门: 图暂停, 检查点已把"停在了闸门前"记进存档柜--这时候关页面/重启后端都不怕
    decision = interrupt({"toolCalls": [{"name": tc["name"], "args": tc["args"]} for tc in sensitive_calls]})

    approved = bool(decision.get("approved"))
    reason = decision.get("reason") or ""

    # 复活成功: 发一帧审批回执(前端把审批卡盖"已通过/已拒绝"的章)
    sw({"approval_done": {"approved": approved, "reason": reason}})

    if approved:
        # 放行: 黑板不动, 接着去tools节点真执行(那条带点菜单的发言还在队尾)
        return {"approval": {"approved": True, "reason": reason}}

    # 拒绝: 这一轮所有点菜单全部作废, 每张回执单写明"用户拒绝", 模型看着回执自己换路
    replies = []
    for tc in calls:
        text = (f"用户拒绝执行工具{tc['name']}(理由: {reason or '未说明'})。"
                "不要重试该操作, 请换一种方式完成任务(如直接回答/向用户说明/调整方案)")
        replies.append(ToolMessage(content=text, tool_call_id=tc["id"]))

    return {"messages": replies, "approval": {"approved": False, "reason": reason}}


def _consume_stream(graph_input, thread_id: str, round_base: int = 0):
    """
    图执行翻译器: 驱动图跑完(或跑到审批闸门), 把两种内部流翻译成统一引擎帧
    graph_input三种货色: 首发传初始状态 / 审批续跑传Command(resume=...) / 断点续跑传None
    round_base: 起始轮次号(续跑段接着上一段编号, 时间线不断档)
    """
    usage = {}  # 本段总账单
    report = ""  # 本段回答全文(delta攒起来, 中断时保住半截)
    events = []  # 本段实录: 轮次/工具/审批事件(与前端时间线同构, 落库历史回看重画)
    round_no = round_base  # 轮次计数器
    waiting = False  # 是否停在审批闸门
    start = time.perf_counter()  # 本段秒表

    graph = _get_graph()

    def snapshot():
        """实录快照: 工具清单+事件流(工具清单恒定, 事件每段累加落库时合并)"""
        return {"tools": tool_registry.TOOL_VIEW, "events": events}

    try:
        # 串行锁包住整段执行: 同一时间只有一张图在动(锁期间会yield, 消费端断开时锁也能释放)
        with _GRAPH_LOCK:
            # stream_mode二合一: custom=节点话筒喊的实况 / updates=节点边界的进展(含__interrupt__审批弹闸)
            for mode, chunk in graph.stream(graph_input, config=_config(thread_id),
                                            stream_mode=["custom", "updates"]):
                if mode == "custom":
                    # ===== 话筒实况帧 =====
                    if "delta" in chunk:
                        report += chunk["delta"]
                        yield {"type": "delta", "content": chunk["delta"]}
                    elif "agent" in chunk:
                        round_no += 1  # 新一轮思考: 全程序号在消费端连号, 不信模型自己编的
                        events.append({"kind": "agent", "roundNo": round_no})
                        yield {"type": "agent", "roundNo": round_no}
                    elif "tool" in chunk:
                        t = chunk["tool"]
                        events.append({"kind": "tool", "roundNo": round_no, "name": t["name"],
                                       "args": t["args"], "result": _cut(t["result"]),
                                       "sensitive": t["sensitive"]})
                        yield {"type": "tool", "roundNo": round_no, **t}
                    elif "approval_done" in chunk:
                        a = chunk["approval_done"]
                        events.append({"kind": "approval_done", "roundNo": round_no,
                                       "approved": a["approved"], "reason": a["reason"]})
                        yield {"type": "approval_done", "roundNo": round_no, **a}
                    elif "usage" in chunk:
                        usage = _merge_usage(usage, chunk["usage"])  # 本轮账单入账
                elif mode == "updates":
                    # ===== 节点边界帧: 只关心审批弹闸 =====
                    # 注意: __interrupt__ 是藏在updates流里的(不是custom), 必须用elif单独接
                    if "__interrupt__" in chunk:
                        intr = chunk["__interrupt__"][0]  # Interrupt对象, value就是审批单
                        events.append({"kind": "approval", "roundNo": round_no,
                                       "toolCalls": intr.value["toolCalls"]})
                        yield {"type": "approval", "roundNo": round_no, "toolCalls": intr.value["toolCalls"]}
                        waiting = True  # 图已暂停, 流将自然结束
    except GraphRecursionError:
        # 保险丝熔断: 模型点菜停不下来, 强行收工并老实交代
        yield {"type": "error",
               "error": f"任务连续执行超过{MAX_SUPER_STEPS // 2}轮已熔断, 请换个更具体的任务",
               "transcript": snapshot(), "result": report}
        return

        # ===== 本段收尾: 两种终局 =====
    if waiting:
        # 停在审批闸门: 不是失败, 是"等签字" -- 任务状态落成waiting_approval, 前端亮审批卡
        yield {"type": "waiting", "transcript": snapshot(), "result": report, "usage": usage,
               "elapsedMs": round((time.perf_counter() - start) * 1000)}
    else:
        # 跑完全程: done帧交总账(回答全文+实录+账单+耗时)
        yield {"type": "done", "content": report, "transcript": snapshot(), "usage": usage,
               "elapsedMs": round((time.perf_counter() - start) * 1000)}


def run_harness_stream(task: str, thread_id: str):
    """
    首发入口: 新开一档存档(thread_id由接单时发好), 把任务写上黑板开跑
    """
    # 首帧: 工具清单(带敏感标记), 前端拿它画工具条
    yield {"type": "harness", "tools": tool_registry.TOOL_VIEW}
    # 初始黑板: 一条用户任务 + 一张空白审批单
    yield from _consume_stream({"messages": [HumanMessage(content=task)], "approval": {}}, thread_id)


def approve_harness_stream(task_row: HarnessTask, approved: bool, reason: str):
    """
    审批入口: 人的决定装进Command(resume), 从闸门前那一格检查点复活整张图
    """
    yield from _consume_stream(Command(resume={"approved": approved, "reason": reason}),
                               task_row.thread_id, round_base=_last_round(task_row.transcript))


def _last_round(transcript: dict | None) -> int:
    """
    从实录快照里数出最后一轮的轮次号: 续跑段的轮次要接着编号, 时间线才连号
    """
    events = (transcript or {}).get("events") or []
    agent_rounds = [e.get("roundNo", 0) for e in events if e.get("kind") == "agent"]

    return max(agent_rounds) if agent_rounds else 0


def _route_after_approval(state: HarnessState) -> str:
    """
    审批后的路由表: 人的决定就是方向盘
    """
    return "tools" if state.get("approval", {}).get("approved") else "agent"


def _tools_node(state: HarnessState) -> dict:
    """
    后厨节点: 把最后一条发言里的点菜单逐道做出来, 每道菜的回执写回黑板
    能走到这里的敏感菜 = 已经拿过人工批文; 普通菜不设卡直通过来
    """
    sw = get_stream_writer()
    calls = state["messages"][-1].tool_calls or []
    replies = []
    for tc in calls:
        result_text = _execute_tool(tc["name"], tc["args"])
        replies.append(ToolMessage(content=result_text, tool_call_id=tc["id"]))
        # 工具实况帧: name/args/result三件套(带敏感标记), 前端渲染成工具卡
        sw({"tool": {"name": tc["name"], "args": tc["args"], "result": result_text,
                     "sensitive": tc["name"] in tool_registry.SENSITIVE_TOOLS}})

    return {"messages": replies}


def _get_graph():
    """
    取图(单例): 第一次调用现搭, 之后复用同一张
    """
    global _GRAPH
    if _GRAPH is None:
        builder = StateGraph(HarnessState)
        builder.add_node("agent", _agent_node)
        builder.add_node("approval", _approval_node)
        builder.add_node("tools", _tools_node)
        # 开工: 任务先到思考节点手里
        builder.add_edge(START, "agent")
        # 条件边1: 思考完看路由表--审批闸门/后厨/直接收工
        builder.add_conditional_edges("agent", _route_after_agent,
                                      {"approval": "approval", "tools": "tools", END: END})
        # 条件边2: 审批完看人的决定--放行进后厨/打回重新思考
        builder.add_conditional_edges("approval", _route_after_approval,
                                      {"tools": "tools", "agent": "agent"})
        # 后厨做完菜回思考节点: 模型看着回执决定再点菜还是收工
        builder.add_edge("tools", "agent")
        # compile时挂上存档柜: 从此图每走一步自动快照, 这一行就是"装上Harness"本身
        _GRAPH = builder.compile(checkpointer=_get_checkpointer())

    return _GRAPH


def recover_harness_stream(task_row: HarnessTask):
    """
    断点续跑入口: 凭存档卡号翻检查点, 看图卡在哪一格
    卡在审批闸门 -> 把审批单重新递给前端(等用户点批准/拒绝)
    卡在节点边界 -> 直接接着跑(页面中途关掉/后端重启过的单)
    """
    graph = _get_graph()
    round_no = _last_round(task_row.transcript)

    with _GRAPH_LOCK:
        snapshot = graph.get_state(_config(task_row.thread_id))

    # 翻找闸门登记簿: tasks里带着interrupts的就是"停在等签字"的单
    interrupts = []
    for t in snapshot.tasks or []:
        interrupts.extend(t.interrupts or [])

    if interrupts:
        # 停在审批闸门: 审批单原样重发(前端重画审批卡), 然后交waiting帧收摊
        payload = interrupts[0].value
        yield {"type": "approval", "roundNo": round_no, "toolCalls": payload["toolCalls"]}
        yield {"type": "waiting", "transcript": task_row.transcript or {"tools": tool_registry.TOOL_VIEW, "events": []},
               "result": task_row.result or "", "usage": {}, "elapsedMs": 0}
        return

    if snapshot.next:
        # 卡在节点边界(检查点有下一站): 输入None = "不添新料, 从暂停那格接着跑"
        yield from _consume_stream(None, task_row.thread_id, round_base=round_no)
        return

    # 存档已到终点(库里的状态是僵尸running, 如后端中途被杀后手动改库): 无处可续, 老实交代
    yield {"type": "error", "error": "该任务的检查点已走到终点, 无需续跑",
           "transcript": task_row.transcript, "result": task_row.result or ""}


def get_task(db: Session, task_id: int, user_id: int) -> HarnessTask | None:
    """
    查单: 只查自己的单(id+user双条件), 给审批/续跑入口做前置校验
    """
    return db.execute(
        select(HarnessTask).where(HarnessTask.id == task_id, HarnessTask.user_id == user_id)
    ).scalar_one_or_none()


def create_task(db: Session, user_id: int, task: str) -> dict:
    """
    接单: 任务开跑前先落一张running状态的单, 同时发好"存档卡号"
    """
    thread_id = uuid.uuid4().hex
    t = HarnessTask(user_id=user_id, task=task, thread_id=thread_id, status="running")

    db.add(t)
    db.commit()
    db.refresh(t)  # 回读: 拿数据库发的id

    return HarnessTaskOut.model_validate(t).model_dump(by_alias=True)


def save_result(db: Session, task_id: int, user_id: int, transcript: dict | None = None,
                result: str | None = None, status: str = "done",
                tokens: int | None = None, elapsed_ms: int | None = None) -> None:
    """
    结单: 任务收尾时回填实录/回答/账单
    分段跑的任务(审批续跑/断点续跑)账单要接力: 新段账单与旧段账单相加, 实录事件流前后拼接
    只更新自己的单(id+user双条件), 查不到就安静返回
    """
    t = db.execute(
        select(HarnessTask).where(HarnessTask.id == task_id, HarnessTask.user_id == user_id)
    ).scalar_one_or_none()
    if t is None:
        return

    # 实录拼接: 旧事件流+新事件流 = 完整时间线(工具清单恒定, 永远用最新的)
    if transcript is not None:
        old_events = (t.transcript or {}).get("events") or []
        new_events = transcript.get("events") or []
        t.transcript = {"tools": tool_registry.TOOL_VIEW, "events": old_events + new_events}

    # 回答接力: 前一段的半截回答 + 这一段的增量(首发/续跑段拼出全文)
    if result is not None:
        t.result = (t.result or "") + result

    t.status = status
    # 账单接力: tokens/耗时跨段累加, 库里永远存"全程总账"
    t.tokens = (t.tokens or 0) + (tokens or 0)
    t.elapsed_ms = (t.elapsed_ms or 0) + (elapsed_ms or 0)

    db.commit()


def list_tasks(db: Session, user_id: int) -> list[dict]:
    """
    查用户的任务历史(按id倒序, 最新委托排最前)
    transcript/result随行带出: 前端点开历史直接重画时间线
    """
    rows = db.execute(
        select(HarnessTask).where(HarnessTask.user_id == user_id).order_by(HarnessTask.id.desc())
    ).scalars().all()

    return [HarnessTaskOut.model_validate(t).model_dump(by_alias=True) for t in rows]
