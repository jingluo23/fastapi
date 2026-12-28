"""
单智能体引擎
过程: 规划器出计划单 -> 执行器逐步干活 -> 如果失败了, 重新规划修订剩余计划 -> 汇总时显示流式输出报告
"""
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.exception_handler import ServiceError
from models import AgentTask
from schemas.agent import AgentTaskOut, AgentStep, AgentPlan
from services import llm_client, tool_registry
from utils import robust_parse

# 单张计划单的步数上限: 规划器啰嗦超过这个数就截断(防止"拆成20小步"的碎嘴计划)
MAX_PLAN_STEPS = 6
# 重规划次数上限: 失败两次还在失败的路线, 再改图纸也是浪费钱, 熔断
MAX_REPLANS = 2
# 全程执行步数总保险丝: 计划+重规划的新计划加在一起, 最多执行这么多步(双保险, 循环必收敛)
TOTAL_STEP_LIMIT = 12
# step_done帧里结果的截断长度: 帧里只放摘要防刷屏, 完整结果在快照/落库里
_TRACE_LIMIT = 120

# ==================== 提示词(指挥部下达的三份文书) ====================

# 规划提示词: Planner的"任务分解说明书"
# 设计要点: 1.立角色 2.亮工具菜单(参数说明必须写全, 模型要照着填参数) 3.规定json输出格式 4.立规矩
# 注意: json_mode模式下DeepSeek要求提示词里必须出现"json"字样, 否则平台直接400
PLANNER_PROMPT = (
    "你是一名严谨的任务规划师, 负责把用户任务拆解成可执行的步骤清单.\n"
    "\n"
    "【可用工具菜单】\n"
    "1. get_current_time -- 获取当前日期时间(参数: {\"timezone\": \"Asia/Shanghai\"})\n"
    "   凡是涉及\"现在/今天/当前\"的任务, 必须安排这一步, 你自己并不知道今天几号\n"
    "2. calculator -- 精确计算数学表达式(参数: {\"expression\": \"(3.5+2.8)*12\"})\n"
    "   凡是算数都必须安排, 你心算大数字会错\n"
    "3. get_weather -- 查城市实时天气(参数: {\"city\": \"北京\"})\n"
    "   凡是天气相关都必须安排, 编造天气会误导用户\n"
    "   不需要查实时数据的推理/分析步骤, tool_name填null即可(纯思考步骤)\n"
    "\n"
    "【规划规矩】\n"
    "- 最多6步, 每步只干一件事, 按执行顺序排列\n"
    "- 后一步依赖前一步结果时(如先查日期再算天数差), 参数里先用文字占位说明意图\n"
    "- 严禁安排菜单之外的任何工具\n"
    "\n"
    "【输出格式】只输出一个json对象, 不要任何解释, 结构如下:\n"
    "{\"goal\": \"任务目标一句话\", \"steps\": [{\"step_no\": 1, \"description\": \"这一步做什么\", "
    "\"tool_name\": \"工具名或null\", \"tool_args\": {参数字典, 思考步骤给{}}, \"reason\": \"为什么需要这一步\"}]}"
)

# 思考步骤提示词: 纯推理步骤的"小灶"(不查数据, 模型基于已有进展想一步)
THINK_STEP_PROMPT = (
    "你是智能体的执行单元, 正在执行一个大任务中的其中一步.\n"
    "根据任务目标和前面步骤的已有进展, 直接给出本步骤的结论.\n"
    "要求: 只解决当前这一步的问题, 简明扼要(200字以内), 不重复已有进展."
)

# 汇总提示词: 交付报告的"验收标准"
REPORT_PROMPT = (
    "你是任务汇报员. 一名智能体刚刚按计划执行完用户任务, 下面是每一步的执行记录.\n"
    "请如实汇总成一份最终报告:\n"
    "- 用markdown分点呈现, 先给结论再给依据\n"
    "- 数据必须来自执行记录, 严禁编造记录里没有的内容\n"
    "- 有步骤失败时如实说明失败环节和对结论的影响, 不要假装成功"
)


def _merge_usage(base: dict, extra: dict) -> dict:
    """
    账单累加: 一次任务要调好几轮模型(规划/思考步骤/重规划/汇总), 账要合起来算
    (与tool_agent._merge_usage同款逻辑, 这里自成一份保持模块独立)
    """
    for key in ("input_tokens", "output_tokens", "total_tokens", "thinking_tokens"):
        base[key] = base.get(key, 0) + extra.get(key, 0)  # 没有就当0(第一轮base是空字典)

    return base


def _cut(text: str, limit: int = _TRACE_LIMIT) -> str:
    """
    帧里专用的结果截断: 超长文本只留前limit个字+省略号, 防止SSE帧刷屏
    (完整结果不受影响, 会原样进快照落库)
    """
    text = str(text)

    return text[:limit] + "..." if len(text) > limit else text


def _step_view(step: AgentStep, no: int, status: str = "pending", result: str | None = None) -> dict:
    """
    步骤对象 -> 前端口径的驼峰dict(帧里/快照里/落库里都用这一个口径)
    no是全局执行序号: 不信任模型自己编的step_no, 统一按位置从1连号(重规划后也连续)
    """
    return {
        "stepNo": no,
        "description": step.description,
        "toolName": step.tool_name,
        "toolArgs": step.tool_args,
        "reason": step.reason,
        "status": status,  # pending待执行/running执行中/done完成/failed失败/skipped跳过
        "result": result,  # 本步最终结果全文(没执行到时为None)
    }


def _plan_to_views(plan: AgentPlan) -> list[dict]:
    """
    整张计划单 -> 前端口径的步骤骨架列表(全部置为pending状态)
    """
    return [_step_view(step, i + 1) for i, step in enumerate(plan.steps)]


def _parsed_plan(r: dict) -> AgentPlan:
    """
    将结果转换成一个AgentPlan对象
    """
    if r["parsed"] is not None:
        return r["parsed"]

    data = robust_parse.parse_json_safely(r["raw_content"])

    # 记录语义校验的错误清单: 全部防线失败时把它带进错误信息, 方便定位是哪个字段不对
    error_detail: list | None = None
    if data is not None:
        plan, error_detail = robust_parse.validate_schema(data, AgentPlan)
        if plan is not None:
            return plan

    # 如果这样还是失败, 直接放弃
    detail = f"({'; '.join(error_detail)})" if error_detail else ""
    raise ServiceError(f"规划器输出解析失败, 请重试任务{detail}")


def make_plan(task: str) -> tuple[AgentPlan, dict]:
    """
    规划器: 将任务文本转换成计划单
    """
    messages = [
        {"role": "system", "content": PLANNER_PROMPT},
        {"role": "user", "content": f"用户任务: {task}"},
    ]

    r = llm_client.structured_chat(messages, AgentPlan, temperature=0.2, max_tokens=8000)

    plan = _parsed_plan(r)

    # 如果超出的次数上限, 直接砍掉
    if len(plan.steps) > MAX_PLAN_STEPS:
        plan.steps = plan.steps[:MAX_PLAN_STEPS]

    # 如果一个步骤都没有规划, 直接按照解析失败处理
    if not plan.steps:
        raise ServiceError("规划器给出了空计划, 请重试任务")

    return plan, r["usage"]


def replan(task: str, goal: str, done_notes: list[str], failed_info: str) -> tuple[AgentPlan, dict]:
    """
    重规划器: 某步翻车后, 带着"已执行情况+翻车原因"重新出剩余步骤(Agent四要素里的"反思")
    与make_plan共用规划提示词, 额外交代三件事: 干到哪了/哪翻车了/只要剩余步骤
    返回(剩余计划, 本轮账单); 剩余步骤同样受MAX_PLAN_STEPS约束
    """
    # 执行情况排版: 一行一步, 模型好对照
    done_text = "\n".join(f"- {note}" for note in done_notes) or "(尚无完成的步骤)"
    messages = [
        {"role": "system", "content": PLANNER_PROMPT},
        {"role": "user", "content": (
            f"用户任务: {task}\n\n"
            f"原计划目标: {goal}\n\n"
            f"已执行情况:\n{done_text}\n\n"
            f"翻车步骤: {failed_info}\n\n"
            "请重新规划【剩余步骤】: 避开翻车原因(换工具用法/换思路/补前置步骤), "
            "steps里只列还没执行的步骤, step_no仍然从1开始编."
        )},
    ]

    r = llm_client.structured_chat(messages, AgentPlan, temperature=0.2, max_tokens=8000)

    plan = _parsed_plan(r)

    if len(plan.steps) > MAX_PLAN_STEPS:
        plan.steps = plan.steps[:MAX_PLAN_STEPS]

    # 如果这里我们的规划器依旧给出了空计划, 直接抛出
    if not plan.steps:
        raise ServiceError("重规划给出了空计划")

    return plan, r["usage"]


def _run_tool(name: str, args: dict) -> tuple[str, bool]:
    """
    执行一个工具步骤: 查工具单 -> 调用 -> (结果文本, 是否成功)
    """
    tool = tool_registry.TOOL_MAP.get(name)

    if tool is None:
        # 大模型幻觉了一个根本不存在的工具, 因此我们要念一遍菜单让它死心
        names = ", ".join(tool_registry.TOOL_MAP.keys())
        return f"工具执行失败: 计划里安排了\"{name}\", 但并没有这个工具(可用: {names})", False

    try:
        result = str(tool.invoke(args))
        return result, not result.startswith("工具执行失败")
    except Exception as e:
        return f"工具执行失败: {type(e).__name__}: {e}", False


def _run_think(step: AgentStep, task: str, done_notes: list[str]) -> tuple[str, dict]:
    """
    执行一个思考步骤: 不需要查数据, 大模型基于任务+已有的通过工具拿到的结果把本步骤想清楚
    """
    done_text = "\n".join(f"- {note}" for note in done_notes) or "(前面还没有产出)"

    messages = [
        {"role": "system", "content": THINK_STEP_PROMPT},
        {"role": "user", "content": f"任务: {task}\n\n已有进展:\n{done_text}\n\n当前步骤: {step.description}"},
    ]

    r = llm_client.chat(messages, temperature=0.2, max_tokens=8000, thinking=False)

    return r["content"], r["usage"]


def execute_step(step: AgentStep, task: str, done_notes: list[str]) -> tuple[str, bool, dict]:
    """
    执行器单步分发: 如果有工具名就走工具, 没有工具名就走思考
    """
    if step.tool_name:
        # 工具步骤: 参数由规划器在计划单里提前填好
        result, ok = _run_tool(step.tool_name, step.tool_args or {})
        return result, ok, {}

    # 思考步骤
    result, usage = _run_think(step, task, done_notes)

    return result, True, usage


def run_agent_stream(task: str, temperature: float | None = None):
    """
    Agent主循环(流式生成器): 规划 -> 逐步执行(如果失败重规划) -> 汇总报告
    """
    usage = {}  # 全程总账单
    start = time.perf_counter()  # 全程总秒表

    # 第一步: 规划
    plan, u = make_plan(task)
    usage = _merge_usage(usage, u)
    goal = plan.goal

    # 快照: 计划时间线的"实时沙盘", 每个步骤执行完更新状态; done帧带它落库, 历史回看原样重画
    views = _plan_to_views(plan)
    # 计划帧: 首帧, 前端需要拿它画出整张计划时间线
    yield {"type": "plan", "goal": goal, "steps": views}

    # 第二步: 执行循环
    pending = plan.steps  # 待执行队列
    executed = 0  # 已完成的步数
    replans = 0  # 已重规划的次数
    observations = []  # 观察记录(Agent四要素里面的"记忆")

    while pending:
        # 如果计划加上重规划的步数上限了, 剩余步骤跳过
        if executed >= TOTAL_STEP_LIMIT:
            for i in range(len(views) - len(pending), len(views)):
                views[i]["status"] = "skipped"
            observations.append(f"第{executed + 1}步及之后: 因总步数超过{TOTAL_STEP_LIMIT}步被熔断跳过")
            break
        # 全程序号接着排, 不用模型给的步骤号
        step = pending[0]
        pending = pending[1:]
        no = executed + 1

        # 快照里的对应位置为running(队头在快照中的位置=已完成的数量)
        views[no - 1]["status"] = "running"

        # 步骤开始帧: 前端把这一步的图标换成转圈
        yield {"type": "step_start", "stepNo": no}

        # 开工(工具/思考二选一)
        step_start = time.perf_counter()
        result, ok, u = execute_step(step, task, [o for o in observations])
        usage = _merge_usage(usage, u)
        elapsed_ms = round((time.perf_counter() - step_start) * 1000)
        executed += 1

        # 状态回写: 状态+完整结果(写入数据库的是全文, 帧里才是截断版)
        views[no - 1]["status"] = "done" if ok else "failed"
        views[no - 1]["result"] = result
        # 观察记录一句话写进汇总轮
        tool_tag = f"[{step.tool_name}]" if step.tool_name else "[思考]"
        observations.append(f"第{no}步{tool_tag} {step.description} -> {result}")
        # 步骤完成帧: 前端展示结果摘要
        yield {"type": "step_done", "stepNo": no, "ok": ok, "result": _cut(result), "elapsedMs": elapsed_ms}

        # 翻车检查: 如果失败但是还有余量就重规划
        if not ok and replans < MAX_REPLANS:
            replans += 1
            failed_info = f"第{no}步[{step.tool_name}] {step.description}, 结果: {result}"
            try:
                new_plan, u = replan(task, goal, observations, failed_info)
                usage = _merge_usage(usage, u)
                # 剩余步骤整体替换成新计划
                pending = new_plan.steps
                # 快照同步更换: 旧的剩余步骤直接退场, 新的剩余步骤进场
                views = views[:executed] + [_step_view(s, executed + i + 1) for i, s in enumerate(pending)]

                # 重规划帧: 前端要将时间线上的剩余步骤整体替换成新步骤
                yield {"type": "replan", "reason": f"第{no}步失败({result[:60]}...), 已重新规划剩余步骤",
                       "steps": views[executed:]}
            except ServiceError:
                observations.append(f"第{no}步失败后的重规划未成功, 按照原计划继续执行")

    # ===== 第3步: 汇总报告(交房验收, 唯一流式的环节) =====
    # 关键: 汇总必须等while循环把待执行队列跑空之后再做一次
    # (放进循环里会变成"每跑完一步就出一份报告", 前端delta是累加的, 最后拼出一堆自相矛盾的半截报告)
    done_text = "\n".join(f"- {o}" for o in observations)
    messages = [
        {"role": "system", "content": REPORT_PROMPT},
        {"role": "user", "content": f"任务: {task}\n\n执行记录:\n{done_text}"},
    ]
    # 汇总温度: 前端传了用前端的, 没传走0.7(报告要写得通顺, 不像规划那么死板)
    report_kwargs = {"thinking": False, "temperature": temperature if temperature is not None else 0.7}
    report = ""  # 报告全文(delta攒起来, interrupted时保住半截)

    for item in llm_client.chat_stream(messages, **report_kwargs):
        if item["type"] == "delta":
            report += item["content"]
            # 增量帧: 前端打字机渲染最终报告
            yield {"type": "delta", "content": item["content"]}
        elif item["type"] == "done":
            report = item["content"]  # 以done帧的全文为准(和delta拼接理论上等价, 拿现成的)
            usage = _merge_usage(usage, item["usage"])
        elif item["type"] == "interrupted":
            # 汇总轮中途断流: error帧带人话+快照, 已收的半截报告也带走(router负责落库)
            yield {"type": "error", "error": f"汇总生成中断: {item['error']}, 已保留部分报告",
                   "plan": {"goal": goal, "steps": views}, "result": report}
            return

    # ===== 收工: done帧交总账(报告全文+计划快照+账单+总耗时) =====
    yield {
        "type": "done",
        "content": report,
        "plan": {"goal": goal, "steps": views},  # 最终快照: 每步带最终状态与结果, 落库用它
        "usage": usage,
        "elapsedMs": round((time.perf_counter() - start) * 1000),
    }


def create_task(db: Session, user_id: int, task: str) -> dict:
    """
    接单: 任务开跑前先落一张running状态的单(哪怕后面全失败, 委托记录也在)
    """
    t = AgentTask(user_id=user_id, task=task, status="running")

    db.add(t)
    db.commit()
    db.refresh(t)  # 回读: 拿数据库发的id

    return AgentTaskOut.model_validate(t).model_dump(by_alias=True)


def save_result(db: Session, task_id: int, user_id: int, plan: dict | None = None, result: str | None = None,
                status: str = "done", tokens: int | None = None, elapsed_ms: int | None = None) -> None:
    """
    结单: 任务收尾时回填最终快照/报告/账单
    只更新自己的单(id+user双条件), 查不到就安静返回(宁可少记, 不误伤别人的单)
    """
    t = db.execute(
        select(AgentTask).where(AgentTask.id == task_id, AgentTask.user_id == user_id)
    ).scalar_one_or_none()
    if t is None:
        return

    t.plan = plan
    t.result = result
    t.status = status
    t.tokens = tokens
    t.elapsed_ms = elapsed_ms

    db.commit()


def list_tasks(db: Session, user_id: int) -> list[dict]:
    """
    查用户的任务历史(按id倒序, 最新委托排最前)
    plan/result随行带出: 前端点开历史直接重画时间线, 不用再查详情
    """
    rows = db.execute(
        select(AgentTask).where(AgentTask.user_id == user_id).order_by(AgentTask.id.desc())
    ).scalars().all()

    return [AgentTaskOut.model_validate(t).model_dump(by_alias=True) for t in rows]
