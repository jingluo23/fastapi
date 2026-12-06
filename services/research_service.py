"""
研究引擎
流程: 研究规划 -> 按节采集 -> 缺口反思采集补充 -> 分节写作 -> 全文组装
"""
import time

from pydantic import Field, BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import logger
from models import ResearchReport
from schemas.research import ResearchReportOut
from services import llm_client, web_search_client
from services.web_search_client import SearchServiceError

# 章节数量下限: 少于这个数说明规划不可用, 用兜底大纲
MIN_SECTIONS = 3

# 章节数量上限: 控制采集与写作的成本
MAX_SECTIONS = 6

# 每个检索词取回的候选网页数
HITS_PER_QUERY = 4

# 每节最多精读的网页数(正文抓取按次计费, 控制调用量)
READ_PER_SECTION = 2

# 单页正文截断字符数: 控制拼进写作提示词的资料长度
READ_CHARS = 2000

# 第二轮最多补搜条数
MAX_GAP_QUERIES = 3

# 引用摘要的截断长度(前端展示用)
PREVIEW_CHARS = 120

# 规划提示词: 把研究主题拆成可执行的章节大纲
PLAN_PROMPT = (
    "你是研究报告的规划器, 负责把一个研究主题拆成可执行的章节大纲.\n"
    "\n"
    "【输出格式】只输出一个json对象, 不要任何解释:\n"
    '{"title": "报告标题", "sections": [{"title": "章节标题", '
    '"points": ["章节要点1", "章节要点2"], "queries": ["检索词1"]}]}\n'
    "\n"
    "【规划规则】\n"
    "- 章节数量 3 到 6 个, 分别覆盖背景/现状/关键问题/趋势等不同侧面, 章节之间不要重复\n"
    "- 每个章节给出 2 到 4 条要点, 说明这一章要写什么\n"
    "- 每个章节给出 1 到 2 个检索词, 检索词要短且适合搜索引擎, 不要照抄主题原句\n"
    "- 报告标题要具体, 能直接作为文章标题\n"
)

# 缺口审查提示词: 根据已有材料判断哪些章节还需要补搜
GAP_PROMPT = (
    "你是研究资料审查员, 负责检查现有材料是否足以支撑章节写作, 并给出补充检索词.\n"
    "\n"
    "【输出格式】只输出一个json对象, 不要任何解释:\n"
    '{"gaps": [{"section_no": 1, "query": "补充检索词"}], "reason": "一句话原因"}\n'
    "\n"
    "【审查规则】\n"
    "- 材料少于 2 条的章节判为材料不足, 需要补充检索\n"
    "- 补充检索词针对缺口, 比原有检索词更具体\n"
    "- 最多给 3 条补充检索词, 材料已经充足的章节不要重复给\n"
    "- 所有章节材料都充足时, gaps 返回空列表\n"
)

# 分节写作提示词: 只依据本节材料写, 引用标编号, 资料不足要诚实
WRITE_PROMPT = (
    "你是研究报告的撰写者, 只依据本节给出的【材料】写作, 不要使用材料之外的事实.\n"
    "\n"
    "【写作要求】\n"
    "- 输出 500 到 700 字, 用 markdown 分段, 不要写章节标题(标题由程序添加)\n"
    "- 引用材料中的信息时, 在句末标注编号, 例如 [1], 编号就是材料序号\n"
    "- 材料没有覆盖的内容写\"公开资料未提供\", 不要编造数据、时间和结论\n"
    "- 语气客观, 不用营销式表达, 不用\"我们\"\n"
)

# 摘要提示词: 读各节草稿写一段执行摘要
SUMMARY_PROMPT = (
    "你是报告编辑, 负责根据各章节草稿写一段执行摘要.\n"
    "\n"
    "【要求】\n"
    "- 200 字以内, 写成一段话\n"
    "- 概括研究的核心结论, 不要出现引用编号\n"
    "- 只依据草稿内容, 不要补充草稿之外的信息\n"
)


# 章节规划的结构化输出模型
class SectionPlan(BaseModel):
    """
    单个章节的规划结果
    """
    # 章节标题
    title: str = Field(default="", description="章节标题")
    # 本章要点
    points: list[str] = Field(default_factory=list, description="章节要点")
    # 本章检索词
    queries: list[str] = Field(default_factory=list, description="检索词")


# 研究大纲的结构化输出模型
class ResearchPlan(BaseModel):
    """
    整份研究报告的大纲
    """
    # 报告标题
    title: str = Field(default="", description="报告标题")
    # 章节列表
    sections: list[SectionPlan] = Field(default_factory=list, description="章节列表")


# 单条缺口的结构化输出模型
class GapItem(BaseModel):
    """
    一条材料缺口
    """
    # 材料不足的章节序号
    section_no: int = Field(default=0, description="材料不足的章节序号")
    # 补充检索词
    query: str = Field(default="", description="补充检索词")


# 缺口清单的结构化输出模型
class GapPlan(BaseModel):
    """
    缺口审查结果
    """
    # 缺口列表
    gaps: list[GapItem] = Field(default_factory=list, description="缺口列表")
    # 一句话原因
    reason: str = Field(default="", description="一句话原因")


def _merge_usage(base: dict, extra: dict) -> dict:
    """
    合并多轮模型调用的token账单
    """
    for key in ("input_tokens", "output_tokens", "total_tokens", "thinking_tokens"):
        base[key] = base.get(key, 0) + extra.get(key, 0)  # 没有就当0(第一轮base是空字典)

    return base


def _cut(text: str, limit: int) -> str:
    """
    帧里专用的结果截断: 超长文本只留前limit个字+省略号, 防止SSE帧刷屏
    (完整结果不受影响, 会原样进快照落库)
    """
    text = str(text)

    return text[:limit] + "..." if len(text) > limit else text


def _fallback_plan(topic: str) -> dict:
    """
    兜底大纲: 规划失败的时候也能继续研究
    """
    # 四个通用章节: 背景/现状/关键问题/趋势
    raw_sections = [
        ("背景与定义", ["主题的由来与范围", "核心概念与参与方"], [f"{topic} 背景 定义"]),
        ("现状与进展", ["当前的主要做法", "近期的重要变化"], [f"{topic} 现状 进展"]),
        ("关键问题与挑战", ["落地中的主要障碍", "争议与限制"], [f"{topic} 挑战 问题"]),
        ("趋势与展望", ["下一步的发展方向", "可能的影响"], [f"{topic} 趋势 展望"]),
    ]
    # 逐个章节组装成统一的一个结构
    sections = [
        {"no": i + 1, "title": title, "points": points, "queries": queries}
        for i, (title, points, queries) in enumerate(raw_sections)
    ]

    # 返回一个通用的兜底大纲
    return {"title": f"{topic}研究报告", "sections": sections}


def _norm_section(section: SectionPlan, no: int, topic: str) -> dict:
    """
    规整整个章节: 标题/要点/检索词 都需要做清洗和兜底
    """
    # 标题为空时给一个可读的占位标题
    title = (section.title or "").strip() or f"第{no}部分"
    # 要点: 去空白, 最多保留4条
    points = [p.strip() for p in section.points if p.strip()][:4]
    # 检索词: 去空白, 去重, 最多保留2条
    queries = []
    for q in section.queries:
        q = (q or "").strip()
        if q and q not in queries:
            queries.append(q)

    # 检索词为空时用"主题+标题"兜底
    if not queries:
        queries = [f"{topic} {title}"]

    # 返回规整后的章节
    return {"no": no, "title": title, "points": points, "queries": queries[:2]}


def _plan(topic: str) -> tuple[dict, dict]:
    """
    规划一步: 主题 -> 报告标题 + 章节大纲
    返回(大纲, token账单)
    """
    # 组装提示词以及用户主题
    messages = [
        {"role": "system", "content": PLAN_PROMPT},
        {"role": "user", "content": f"研究主题: {topic}"},
    ]
    # 结构化调用: 如果解析失败 parsed 为None
    r = llm_client.structured_chat(messages, ResearchPlan, temperature=0.3, max_tokens=10000)
    # 取出解析结果
    parsed = r["parsed"]

    # 如果解析失败或者章节太少: 直接用通用的四章进行兜底
    if parsed is None or len(parsed.sections) < MIN_SECTIONS:
        logger.warning(f"研究规划解析失败, 使用兜底大纲: {topic}")
        return _fallback_plan(topic), r["usage"]

    # 如果超过章节数量上限, 就只保留前6章
    sections = [_norm_section(s, i + 1, topic) for i, s in enumerate(parsed.sections[:MAX_SECTIONS])]
    # 如果报告标题为空时, 用主题进行拼接
    title = (parsed.title or "").strip() or f"{topic}研究报告"

    # 返回规整后的大纲和账单
    return {"title": title, "sections": sections}, r["usage"]


def _collect_section(topic: str, section: dict, seen_urls: set, start_no: int,
                     queries: list[str] | None = None, read_limit: int = READ_PER_SECTION):
    """
    采集一节: 根据检索词来搜索候选网页, 并且挑选重点的网页抓取正文, 产出资料
    seen_urls: 全局已经抓取的链接集合(跨节同一网页下只抓一次)
    start_no: 本节第一条材料的全局编号
    返回(采集帧, 精读帧, 新材料列表)
    """
    # 本节要跑的检索词: 补搜时由调用方指定, 默认取章节规划的前两条
    search_queries = queries if queries is not None else section["queries"][:2]
    # 本节候选网页
    candidates = []
    # 逐个检索词搜索
    for query in search_queries:
        # 单条检索失败不影响整节, 记日志后继续
        try:
            rows = web_search_client.search(query, count=HITS_PER_QUERY, ori_question=topic)
        except SearchServiceError as e:
            logger.warning(f"研究搜索失败[{section['title']}]: {query}: {e.message}")
            continue
        # 按评分降序
        rows.sort(key=lambda h: h["score"], reverse=True)
        # 逐条过滤: 空链接/已抓取/本节重复都跳过
        for h in rows:
            if not h["url"] or h["url"] in seen_urls:
                continue
            if any(c["url"] == h["url"] for c in candidates):
                continue
            # 附带命中的检索词, 方便排查
            candidates.append({**h, "query": query})

    # 本节候选再按评分排序, 取前 read_limit 条精读
    candidates.sort(key=lambda h: h["score"], reverse=True)
    read_list = candidates[:read_limit]

    # 新材料列表(带正文与全局编号)
    evidence = []
    # 精读汇报列表(成败与字数)
    read_report = []
    # 下一条材料的编号
    no = start_no
    # 逐条精读
    for h in read_list:
        # 标记链接已抓取: 后续章节不再重复抓
        seen_urls.add(h["url"])
        # 正文与抓取成败
        content = ""
        ok = False
        # 单页抓取失败是常态(404/反爬), 只记日志不中断
        try:
            page = web_search_client.fetch(h["url"])
            content = page["content"]
            ok = bool(content.strip())
        except SearchServiceError as e:
            logger.warning(f"研究网页抓取失败: {h['url']}: {e.message}")
        # 抓取失败用长摘要兜底, 材料不至于缺席
        if not ok:
            content = h["summary"] or h["snippet"]
        # 收进材料库: 带全局编号与归属章节
        evidence.append({
            "no": no,
            "sectionNo": section["no"],
            "sectionTitle": section["title"],
            "query": h["query"],
            "title": h["title"],
            "url": h["url"],
            "siteName": h["siteName"],
            "date": (h["date"] or "")[:10],
            "snippet": _cut(h["snippet"], PREVIEW_CHARS),
            "content": content[:READ_CHARS],
        })
        # 精读汇报: 编号/标题/成败/字数
        read_report.append({"no": no, "title": h["title"], "ok": ok, "chars": len(content[:READ_CHARS])})
        # 编号自增
        no += 1

    # 采集帧: 本节检索词与候选网页摘要(不编号, 编号只给真正读过的材料)
    collect_frame = {
        "sectionNo": section["no"],
        "sectionTitle": section["title"],
        "queries": search_queries,
        "items": [
            {
                "title": h["title"],
                "url": h["url"],
                "siteName": h["siteName"],
                "date": (h["date"] or "")[:10],
                "score": h["score"],
                "snippet": _cut(h["snippet"], PREVIEW_CHARS),
            }
            for h in candidates
        ],
    }
    # 精读帧: 本节材料的成败与字数
    read_frame = {"sectionNo": section["no"], "items": read_report}

    # 返回两帧与新材料
    return collect_frame, read_frame, evidence


def _reflect(topic: str, sections: list[dict], evidence: list[dict]) -> tuple[dict, list[dict], dict]:
    """
    反思一步: 检查各节材料是否足够, 给出第二轮补搜清单
    返回(反思帧, 补搜清单, token账单)
    """
    # 统计每节已有材料数
    counts = {s["no"]: len([e for e in evidence if e["sectionNo"] == s["no"]]) for s in sections}
    # 组装审查材料: 每节标题/材料数/材料标题
    lines = []
    for s in sections:
        lines.append(f"第{s['no']}章 {s['title']}: 材料 {counts[s['no']]} 条")
        # 最多列3条材料标题, 给模型判断依据
        for e in [x for x in evidence if x["sectionNo"] == s["no"]][:3]:
            lines.append(f"  - {e['title']}")

    # 审查提示: 系统提示词与章节材料清单
    messages = [
        {"role": "system", "content": GAP_PROMPT},
        {"role": "user", "content": f"研究主题: {topic}\n\n【章节与材料】\n" + "\n".join(lines)},
    ]
    # 结构化调用
    r = llm_client.structured_chat(messages, GapPlan, temperature=0.2, max_tokens=1500)
    # 取出解析结果
    parsed = r["parsed"]

    # 校验模型给出的缺口: 章节合法/检索词非空/去重/数量上限
    gaps = []
    if parsed is not None:
        seen = set()
        for g in parsed.gaps:
            section_no = g.section_no
            query = (g.query or "").strip()
            # 章节序号必须在范围内, 检索词不能为空
            if section_no not in counts or not query:
                continue
            # 同章节同检索词只留一条
            key = (section_no, query)
            if key in seen:
                continue
            seen.add(key)
            gaps.append({"sectionNo": section_no, "query": query})
            # 达到上限就停止
            if len(gaps) >= MAX_GAP_QUERIES:
                break

    # 模型没给出缺口时做兜底: 材料最少的章节补一条
    if not gaps:
        # 找到材料最少的章节
        target = min(sections, key=lambda s: counts[s["no"]])
        # 只有确实不足(少于2条)才补搜, 避免无意义的第二轮
        if counts[target["no"]] < READ_PER_SECTION:
            gaps = [{"sectionNo": target["no"], "query": f"{target['title']} 最新进展"}]

    # 补齐章节标题, 方便前端展示
    gap_items = [
        {**g, "sectionTitle": next(s["title"] for s in sections if s["no"] == g["sectionNo"])}
        for g in gaps
    ]
    # 反思帧
    frame = {
        "gaps": gap_items,
        "reason": (parsed.reason if parsed is not None else "") or ("材料不足, 自动补搜" if gaps else "材料已足够"),
    }

    # 返回反思帧/补搜清单/账单
    return frame, gap_items, r["usage"]


def _write_section(topic: str, section: dict, evidence: list[dict]):
    """
    写作一节: 本节材料 + 章节要点 -> 流式草稿
    产出两种消息: {"delta": 增量} 若干条, 最后一条 {"text": 全文, "usage": 账单}
    """
    # 只取本节材料
    items = [e for e in evidence if e["sectionNo"] == section["no"]]
    # 没有材料: 直接给出诚实的占位内容, 不调用模型
    if not items:
        text = "公开资料未提供足够信息, 本节暂缺。"
        yield {"delta": text}
        yield {"text": text, "usage": {}}
        return

    # 材料拼装: 编号/标题/来源/日期/正文
    material = "\n\n".join(
        f"【材料{e['no']}】{e['title']}(来源: {e['siteName'] or e['url']}"
        f"{', 发布于 ' + e['date'] if e['date'] else ''})\n{e['content']}"
        for e in items
    )
    # 写作提示: 系统提示词 + 主题/章节/要点/材料
    messages = [
        {"role": "system", "content": WRITE_PROMPT},
        {"role": "user", "content": (
            f"研究主题: {topic}\n章节标题: {section['title']}\n"
            f"章节要点: {'; '.join(section['points']) or '(无)'}\n\n【材料】\n{material}"
        )},
    ]

    # 流式写作, 逐条转发增量
    for item in llm_client.chat_stream(messages, temperature=0.4, max_tokens=2000, thinking=False):
        if item["type"] == "delta":
            yield {"delta": item["content"]}
        elif item["type"] == "done":
            yield {"text": item["content"], "usage": item["usage"]}


def _summarize(topic: str, drafts: list[dict]) -> tuple[str, dict]:
    """
    摘要一步: 读各节草稿, 写一段执行摘要
    返回(摘要, token账单)
    """
    # 草稿为空时返回占位摘要
    if not drafts:
        return "本报告未生成有效内容。", {}

    # 拼装各节草稿(每节截断500字, 控制输入长度)
    material = "\n\n".join(f"【{d['title']}】\n{_cut(d['content'], 500)}" for d in drafts)
    # 摘要提示
    messages = [
        {"role": "system", "content": SUMMARY_PROMPT},
        {"role": "user", "content": f"研究主题: {topic}\n\n【章节草稿】\n{material}"},
    ]

    # 非流式调用, 摘要不需要逐字展示
    r = llm_client.chat(messages, temperature=0.3, max_tokens=500, thinking=False)

    # 返回摘要与账单
    return r["content"].strip(), r["usage"]


def _assemble(plan: dict, drafts: list[dict], summary: str, evidence: list[dict]) -> str:
    """
    组装一步: 标题 + 摘要 + 目录 + 章节正文 + 参考来源
    """
    # 报告标题
    lines = [f"# {plan['title']}", "", "## 执行摘要", "", summary, "", "## 目录", ""]
    # 目录: 章节序号与标题
    for d in drafts:
        lines.append(f"{d['no']}. {d['title']}")

    # 逐章正文
    for d in drafts:
        lines.append("")
        lines.append(f"## {d['no']}. {d['title']}")
        lines.append("")
        lines.append(d["content"])
    # 参考来源: 全局材料库(编号与正文引用一致)
    lines.append("")
    lines.append("## 参考来源")
    lines.append("")

    for e in evidence:
        lines.append(f"[{e['no']}] {e['title']} - {e['siteName'] or e['url']} - {e['url']}")

    # 返回完整 Markdown
    return "\n".join(lines)


def run_research_stream(db: Session, report_id: int, user_id: int, topic: str):
    """
    DeepResearch主入口: 规划 -> 采集 -> 反思补采 -> 写作 -> 组装, 逐帧吐出过程
    帧类型: plan规划 / collect采集 / read精读 / reflect反思 /
           write开始写作 / delta写作增量 / done完成 / error错误
    """
    # 总账单
    usage = {}
    # 轨迹事件流
    events = []
    # 材料库(全局编号)
    evidence = []
    # 全局已抓取链接: 跨节去重
    seen_urls = set()
    # 开始计时
    start = time.perf_counter()

    # ===== 第1步 规划: 主题变大纲 =====
    plan, usage_p = _plan(topic)
    # 记账
    usage = _merge_usage(usage, usage_p)
    # 状态推进到采集中
    update_status(db, report_id, user_id, "collecting")
    # 规划帧: 报告标题与章节大纲
    plan_frame = {"title": plan["title"], "sections": plan["sections"]}
    # 记录到轨迹
    events.append({"kind": "plan", **plan_frame})
    # 转发规划帧
    yield {"type": "plan", **plan_frame}

    # ===== 第2步 采集: 逐节搜索与精读 =====
    for section in plan["sections"]:
        # 本节采集帧/精读帧/新材料
        collect_frame, read_frame, new_evidence = _collect_section(
            topic, section, seen_urls, len(evidence) + 1)
        # 材料入库
        evidence.extend(new_evidence)
        # 记录采集事件
        events.append({"kind": "collect", "roundNo": 1, **collect_frame})
        # 转发采集帧
        yield {"type": "collect", "roundNo": 1, **collect_frame}
        # 记录精读事件
        events.append({"kind": "read", "roundNo": 1, **read_frame})
        # 转发精读帧
        yield {"type": "read", "roundNo": 1, **read_frame}

    # 一条材料都没采到时, 早失败, 不浪费写作预算
    if not evidence:
        yield {"type": "error", "error": "没有采集到任何可用资料, 研究已终止"}
        return

    # ===== 第3步 反思: 找缺口并补搜一轮 =====
    reflect_frame, gaps, usage_r = _reflect(topic, plan["sections"], evidence)
    # 记账
    usage = _merge_usage(usage, usage_r)
    # 记录反思事件
    events.append({"kind": "reflect", "roundNo": 2, **reflect_frame})
    # 转发反思帧
    yield {"type": "reflect", "roundNo": 2, **reflect_frame}

    # 有缺口才进第二轮
    for gap in gaps:
        # 找到缺口对应的章节
        section = next(s for s in plan["sections"] if s["no"] == gap["sectionNo"])
        # 补搜: 使用反思给出的检索词, 每节只补读1篇
        collect_frame, read_frame, new_evidence = _collect_section(
            topic, section, seen_urls, len(evidence) + 1,
            queries=[gap["query"]], read_limit=1)
        # 材料入库
        evidence.extend(new_evidence)
        # 记录采集事件(第二轮)
        events.append({"kind": "collect", "roundNo": 2, **collect_frame})
        # 转发采集帧
        yield {"type": "collect", "roundNo": 2, **collect_frame}
        # 记录精读事件(第二轮)
        events.append({"kind": "read", "roundNo": 2, **read_frame})
        # 转发精读帧
        yield {"type": "read", "roundNo": 2, **read_frame}

    # ===== 第4步 写作: 逐节流式生成草稿 =====
    update_status(db, report_id, user_id, "writing")
    # 章节草稿列表
    drafts = []
    for section in plan["sections"]:
        # 写作开始帧: 前端据此切换当前章节
        yield {"type": "write", "sectionNo": section["no"], "title": section["title"]}
        # 本节草稿
        draft = ""
        # 消费流式写作消息
        for msg in _write_section(topic, section, evidence):
            # 增量: 带章节序号转发, 前端按章节拼接
            if "delta" in msg:
                yield {"type": "delta", "sectionNo": section["no"], "content": msg["delta"]}
            # 收尾: 记全文与账单
            elif "text" in msg:
                draft = msg["text"]
                usage = _merge_usage(usage, msg["usage"])

        # 收集本节草稿
        drafts.append({"no": section["no"], "title": section["title"], "content": draft})
        # 记录写作事件(只记字数, 不重复存全文)
        events.append({"kind": "write", "sectionNo": section["no"], "title": section["title"],
                       "chars": len(draft)})

    # ===== 第5步 摘要 + 组装 =====
    summary, usage_s = _summarize(topic, drafts)
    # 记账
    usage = _merge_usage(usage, usage_s)
    # 组装完整报告
    report = _assemble(plan, drafts, summary, evidence)
    # 引用列表: 材料库的摘要字段(前端渲染成可点击的来源卡)
    citations = [
        {"no": e["no"], "title": e["title"], "url": e["url"], "siteName": e["siteName"],
         "date": e["date"], "snippet": e["snippet"]}
        for e in evidence
    ]

    # ===== 第6步 结束帧: 报告全文 + 轨迹快照 + 账单 =====
    yield {
        "type": "done",
        "content": report,
        "transcript": {"plan": plan, "events": events, "citations": citations},
        "usage": usage,
        "elapsedMs": round((time.perf_counter() - start) * 1000),
    }


def create_report(db: Session, user_id: int, topic: str):
    """
    创建报告任务: 先建一条 planning 记录, 保证历史里能看到这次研究
    """
    # 新建规划中状态的任务
    report = ResearchReport(user_id=user_id, topic=topic, status="planning")

    # 加入会话
    db.add(report)
    # 提交事务
    db.commit()
    # 回读自增id
    db.refresh(report)

    # 转成前端驼峰出参
    return ResearchReportOut.model_validate(report).model_dump(by_alias=True)


def update_status(db: Session, report_id: int, user_id: int, status: str) -> None:
    """
    更新任务状态: 只更新当前用户自己的任务
    """
    # 按报告id+用户id双条件查询
    report = db.execute(
        select(ResearchReport).where(ResearchReport.id == report_id, ResearchReport.user_id == user_id)
    ).scalar_one_or_none()

    # 查不到就安静返回
    if report is None:
        return

    # 更新状态
    report.status = status

    # 提交修改
    db.commit()


def save_result(db: Session, report_id: int, user_id: int, plan: dict | None = None,
                transcript: dict | None = None, report: str | None = None,
                status: str = "done", tokens: int | None = None,
                elapsed_ms: int | None = None) -> None:
    """
    回填研究结果: 只更新当前用户自己的任务
    """
    # 按报告id+用户id双条件查询
    row = db.execute(
        select(ResearchReport).where(ResearchReport.id == report_id, ResearchReport.user_id == user_id)
    ).scalar_one_or_none()

    # 查不到就安静返回
    if row is None:
        return

    # 覆盖大纲(只在传了值时更新)
    if plan is not None:
        row.plan = plan

    # 覆盖研究轨迹
    if transcript is not None:
        row.transcript = transcript

    # 覆盖最终报告
    if report is not None:
        row.report = report

    # 更新状态
    row.status = status
    # 更新token总账
    row.tokens = tokens
    # 更新耗时
    row.elapsed_ms = elapsed_ms

    # 提交修改
    db.commit()


def list_reports(db: Session, user_id: int) -> list[dict]:
    """
    查询用户的研究历史(最新的排最前), 轨迹与报告随行带出
    """
    # 按id倒序查当前用户的全部报告
    rows = db.execute(
        select(ResearchReport).where(ResearchReport.user_id == user_id).order_by(ResearchReport.id.desc())
    ).scalars().all()

    # 转成前端驼峰出参列表
    return [ResearchReportOut.model_validate(r).model_dump(by_alias=True) for r in rows]
