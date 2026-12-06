"""
AI搜索引擎
流程: 理解问题 -> 联网搜索 -> 精度网页 -> 生成带引用的回答
"""
import time
from datetime import date, timedelta

from pydantic import Field, BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import logger
from models import SearchTask
from schemas.search import SearchTaskOut
from services.web_search_client import SearchServiceError

from services import llm_client, web_search_client

# 一次搜索取回的候选网页数
MAX_RESULTS = 8
# 引用摘要的截断长度(前端卡片只展示概要)
PREVIEW_CHARS = 120

# 精读网页数: 只深读排名最靠前的几条(Fetch按次计费, 控制调用量)
READ_TOP = 3
# 单页正文截断字符数: 控制拼进提示词的资料长度
READ_CHARS = 3000
# 优质结果分数线: rerank_score >= 1.5 为优质(官方口径)
GOOD_SCORE = 1.5

# 理解提示词: 判断要不要联网搜索, 提炼搜索词, 评估时效窗口
UNDERSTAND_PROMPT = (
    "你是搜索理解器, 负责判断用户问题是否需要联网搜索, 以及生成搜索词.\n"
    "\n"
    "【输出格式】只输出一个json对象, 不要任何解释:\n"
    '{"need_search": true, "search_query": "搜索词", "fresh_days": 0, "reason": "一句话理由"}\n'
    "\n"
    "【判断规则】\n"
    "- 问候、闲聊、自我介绍、写作翻译这类不依赖外部事实的问题, need_search 为false\n"
    "- 时事新闻、价格行情、版本发布、政策法规、人物动态这类依赖最新信息的问题, need_search 为 true\n"
    "- 拿不准就设为 true: 搜索一下总比编造强\n"
    "- search_query 提炼问题核心关键词, 是适合搜索引擎的短查询, 不要照抄整句\n"
    "- fresh_days 填时效窗口天数: 强时效问题(今天/昨天/本周)填7, 一般新闻资讯填90, 不依赖时效填0\n"
    "- reason 用一句话说明判断理由\n"
)

# 合成提示词: 只依据网页资料回答, 并标注引用编号
GENERATE_PROMPT = (
    "你是AI搜索助手. 只能依据下面给出的【网页资料】回答, 并在引用资料的句子后面标注编号, 例如 [1].\n"
    "回答要求: 用markdown组织, 先给结论再给依据; 资料里没有的信息如实说明\"公开资料中未找到\"; "
    "涉及时间、价格、版本的信息尽量注明资料日期; 不要在末尾罗列资料清单, 正文保持简洁准确."
)

# 直答提示词: 不需要搜索的闲聊问题
DIRECT_PROMPT = (
    "你是友好的AI助手. 当前问题不需要联网搜索(例如问候、闲聊、写作), 直接回答即可.\n"
    "回答简洁自然, 不要声称无法联网, 也不要提及搜索."
)


# 查询理解节点的结构化输出模型
class QueryPlan(BaseModel):
    """
    查询理解的结构化输出
    """
    # 是否需要联网搜索
    need_search: bool = Field(default=True, description="是否需要联网搜索")
    # 提炼后的搜索词
    search_query: str = Field(default="", description="提炼后的搜索词")
    # 时效窗口天数
    fresh_days: int = Field(default=0, description="时效窗口天数(0表示不限)")
    # 一句话判断理由
    reason: str = Field(default="", description="一句话判断理由")


def _understand(question: str) -> tuple[dict, dict]:
    """
    理解一步: 判断要不要搜索和提炼搜索词
    返回 [理解帧, token账单]
    """
    # 组装理解提示: 系统提示词和用户原始问题
    messages = [
        {"role": "system", "content": UNDERSTAND_PROMPT},
        {"role": "user", "content": question},
    ]
    # 结构化调用
    r = llm_client.structured_chat(messages, QueryPlan, temperature=0.1, max_tokens=2000)
    # 如果解析失败, 就按照需要搜索处理, 搜索词使用用户的原话
    plan = r["parsed"] or QueryPlan(need_search=True, search_query=question, reason="理解失败, 按需要搜索兜底")

    # 最终的决策: 模型说要搜索并且能凑出关键词才真的搜索
    need_search = plan.need_search and bool((plan.search_query or question).strip())
    # 搜索词: 模型提炼的优先使用, 没有的话就用用户的原话
    query = (plan.search_query or question).strip() if need_search else ""

    # 组装一下理解帧, 主入口直接转发给前端
    frame = {
        # 是否需要联网搜索
        "needSearch": need_search,
        # 本轮使用的搜索词
        "query": query,
        # 时效窗口天数
        "freshDays": plan.fresh_days if need_search else 0,
        # 一句话判断理由
        "reason": plan.reason
    }

    # 返回这一步的理解帧和这一步的账单
    return frame, r["usage"]


def _cut(text: str, limit: int) -> str:
    """
    截断长文本, 用于预览与提示词减负
    """
    # 统一转成字符串, 防止调用方传非字符串类型
    text = str(text)

    # 超出上限就截断并追加省略号, 否则原样返回
    return text[:limit] + "..." if len(text) > limit else text


def _apply_fresh(query: str, fresh_days: int) -> str:
    """
    时效语法拼接: 把"最近N天"翻译成搜索引擎的 after:起始日期 语法
    例: "deepseek 新模型" + 7天 -> "deepseek 新模型 after:2026-10-25"
    """
    # 没有时效要求, 原样返回
    if fresh_days <= 0:
        return query

    # 窗口起点 = 今天 - N天
    start = date.today() - timedelta(days=fresh_days)

    # 拼接官方搜索语法: 只保留年月日
    return f"{query} after:{start.isoformat()}"


def _search_web(question: str, query: str, fresh_days: int) -> tuple[dict, list[dict]]:
    """
    搜索一步: 调搜索接口拿候选网页, 整形出带编号的候选列表
    返回(搜索帧, 候选网页列表); 接口故障时向上抛SearchServiceError, 由主入口发错误帧
    """
    # 时效要求拼进搜索词(比如 after:2026-10-25)
    search_query = _apply_fresh(query, fresh_days)
    # 调搜索接口: 摘要模式(不带正文, 正文交给精读环节按需抓)
    rows = web_search_client.search(search_query, count=MAX_RESULTS, ori_question=question)

    # 结果整形: 自己再按评分降序排一遍(不假设外部一定有序)
    rows.sort(key=lambda h: h["score"], reverse=True)
    # URL去重 + 分配全局编号(编号与引用编号一致, 时间线和引用卡对得上)
    hits = []
    # 已见链接集合
    seen_urls = set()
    # 逐条处理搜索结果
    for h in rows:
        # 链接为空或重复的直接跳过
        if not h["url"] or h["url"] in seen_urls:
            continue

        # 记录已见链接
        seen_urls.add(h["url"])
        # 分配编号后追加进候选列表
        hits.append({**h, "no": len(hits) + 1})

    # 组装搜索帧: 只带前端展示要用的摘要字段
    frame = {
        # 实际发出的搜索词(含时效语法)
        "query": search_query,
        # 候选网页摘要列表
        "items": [
            {
                # 编号
                "no": h["no"],
                # 标题
                "title": h["title"],
                # 链接
                "url": h["url"],
                # 站点名
                "siteName": h["siteName"],
                # 发布日期(截取前10位: 2026-10-25)
                "date": (h["date"] or "")[:10],
                # 相关度评分
                "score": h["score"],
                # 短摘要(超长截断)
                "snippet": _cut(h["snippet"], PREVIEW_CHARS),
            }
            # 遍历候选网页
            for h in hits
        ],
    }

    # 返回搜索帧与候选网页列表(列表留给精读环节用, 含summary等全字段)
    return frame, hits


def _read_pages(hits: list[dict]) -> tuple[dict, list[dict]]:
    """
    精读一步: 挑重点网页抓Markdown正文, 抓取失败用长摘要兜底
    返回(精读帧, 精读资料列表)
    """
    # 精读名单: 优质结果(score>=1.5)优先, 名额不满用其余候选补齐
    good = [h for h in hits if h["score"] >= GOOD_SCORE][:READ_TOP]
    # 排除已入选的优质结果
    rest = [h for h in hits if h["score"] < GOOD_SCORE]
    # 优质优先 + 普通补齐
    read_list = good + rest[:READ_TOP - len(good)]

    # 精读资料列表(带正文, 拼进回答提示词)
    read_items = []
    # 精读汇报列表: 每页的成败与字数, 单独收集(精读帧只发概要不发全文)
    read_report = []
    # 逐页精读
    for h in read_list:
        # 正文与抓取成败标记
        content = ""
        ok = False
        # 抓取单页: 目标站点挂了/被拦截都算失败
        try:
            # 调Fetch接口拿Markdown正文
            page = web_search_client.fetch(h["url"])
            # 取正文
            content = page["content"]
            # 正文非空才算成功
            ok = bool(content.strip())
        except SearchServiceError as e:
            # 抓取失败是常态(404很常见), 只记日志不中断
            logger.warning(f"网页抓取失败: {h['url']}: {e.message}")
        # 抓取失败兜底: 用搜索接口给的长摘要代替正文, 资料不至于缺席

        if not ok:
            content = h["summary"] or h["snippet"]

        # 截断后收进精读资料列表
        read_items.append({**h, "content": content[:READ_CHARS]})
        # 收进汇报列表: 成败与参与合成的字符数
        read_report.append({"no": h["no"], "title": h["title"], "ok": ok,
                            "chars": len(content[:READ_CHARS])})

    # 组装精读帧
    frame = {"items": read_report}

    # 返回精读帧与精读资料列表
    return frame, read_items


def _merge_usage(base: dict, extra: dict) -> dict:
    """
    合并多轮模型调用的token账单
    """
    for key in ("input_tokens", "output_tokens", "total_tokens", "thinking_tokens"):
        base[key] = base.get(key, 0) + extra.get(key, 0)  # 没有就当0(第一轮base是空字典)

    return base


def _generate(question: str, need_search: bool, read_items: list[dict]):
    """
    合成一步: 资料拼装 + 流式生成回答
    产出两种消息: {"delta": 增量} 若干条, 最后一条 {"answer": 全文, "usage": 账单}
    """
    # 需要搜索: 依据网页资料回答
    if need_search:
        # 资料拼装: 每条带编号/标题/来源/日期/正文
        material = "\n\n".join(
            f"【资料{h['no']}】{h['title']}(来源: {h['siteName'] or h['url']}"
            f"{', 发布于 ' + h['date'][:10] if h['date'] else ''})\n{h['content']}"
            # 遍历精读资料
            for h in read_items
            # 没有搜到任何资料时给出明确占位
        ) or "(没有搜索到任何资料)"
        # 合成提示 + 问题与资料
        messages = [
            # 合成系统提示词
            {"role": "system", "content": GENERATE_PROMPT},
            # 用户问题与网页资料
            {"role": "user", "content": f"问题: {question}\n\n【网页资料】\n{material}"},
        ]
    # 不需要搜索: 闲聊直答
    else:
        # 直答提示 + 用户问题
        messages = [
            # 直答系统提示词
            {"role": "system", "content": DIRECT_PROMPT},
            # 用户原始问题
            {"role": "user", "content": question},
        ]

    # 流式生成回答, 逐条转发增量
    for item in llm_client.chat_stream(messages, temperature=0.3, thinking=False):
        # 正文增量
        if item["type"] == "delta":
            # 吐给主入口一条增量消息
            yield {"delta": item["content"]}
        # 流结束帧
        elif item["type"] == "done":
            # 吐给主入口收尾消息: 全文与账单
            yield {"answer": item["content"], "usage": item["usage"]}


def run_search_stream(db: Session, question: str):
    """
    AI搜索主入口: 理解 -> 搜索 -> 精读 -> 合成, 逐帧吐出过程与回答
    帧类型: understand理解 / search搜索 / read精读 / delta回答增量 / done完成 / error错误
    """
    # 总账单
    usage = {}
    # 回答全文
    answer = ""
    # 轨迹事件流
    events = []
    # 引用网页列表(参与合成的精读资料)
    citations = []
    # 开始计时
    start = time.perf_counter()

    # ===== 第1步 理解: 判断要不要搜、怎么搜 =====
    # 理解帧与这一步的账单
    frame, usage_u = _understand(question)
    # 记账
    usage = _merge_usage(usage, usage_u)
    # 记录到轨迹
    events.append({"kind": "understand", **frame})
    # 转发理解帧
    yield {"type": "understand", **frame}

    # 候选网页列表(带全局编号)
    hits = []
    # 精读资料列表(带正文)
    read_items = []
    # 需要搜索才走第2、3步
    if frame["needSearch"]:
        # ===== 第2步 搜索: 拿候选网页 =====
        try:
            # 搜索帧与候选列表
            s_frame, hits = _search_web(question, frame["query"], frame["freshDays"])
        # 搜索接口故障: 发错误帧并结束(由路由层落库为failed)
        except SearchServiceError as e:
            yield {"type": "error", "error": e.message}
            return
        # 记录到轨迹
        events.append({"kind": "search", **s_frame})
        # 转发搜索帧
        yield {"type": "search", **s_frame}

        # ===== 第3步 精读: 挑重点网页抓全文 =====
        # 精读帧与精读资料
        r_frame, read_items = _read_pages(hits)
        # 记录到轨迹
        events.append({"kind": "read", **r_frame})
        # 转发精读帧
        yield {"type": "read", **r_frame}

    # 引用列表 = 参与合成的精读资料(前端渲染成可点击的引用卡)
    citations = [
        {
            # 编号(与正文引用标号一致)
            "no": h["no"],
            # 标题
            "title": h["title"],
            # 链接
            "url": h["url"],
            # 站点名
            "siteName": h["siteName"],
            # 发布日期
            "date": (h["date"] or "")[:10],
            # 短摘要
            "snippet": _cut(h["snippet"], PREVIEW_CHARS),
        }
        # 遍历精读资料
        for h in read_items
    ]

    # ===== 第4步 合成: 资料拼装 + 流式生成 =====
    for msg in _generate(question, frame["needSearch"], read_items):
        # 增量消息: 直接转发给前端
        if "delta" in msg:
            # 转发增量帧
            yield {"type": "delta", "content": msg["delta"]}
        # 收尾消息: 记全文与账单
        elif "answer" in msg:
            # 记录最终回答全文
            answer = msg["answer"]
            # 记账
            usage = _merge_usage(usage, msg["usage"])

    # ===== 第5步 结束帧: 回答全文 + 轨迹快照 + 账单 =====
    yield {
        # 帧类型
        "type": "done",
        # 回答全文
        "content": answer,
        # 轨迹快照: 历史回看直接重画
        "transcript": {"events": events, "citations": citations},
        # 总账单
        "usage": usage,
        # 总耗时(毫秒)
        "elapsedMs": round((time.perf_counter() - start) * 1000),
    }


def create_task(db: Session, user_id: int, question: str):
    """
    创建任务: 先创建一条状态为执行中的记录, 保证历史里能看到这次搜索
    """
    # 新建running状态的任务
    task = SearchTask(user_id=user_id, question=question, status="running")

    # 加入会话
    db.add(task)
    # 提交事务
    db.commit()
    # 回读数据库中自增的id
    db.refresh(task)

    # 转成前端的驼峰命名方式的参数
    return SearchTaskOut.model_validate(task).model_dump(by_alias=True)


def save_result(db: Session, task_id: int, user_id: int, transcript: dict | None = None,
                answer: str | None = None, status: str = "done",
                tokens: int | None = None, elapsed_ms: int | None = None) -> None:
    """
    回填任务结果: 只更新当前用户自己的任务
    """
    # 按任务id+用户id双条件查询
    task = db.execute(
        select(SearchTask).where(SearchTask.id == task_id, SearchTask.user_id == user_id)
    ).scalar_one_or_none()
    # 查不到就安静返回, 不影响流收尾
    if task is None:
        return

    # 覆盖搜索轨迹
    task.transcript = transcript
    # 覆盖最终回答
    task.answer = answer
    # 更新状态
    task.status = status
    # 更新token总账
    task.tokens = tokens
    # 更新耗时
    task.elapsed_ms = elapsed_ms

    # 提交修改
    db.commit()


def list_tasks(db: Session, user_id: int) -> list[dict]:
    """
    查询用户的搜索历史(最新的排最前), 轨迹与回答随行带出
    """
    # 按id倒序查当前用户的全部任务
    rows = db.execute(
        select(SearchTask).where(SearchTask.user_id == user_id).order_by(SearchTask.id.desc())
    ).scalars().all()

    # 转成前端驼峰出参列表
    return [SearchTaskOut.model_validate(t).model_dump(by_alias=True) for t in rows]
