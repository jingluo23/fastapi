"""
多智能体团队引擎
过程: 调度员智能体派单 -> 专职的工人(某一个智能体)干活并且汇报 -> 循环往复 -> 直到数据齐了派撰写员写出报告
"""
import operator
import time
from typing import TypedDict, Annotated

from langchain_core.messages import ToolMessage, SystemMessage, HumanMessage
from langgraph.config import get_stream_writer
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.exception_handler import ServiceError
from models import TeamTask
from schemas.team import TeamTaskOut
from services import llm_client, tool_registry
from utils import robust_parse

# 工人单次被派的工具轮数上限: 一个工人一轮最多执行三次工具, 防止他在自己的小循环里刹不住车
MAX_WORKER_STEPS = 3

# 全图超级步上限(保险丝): 调度+干活算2步, 24步约等于最多11轮派单, 防止派单死循环
MAX_SUPER_STEPS = 24

# 合法成员名单: 调度员只能从这里面点将(幻觉出的"幽灵员工"会被强制改派撰写员)
MEMBERS = ("researcher", "analyst", "writer")

# 帧里trace的截断长度: 帧里只放摘要防刷屏, 完整结果在快照/落库里
_TRACE_LIMIT = 120

# 团队花名册: 首帧下发给前端画成员条, 落库进transcript让历史回看原样重画
TEAM_VIEW = [
    {"name": "supervisor", "label": "调度员", "duty": "拆解任务, 决定下一个派谁"},
    {"name": "researcher", "label": "调研员", "duty": "查当前时间和城市天气等真实数据"},
    {"name": "analyst", "label": "分析员", "duty": "精确计算数学表达式"},
    {"name": "writer", "label": "撰写员", "duty": "汇总大家的产出, 写最终报告"},
]

# ==================== 提示词(团队章程与岗位说明书) ====================

# 调度员提示词: 只干一件事——看进度, 点将
# 注意: json_mode模式下DeepSeek要求提示词里必须出现"json"字样, 否则平台直接400
SUPERVISOR_PROMPT = (
    "你是多智能体团队的调度员, 负责看着任务进度决定\"下一个派谁干活\".\n"
    "\n"
    "【团队成员名单】\n"
    "1. researcher -- 调研员: 查询当前时间/城市天气等真实数据(挂有工具)\n"
    "2. analyst -- 分析员: 精确计算数学表达式(挂有计算器)\n"
    "3. writer -- 撰写员: 不用工具, 把大家的产出汇总成最终报告\n"
    "\n"
    "【派单规矩】\n"
    "- 每次只派一个人, 指令要具体到\"这一轮让他干什么\"\n"
    "- 团队已有进展里查过的数据/算过的结果, 不要重复派人再干一遍\n"
    "- 需要的数据都齐了, 就该派 writer 收尾出报告\n"
    "- 严禁派出名单之外的成员; 任务再简单, 最终也必须由 writer 出报告收尾\n"
    "\n"
    "【输出格式】只输出一个json对象, 不要任何解释, 结构如下:\n"
    "{\"next\": \"成员名(researcher/analyst/writer)\", \"instruction\": \"给这位成员的派单指令, 一句话说清楚\"}"
)

# 调研员提示词: 只负责查真实数据
RESEARCHER_PROMPT = (
    "你是团队里的调研员, 只负责查询真实世界的数据(当前时间/城市天气).\n"
    "根据用户任务与调度员的派单指令完成本轮工作, 必须用工具拿真实数据, 严禁编造.\n"
    "汇报要求: 简明扼要(200字以内), 直接给出查到的数据结论, 不寒暄不客套."
)

# 分析员提示词: 只负责算数与推理
ANALYST_PROMPT = (
    "你是团队里的分析员, 只负责精确计算与逻辑分析.\n"
    "凡是算数必须调用计算器工具, 你心算大数字会错; 推理部分必须基于团队已有进展.\n"
    "汇报要求: 简明扼要(200字以内), 先给计算/分析结论, 再给关键依据."
)

# 撰写员提示词: 交付报告的"验收标准"(与阶段10单智能体的汇总提示词同款)
WRITER_PROMPT = (
    "你是团队里的撰写员. 团队成员刚刚按调度完成了一项用户任务, 下面是每一步的执行记录.\n"
    "请如实汇总成一份最终报告:\n"
    "- 用markdown分点呈现, 先给结论再给依据\n"
    "- 数据必须来自执行记录, 严禁编造记录里没有的内容\n"
    "- 有环节失败时如实说明失败环节和对结论的影响, 不要假装成功"
)


class RouteDecision(BaseModel):
    """
    调度员的派单决定
    """
    # 下一个上场的成员名
    next: str = Field(description="下一个派谁, 只能填: researcher/analyst/writer")
    # 派单指令: 这一轮让某个智能体干什么事情
    instruction: str = Field(description="给这位成员的派单指令, 一句话说清楚")


class TeamState(TypedDict):
    """
    团队状态: 所有节点共享的一块"黑板"
    """
    # 共享黑板: 第一条是用户任务原话, 之后就是各个智能体成员的汇报, operator.add让每次返回的新消息直接追加而不是覆盖
    messages: Annotated[list, operator.add]
    # 调度员的决定: 下一个上场的成员名
    next: str
    # 最后一次派单指令: 被点将的智能体开工前先读它
    instruction: str


def _merge_usage(base: dict, extra: dict) -> dict:
    """
    账单累加: 团队里每人每轮的账要合起来算(与agent_service同款逻辑, 自成一份保持模块独立)
    """
    for key in ("input_tokens", "output_tokens", "total_tokens", "thinking_tokens"):
        base[key] = base.get(key, 0) + extra.get(key, 0)  # 没有就当0(第一轮base是空字典)

    return base


def _cut(text, limit: int = _TRACE_LIMIT) -> str:
    """
    帧里专用的结果截断: 超长文本只留前limit个字+省略号, 防止SSE帧刷屏
    (完整结果不受影响, 会原样进快照落库)
    """
    text = str(text)

    return text[:limit] + "..." if len(text) > limit else text


def _board_text(notes: list[dict]) -> str:
    """
    黑板排版: 把各成员的汇报拼成调度员/工人看得懂的一段文字
    """
    if not notes:
        return "(团队还没有任何进展)"

    return "\n".join(f"- {m['content']}" for m in notes)


def _parsed_decision(r: dict) -> RouteDecision:
    """
    调度员输出的解析与兜底(照抄阶段10规划器的同款三段式: 原生解析 -> 文本修复 -> 放弃)
    """
    if r["parsed"] is not None:
        return r["parsed"]

    data = robust_parse.parse_json_safely(r["raw_content"])

    # 记录语义校验的错误清单: 全部防线失败时把它带进错误信息, 方便定位是哪个字段不对
    error_detail: list | None = None
    if data is not None:
        decision, error_detail = robust_parse.validate_schema(data, RouteDecision)
        if decision is not None:
            return decision

    detail = f"({'; '.join(error_detail)})" if error_detail else ""
    raise ServiceError(f"调度员决策解析失败, 请重试任务{detail}")


def _execute_tool(tool_map: dict, name: str, args: dict) -> str:
    """
    执行单个工具: 只能查"本工人自己的工具子集"(调研员翻不到计算器, 分析员也查不了天气)
    铁律: 工具出错不上抛异常, 翻译成一句人话返回--让模型自己向调度圆场
    """
    tool = tool_map.get(name)
    if tool is None:
        names = ", ".join(tool_map.keys())
        return f"工具执行失败: 没有工具\"{name}\"(本角色可用: {names})"
    try:
        return str(tool.invoke(args))
    except Exception as e:
        return f"工具执行失败: {type(e).__name__}: {e}"


def _run_with_tools(lc_messages: list, tools: list) -> tuple[str, dict, list]:
    """
    工人的工具小循环: 问模型(带自己的菜单) -> 点了菜就做菜上菜 -> 再问...直到它开口汇报
    与阶段05全量工具循环的区别: 1.菜单只有本角色的工具子集 2.轮数上限更小(专职工人一轮只干一件小事)
    返回(汇报文本, 本轮账单, 工具调用痕迹)
    """
    usage = {}  # 本轮账单
    trace = []  # 工具调用痕迹
    tool_map = {t.name: t for t in tools}  # 本角色专属的花名册

    for step in range(1, MAX_WORKER_STEPS + 2):  # 多问一次是为了"到了上限还能被强制交作业"
        r = llm_client.chat_with_tools(lc_messages, tools)
        usage = _merge_usage(usage, r["usage"])

        # 没点菜 = 模型给出本轮汇报, 收工
        if not r["tool_calls"]:
            return r["content"], usage, trace

        # 到了上限还在点菜: 强制交作业(半成品也比没有强, 调度员会看到这句提示)
        if step > MAX_WORKER_STEPS:
            return f"本轮工具调用已达{MAX_WORKER_STEPS}次上限, 未能完全完成派单", usage, trace

        # 点菜单原样记进历史
        lc_messages.append(r["ai_msg"])
        # 逐道菜执行
        for tc in r["tool_calls"]:
            result_text = _execute_tool(tool_map, tc["name"], tc["args"])
            lc_messages.append(ToolMessage(content=result_text, tool_call_id=tc["id"]))
            trace.append(f"调用 {tc['name']}({_cut(tc['args'])}) -> {_cut(result_text)}")


def _supervisor_node(state: TeamState) -> dict:
    """
    调度员节点: 看黑板(任务+各成员汇报) -> 决定下一个派谁
    """
    sw = get_stream_writer()  # 拿到"话筒": 干完活往外发一帧实况
    task = state["messages"][0]["content"]  # 黑板第一条永远是用户任务原话
    notes = state["messages"][1:]  # 之后都是各成员的汇报

    messages = [
        {"role": "system", "content": SUPERVISOR_PROMPT},
        {"role": "user", "content": f"用户任务: {task}\n\n团队已有进展:\n{_board_text(notes)}\n\n请决定下一个派谁."},
    ]
    r = llm_client.structured_chat(messages, RouteDecision, temperature=0.2, max_tokens=8000)
    decision = _parsed_decision(r)

    # 点将名单校验: 幻觉出名单外的"幽灵员工"时强制改派撰写员收尾(保证任务必然收敛)
    if decision.next not in MEMBERS:
        decision.next = "writer"
        decision.instruction = "请基于团队已有进展直接汇总报告"

    # 派单实况帧: 前端画一张"调度员派单卡"
    sw({"route": {"next": decision.next, "instruction": decision.instruction}, "usage": r["usage"]})
    # 状态更新: next交给条件边路由, instruction留给被点将的工人

    return {"next": decision.next, "instruction": decision.instruction}


def _make_worker_node(name: str, label: str, prompt: str, tools: list):
    """
    工人节点工厂: 调研员和分析员公用一套骨架, 各挂各的岗位说明书和工具子集
    """

    def node(state: TeamState) -> dict:
        sw = get_stream_writer()
        start = time.perf_counter()
        task = state["messages"][0]["content"]
        notes = state["messages"][1:]
        instruction = state["instruction"]  # 调度员刚才的派单

        # 岗位说明书 + 任务与已有的进展 + 本轮派单指令
        lc_messages = [
            SystemMessage(content=prompt),
            HumanMessage(content=(
                f"用户任务: {task}\n\n团队已有进展:\n{_board_text(notes)}\n\n调度员派单: {instruction}"
            )),
        ]

        content, usage, trace = _run_with_tools(lc_messages, tools)
        elapsed_ms = round((time.perf_counter() - start) * 1000)

        # 完工实况帧: 前端画一张"工人产出卡"(trace是工具调用痕迹)
        sw({"member": {"worker": name, "content": content, "trace": trace, "elapsedMs": elapsed_ms},
            "usage": usage})

        # 汇报写回黑板: 调度员下一轮看的就是它
        return {"messages": [{"role": "user", "content": f"[{label}汇报] {content}"}]}

    return node


def _make_writer_node(temperature: float | None):
    """
    撰写员节点工厂: 不用工具, 把黑板上的汇报流式攒成最终报告
    特权: 全团队唯一流式输出的成员(打字机效果靠custom流逐段外发)
    """

    def node(state: TeamState) -> dict:
        sw = get_stream_writer()
        start = time.perf_counter()
        task = state["messages"][0]["content"]
        notes = state["messages"][1:]

        messages = [
            {"role": "system", "content": WRITER_PROMPT},
            {"role": "user", "content": f"用户任务: {task}\n\n执行记录:\n{_board_text(notes)}"},
        ]
        # 报告温度: 前端传了用前端的, 没传走0.7(报告要写得通顺, 不像派单那么死板)
        kwargs = {"thinking": False, "temperature": temperature if temperature is not None else 0.7}
        content = ""
        for item in llm_client.chat_stream(messages, **kwargs):
            if item["type"] == "delta":
                # 打字机增量: 每来一段就朝话筒喊一段(引擎原样转发给前端)
                sw({"delta": item["content"]})
            elif item["type"] == "done":
                content = item["content"]  # 以done帧的全文为准
                usage = item["usage"]
            elif item["type"] == "interrupted":
                # 报告中途断流: 发一帧错误实况, 半截报告也交出去
                sw({"error": f"报告生成中断: {item['error']}, 已保留部分报告"})
                return {"messages": []}

        sw({"member": {"worker": "writer", "content": content, "trace": [],
                       "elapsedMs": round((time.perf_counter() - start) * 1000)},
            "usage": usage})

        # 撰写员是收尾成员, 报告直接交给用户, 不必再写回黑板
        return {"messages": []}

    return node


def _build_graph(temperature: float | None = None):
    """
    建图: 把"派单-干活"的协作流程画成一张LangGraph图
    为什么每次任务现搭: 节点是闭包, 前端的温度要这样带进撰写员节点
    """
    builder = StateGraph(TeamState)
    # 四个节点 = 四名团队成员
    builder.add_node("supervisor", _supervisor_node)
    builder.add_node("researcher", _make_worker_node("researcher", "调研员", RESEARCHER_PROMPT,
                                                     [tool_registry.get_current_time, tool_registry.get_weather]))
    builder.add_node("analyst", _make_worker_node("analyst", "分析员", ANALYST_PROMPT,
                                                  [tool_registry.calculator]))
    builder.add_node("writer", _make_writer_node(temperature))
    # 开工: 任务先到调度员手里
    builder.add_edge(START, "supervisor")
    # 条件边: 调度员的决定(next)就是路由表, 派谁谁上场
    builder.add_conditional_edges("supervisor", lambda s: s["next"], {name: name for name in MEMBERS})
    # 专职工人干完活回指挥部听差; 撰写员出完报告直接收工
    builder.add_edge("researcher", "supervisor")
    builder.add_edge("analyst", "supervisor")
    builder.add_edge("writer", END)

    return builder.compile()


def run_team_stream(task: str, temperature: float | None = None):
    """
    团队主流程(流式生成器): 开工报团队名单 -> 图边跑边转发实况帧 -> 撰写员打字机 -> 交总账
    """
    usage = {}  # 全程总账单
    start = time.perf_counter()  # 全程总秒表
    report = ""  # 报告全文(delta攒起来, 中断时保住半截)
    rounds = []  # 协作实录: 每轮派单与产出(roundNo连号, 落库历史回看原样重画)
    round_no = 0  # 轮次计数器: 收到一张派单帧算新一轮

    graph = _build_graph(temperature)

    # 首帧: 团队花名册, 前端拿它画成员条
    yield {"type": "team", "workers": TEAM_VIEW}

    # 初始黑板: 第一条(也是唯一一条)写用户任务原话
    initial = {"messages": [{"role": "user", "content": task}], "next": "", "instruction": ""}

    try:
        # custom流: 图里谁朝话筒喊了一句, 这里就收到一帧
        for chunk in graph.stream(initial, config={"recursion_limit": MAX_SUPER_STEPS}, stream_mode="custom"):
            if "route" in chunk:
                # 派单帧: 新一轮开始
                round_no += 1
                usage = _merge_usage(usage, chunk.get("usage") or {})
                route = {"roundNo": round_no, "next": chunk["route"]["next"],
                         "instruction": chunk["route"]["instruction"]}
                rounds.append({"roundNo": round_no, "speaker": "supervisor", "kind": "route",
                               "next": route["next"], "instruction": route["instruction"]})
                yield {"type": "route", **route}
            elif "member" in chunk:
                # 完工帧: 本轮工人交作业
                usage = _merge_usage(usage, chunk.get("usage") or {})
                member = {"roundNo": round_no, "worker": chunk["member"]["worker"],
                          "content": chunk["member"]["content"], "trace": chunk["member"].get("trace") or [],
                          "elapsedMs": chunk["member"].get("elapsedMs")}
                # 实录里撰写员的产出只留摘要(全文在result列, 不在jsonb里存两遍)
                saved = _cut(member["content"], 200) if member["worker"] == "writer" else member["content"]
                rounds.append({"roundNo": round_no, "speaker": member["worker"], "kind": "member",
                               "content": saved, "trace": member["trace"], "elapsedMs": member["elapsedMs"]})
                yield {"type": "member", **member}
            elif "delta" in chunk:
                # 报告增量帧: 打字机
                report += chunk["delta"]
                yield {"type": "delta", "content": chunk["delta"]}
            elif "error" in chunk:
                # 撰写员断流: 实录与半截报告带走(router负责落库)
                yield {"type": "error", "error": chunk["error"],
                       "transcript": {"workers": TEAM_VIEW, "rounds": rounds}, "result": report}
                return
    except GraphRecursionError:
        # 保险丝熔断: 调度员派单停不下来, 强行收工并老实交代
        yield {"type": "error",
               "error": f"团队派单超过{MAX_SUPER_STEPS // 2}轮已熔断, 请换个更具体的任务",
               "transcript": {"workers": TEAM_VIEW, "rounds": rounds}, "result": report}
        return

    # ===== 收工: done帧交总账(报告全文+协作实录+账单+总耗时) =====
    yield {
        "type": "done",
        "content": report,
        "transcript": {"workers": TEAM_VIEW, "rounds": rounds},
        "usage": usage,
        "elapsedMs": round((time.perf_counter() - start) * 1000),
    }


def create_task(db: Session, user_id: int, task: str) -> dict:
    """
    接单: 任务开跑前先落一张running状态的单(哪怕后面全失败, 委托记录也在)
    """
    t = TeamTask(user_id=user_id, task=task, status="running")
    db.add(t)
    db.commit()
    db.refresh(t)  # 回读: 拿数据库发的id

    return TeamTaskOut.model_validate(t).model_dump(by_alias=True)


def save_result(db: Session, task_id: int, user_id: int, transcript: dict | None = None, result: str | None = None,
                status: str = "done", tokens: int | None = None, elapsed_ms: int | None = None) -> None:
    """
    结单: 任务收尾时回填最终实录/报告/账单
    只更新自己的单(id+user双条件), 查不到就安静返回(宁可少记, 不误伤别人的单)
    """
    t = db.execute(
        select(TeamTask).where(TeamTask.id == task_id, TeamTask.user_id == user_id)
    ).scalar_one_or_none()
    if t is None:
        return

    t.transcript = transcript
    t.result = result
    t.status = status
    t.tokens = tokens
    t.elapsed_ms = elapsed_ms

    db.commit()


def list_tasks(db: Session, user_id: int) -> list[dict]:
    """
    查用户的任务历史(按id倒序, 最新委托排最前)
    transcript/result随行带出: 前端点开历史直接重画协作时间线, 不用再查详情
    """
    rows = db.execute(
        select(TeamTask).where(TeamTask.user_id == user_id).order_by(TeamTask.id.desc())
    ).scalars().all()

    return [TeamTaskOut.model_validate(t).model_dump(by_alias=True) for t in rows]
