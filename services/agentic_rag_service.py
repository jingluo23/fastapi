"""
AgenticRAG 智能检索引擎
流程: 分析问题 -> 多知识库检索 -> 评估资料 -> 资料不足就改写查询再次检索 -> 生成带引用的回答
"""
import time
from typing import TypedDict

from langgraph.config import get_stream_writer
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from pydantic import Field, BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import logger
from models import AgenticRagTask
from schemas.agentic_rag import AgenticRagTaskOut
from services import rag_service, llm_client

# 最多检索几轮: 第一轮用分析节点的查询, 第二轮用评估节点给出的改写查询
MAX_ROUNDS = 2

# 单次最多参与检索的知识库数量
MAX_KBS = 3

# 每个知识库召回的块数
TOP_K_PER_KB = 3

# 证据总数上限: 控制拼进提示词的资料长度
MAX_EVIDENCE = 8

# 证据预览截断长度: 前端检索卡片和引用卡片只展示摘要
PREVIEW_CHARS = 120

# 评估节点读资料时每条截断的长度: 评估只需要判断覆盖面, 不需要全文
GRADE_CHARS = 240

# ==================== 提示词 ====================

# 分析提示词: 决定要不要检索、检索哪些库、首轮查询怎么写
ANALYZE_PROMPT = (
    "你是检索分析器, 负责判断用户问题是否需要查询知识库, 以及查询哪些知识库.\n"
    "\n"
    "【可用知识库】\n"
    "{kb_list}\n"
    "\n"
    "【输出格式】只输出一个json对象, 不要任何解释:\n"
    '{"need_retrieval": true, "kb_ids": [1], "query": "检索关键词"}\n'
    "\n"
    "【判断规则】\n"
    "- 只有问候、闲聊、自我介绍、感谢、告别这类不涉及事实查询的话, 才把 need_retrieval 设为 false\n"
    "- 其余问题一律 need_retrieval 为 true: 即使看起来是常识或通用技术问题, 也先查知识库确认\n"
    "- 需要检索时: 从可用知识库中挑出最相关的库(最多3个)填进 kb_ids\n"
    "- query 提炼问题里的关键词, 不要照抄整句, 便于向量检索和关键词检索\n"
    "- 只能填写清单里出现过的知识库ID, 不要编造\n"
)

# 评估提示词: 判断已有资料能否回答用户问题, 不足时给出下一步查询
GRADE_PROMPT = (
    "你是资料评估器, 负责判断检索到的资料能否回答用户问题.\n"
    "\n"
    "【输出格式】只输出一个json对象, 不要任何解释:\n"
    '{"sufficient": true, "missing": "", "next_query": ""}\n'
    "\n"
    "【判断规则】\n"
    "- 资料能覆盖问题的核心要点: sufficient 为 true, missing 和 next_query 都填空串\n"
    "- 资料不足: sufficient 为 false, missing 写明缺什么, next_query 给出一个不同角度的检索查询\n"
    "- next_query 不能和用户原问题、已有查询重复, 要换关键词或换表述\n"
)

# 回答提示词: 有资料时只依据资料回答, 并标注引用编号
GENERATE_PROMPT = (
    "你是知识库问答助手. 只能依据下面给出的【资料】回答, 资料里没有的内容直接说明"
    '"知识库中暂无相关内容", 不要编造.\n'
    "回答要求在引用资料的句子后面标注编号, 例如 [1]; 用markdown组织, 先给结论再给依据;\n"
    "不要在末尾罗列资料清单, 正文保持简洁准确."
)

# 直答提示词: 不需要检索的闲聊问题
DIRECT_PROMPT = (
    "你是友好的AI助手. 当前问题不需要查询知识库(例如问候、闲聊、自我介绍), 直接回答即可.\n"
    "回答简洁自然, 不要声称资料不足, 也不要调用工具."
)


# 分析节点的结构化输出模型
class AnalysisResult(BaseModel):
    """
    分析节点的结构化输出
    """
    # 是否需要检索知识库
    need_retrieval: bool = Field(default=True, description="是否需要检索知识库")
    # 选中的知识库ID列表
    kb_ids: list[int] = Field(default_factory=list, description="要检索的知识库ID列表")
    # 首轮检索查询
    query: str = Field(default="", description="首轮检索查询")


# 评估节点的结构化输出模型
class GradeResult(BaseModel):
    """
    评估节点的结构化输出
    """
    # 资料是否足够回答问题
    sufficient: bool = Field(default=False, description="资料是否足够")
    # 还缺少什么信息
    missing: str = Field(default="", description="缺少的信息说明")
    # 不足时给出的改写查询
    next_query: str = Field(default="", description="下一轮检索查询")


# 图的共享状态定义
class AgenticRagState(TypedDict):
    """
    图的共享状态: 每个节点读取并返回需要更新的字段
    """
    # 用户原始问题
    question: str
    # 参与检索的知识库ID列表(分析节点可以覆盖)
    kb_ids: list[int]
    # 已执行的检索轮数
    round_no: int
    # 当前轮使用的检索查询
    query: str
    # 是否需要检索
    need_retrieval: bool
    # 已累积的证据块(带编号)
    evidence: list
    # 评估结果: 资料是否足够
    sufficient: bool
    # 评估结果: 缺少什么
    missing: str
    # 评估结果: 下一轮查询(为空表示不再检索)
    next_query: str
    # 最终回答
    answer: str


def _merge_usage(base: dict, extra: dict) -> dict:
    """
    合并多轮模型调用的token账单
    """
    for key in ("input_tokens", "output_tokens", "total_tokens", "thinking_tokens"):
        base[key] = base.get(key, 0) + extra.get(key, 0)  # 没有就当0(第一轮base是空字典)

    return base


def _cut(text: str, limit: int) -> str:
    """
    截断长文本, 用于预览与提示词减负
    """
    # 统一转成字符串, 防止调用方传非字符串类型
    text = str(text)

    # 超出上限就截断并追加省略号, 否则原样返回
    return text[:limit] + "..." if len(text) > limit else text


def _search_knowledge(db: Session, kb_ids: list[int], query: str) -> list[dict]:
    """
    多库检索: 每个知识库走混合检索, 合并后按照分数排序并且去重
    """
    # 收集所有知识库返回的候选块
    rows = []
    # 步骤1: 逐个知识库检索; 单个库失败不影响其他库
    for kb_id in kb_ids[:MAX_KBS]:
        # 单个库的检索单独兜底, 避免一个库拖垮整次检索
        try:
            # 用混合检索(向量+关键词)召回本库的前几块
            rows.extend(rag_service.retrieve(db, kb_id, query, top_k=TOP_K_PER_KB, strategy="hybrid"))
        # 捕获单库检索异常
        except Exception as e:
            # 失败只记日志, 继续处理下一个库
            logger.warning(f"知识库{kb_id}检索失败: {e}")

    # 步骤2: 同一文档的同一块只保留最高分(跨库可能出现重复资料)
    best = {}
    # 逐条比较候选块
    for row in rows:
        # 去重键: 文档名 + 块序号
        key = (row["docName"], row["chunkIndex"])
        # 第一次出现, 或当前分数更高时保留
        if key not in best or row["score"] > best[key]["score"]:
            # 写入/覆盖为更优的一条
            best[key] = row

    # 步骤3: 按相关度降序, 取证据条数上限
    ranked = sorted(best.values(), key=lambda r: r["score"], reverse=True)[:MAX_EVIDENCE]

    # 统一整理成证据结构, 供检索节点编号与前端展示
    return [
        {
            # 来源文档名
            "docName": r["docName"],
            # 文档内的块序号
            "chunkIndex": r["chunkIndex"],
            # 相关度分数, 保留四位小数
            "score": round(float(r["score"]), 4),
            # 块原文, 用于拼回答提示词
            "content": r["content"],
            # 块摘要, 用于前端检索卡片和引用卡片
            "preview": _cut(r["content"], PREVIEW_CHARS),
        }
        # 遍历排序后的证据
        for r in ranked
    ]


def _build_graph(db: Session, fixed_kb_ids: list[int], kbs: list[dict]):
    """
    构建检索图
    """
    # 知识库ID -> 名称: 给前端展示选库结果
    kb_map = {k["id"]: k["name"] for k in kbs}

    def analyze_node(state: AgenticRagState) -> dict:
        """
        分析节点: 判断是否检索、选择知识库、生成首轮查询
        """
        # 获取当前节点的流写入器, 用于发送自定义帧
        sw = get_stream_writer()
        # 步骤1: 知识库清单写入提示词
        kb_list = "\n".join(
            # 每个库一行: id / 名称 / 描述前60字
            f"- id={k['id']} 名称={k['name']} 描述={(k.get('description') or '(无)')[:60]}"
            # 遍历可用知识库
            for k in kbs
            # 没有任何知识库时给出明确占位
        ) or "(没有可用知识库)"
        # 组装系统提示与用户问题
        messages = [
            # 把库清单替换进提示词占位符
            {"role": "system", "content": ANALYZE_PROMPT.replace("{kb_list}", kb_list)},
            # 用户原始问题
            {"role": "user", "content": state["question"]},
        ]

        # 步骤2: 结构化调用; 解析失败时走兜底, 不让流程中断
        r = llm_client.structured_chat(messages, AnalysisResult, temperature=0.1, max_tokens=800)
        # 上报本轮token账单
        sw({"usage": r["usage"]})
        # 取出解析后的结构化结果
        parsed = r["parsed"]
        # 解析失败时构造兜底结果
        if parsed is None:
            # 有库就按需要检索处理, 查询用用户原话
            parsed = AnalysisResult(need_retrieval=bool(kbs), kb_ids=[], query=state["question"])

        # 步骤3: 知识库范围按优先级确定: 前端指定 > 模型选择 > 清单前几个
        need_retrieval = parsed.need_retrieval and bool(kbs)

        # 前端明确指定了知识库时优先使用
        if fixed_kb_ids:
            # 过滤掉清单里不存在的库ID
            picked = [i for i in fixed_kb_ids if i in kb_map]
        # 前端未指定时采用模型选择的库
        else:
            # 同样过滤掉模型编造的库ID
            picked = [i for i in parsed.kb_ids if i in kb_map]

        # 需要检索但一个有效库都没选出来时
        if need_retrieval and not picked:
            # 兜底取清单前MAX_KBS个库
            picked = [k["id"] for k in kbs[:MAX_KBS]]

        # 不需要检索时
        if not need_retrieval:
            # 清空库列表, 避免后续误检索
            picked = []

        # 需要检索才保留查询, 否则置空
        query = (parsed.query or state["question"]).strip() if need_retrieval else ""

        # 步骤4: 发送分析帧, 前端据此画分析卡片
        payload = {
            # 是否需要检索
            "needRetrieval": need_retrieval,
            # 选中的知识库名称列表
            "kbNames": [kb_map[i] for i in picked],
            # 首轮检索查询
            "query": query,
        }
        # 发送分析帧给引擎
        sw({"analyze": payload})

        # 写回状态: 检索标记/库列表/查询/轮次归零
        return {"need_retrieval": need_retrieval, "kb_ids": picked, "query": query, "round_no": 0}

    def retrieve_node(state: AgenticRagState) -> dict:
        """
        检索节点: 按当前查询检索选中的知识库, 把新证据追加到状态
        """
        # 获取当前节点的流写入器
        sw = get_stream_writer()
        # 轮次加一: 第一轮用分析查询, 第二轮用改写查询
        round_no = state.get("round_no", 0) + 1
        # 优先使用改写查询, 没有就用原问题
        query = (state.get("query") or state["question"]).strip()

        # 步骤1: 多库检索
        rows = _search_knowledge(db, state.get("kb_ids") or [], query)

        # 步骤2: 与已有证据合并, 按文档名+块序号去重, 并分配全局编号
        evidence = list(state.get("evidence") or [])
        # 已有证据的去重键集合
        seen = {(e["docName"], e["chunkIndex"]) for e in evidence}
        # 本轮新增的证据
        added = []
        # 逐条处理本轮检索结果
        for row in rows:
            # 当前结果的去重键
            key = (row["docName"], row["chunkIndex"])
            # 重复证据或证据总数已满时跳过
            if key in seen or len(evidence) >= MAX_EVIDENCE:
                # 跳过本条
                continue

            # 记录新键, 防止本轮重复
            seen.add(key)
            # 分配全局编号: 接着已有证据往下排
            item = {**row, "no": len(evidence) + 1}
            # 追加到总证据列表
            evidence.append(item)
            # 记录本轮新增, 用于发送检索帧
            added.append({
                # 证据编号
                "no": item["no"],
                # 来源文档名
                "docName": item["docName"],
                # 块序号
                "chunkIndex": item["chunkIndex"],
                # 相关度分数
                "score": item["score"],
                # 摘要预览
                "preview": item["preview"],
            })

        # 步骤3: 发送检索帧
        sw({"retrieve": {"roundNo": round_no, "query": query, "items": added}})
        # 写回轮次/证据/当前查询
        return {"round_no": round_no, "evidence": evidence, "query": query}

    def grade_node(state: AgenticRagState) -> dict:
        """
        评估节点: 判断资料够不够, 不足时给出改写查询
        """
        # 获取当前节点的流写入器
        sw = get_stream_writer()
        # 取出已有证据
        evidence = state.get("evidence") or []

        # 没有证据时无需调用模型
        if not evidence:
            # 直接判为不足, 下一轮查询沿用原问题
            result = GradeResult(sufficient=False, missing="没有检索到相关资料",
                                 next_query=state["question"])
        # 有证据时交给模型评估
        else:
            # 步骤1: 把证据摘要交给模型评估
            material = "\n".join(
                # 每条证据一行: 编号/文档/块序号/截断后的原文
                f"[{e['no']}] {e['docName']} 第{e['chunkIndex']}块: {_cut(e['content'], GRADE_CHARS)}"
                # 遍历全部证据
                for e in evidence
            )
            # 组装评估提示
            messages = [
                # 评估系统提示词
                {"role": "system", "content": GRADE_PROMPT},
                # 用户问题与资料摘要
                {"role": "user", "content": f"问题: {state['question']}\n\n【资料】\n{material}"},
            ]
            # 结构化评估调用
            r = llm_client.structured_chat(messages, GradeResult, temperature=0.1, max_tokens=600)
            # 上报本轮账单
            sw({"usage": r["usage"]})
            # 解析失败时按资料足够处理, 避免反复检索
            result = r["parsed"] or GradeResult(sufficient=True)

        # 步骤2: 先发评估帧, 再发改写帧(前端时间线保持评估 -> 改写的顺序)
        sw({"grade": {"roundNo": state.get("round_no", 0),
                      # 资料是否足够
                      "sufficient": result.sufficient,
                      # 缺少什么信息
                      "missing": result.missing}})

        # 默认不再检索
        next_query = ""
        # 资料不足且还有检索轮次时才改写
        if not result.sufficient and state.get("round_no", 0) < MAX_ROUNDS:
            # 取出模型给出的改写查询
            next_query = (result.next_query or "").strip()

        # 有改写查询才发送改写帧
        if next_query:
            # 发送改写帧
            sw({"rewrite": {"roundNo": state.get("round_no", 0), "query": next_query}})

        # 写回评估结果/下一轮查询; 没有改写时保留当前查询
        return {"sufficient": result.sufficient, "missing": result.missing,
                "next_query": next_query, "query": next_query or state.get("query", "")}

    def generate_node(state: AgenticRagState) -> dict:
        """
        回答节点: 有资料时按资料作答并标注引用; 不需要检索时直接闲聊回答
        """
        # 获取当前节点的流写入器
        sw = get_stream_writer()
        # 取出已有证据
        evidence = state.get("evidence") or []

        # 不需要检索时走直答分支
        if not state.get("need_retrieval"):
            # 直答提示 + 用户问题
            messages = [
                # 直答系统提示词
                {"role": "system", "content": DIRECT_PROMPT},
                # 用户原始问题
                {"role": "user", "content": state["question"]},
            ]
        # 需要检索时走资料回答分支
        else:
            # 知识库分支: 资料为空也要明确告诉模型
            material = "\n\n".join(
                # 每条证据: 编号/来源/原文
                f"【资料{e['no']}】(来自 {e['docName']} 第{e['chunkIndex']}块)\n{e['content']}"
                # 遍历全部证据
                for e in evidence
                # 没有证据时给出明确占位
            ) or "(没有检索到任何资料)"
            # 资料回答提示 + 用户问题与资料
            messages = [
                # 回答系统提示词
                {"role": "system", "content": GENERATE_PROMPT},
                # 用户问题与资料全文
                {"role": "user", "content": f"问题: {state['question']}\n\n【资料】\n{material}"},
            ]

        # 收集流式回答全文
        answer = ""
        # 逐块消费流式输出
        for item in llm_client.chat_stream(messages, temperature=0.3, thinking=False):
            # 正文增量
            if item["type"] == "delta":
                # 累加全文
                answer += item["content"]
                # 转发增量帧给引擎
                sw({"delta": item["content"]})
            # 流结束帧
            elif item["type"] == "done":
                # 用完整回答校正累加结果
                answer = item["content"]
                # 上报本轮账单
                sw({"usage": item["usage"]})
        # 写回最终回答
        return {"answer": answer}

    def route_after_analyze(state: AgenticRagState) -> str:
        """
        分析后的路由: 需要检索就走检索, 否则直接回答
        """
        # 需要检索去retrieve, 否则去generate
        return "retrieve" if state.get("need_retrieval") else "generate"

    def route_after_grade(state: AgenticRagState) -> str:
        """
        评估后的路由: 有改写查询就再检索一轮, 否则生成回答
        """
        # 有改写查询就回检索, 否则去生成回答
        return "retrieve" if state.get("next_query") else "generate"

    # 组装图
    builder = StateGraph(AgenticRagState)
    # 注册分析节点
    builder.add_node("analyze", analyze_node)
    # 注册检索节点
    builder.add_node("retrieve", retrieve_node)
    # 注册评估节点
    builder.add_node("grade", grade_node)
    # 注册回答节点
    builder.add_node("generate", generate_node)
    # 起点接分析节点
    builder.add_edge(START, "analyze")
    # 分析后按是否需要检索分流
    builder.add_conditional_edges("analyze", route_after_analyze,
                                  # 两个目标: 检索 / 回答
                                  {"retrieve": "retrieve", "generate": "generate"})
    # 检索后固定进入评估
    builder.add_edge("retrieve", "grade")
    # 评估后按是否有改写查询分流
    builder.add_conditional_edges("grade", route_after_grade,
                                  # 两个目标: 再检索 / 回答
                                  {"retrieve": "retrieve", "generate": "generate"})
    # 回答后结束
    builder.add_edge("generate", END)
    # 编译并返回图
    return builder.compile()


def run_agentic_rag_stream(db: Session, question: str, kb_ids: list[int]):
    """
    智能检索主入口: 先下发知识库清单, 再驱动图执行并且翻译节点帧
    """
    # 步骤1: 读取可用的知识库, 作为首帧发送给前端
    kbs = rag_service.list_kbs(db)
    # 发送知识库清单帧
    yield {
        # 帧类型
        "type": "meta",
        # 只下发id与名称
        "kbs": [{"id": k["id"], "name": k["name"]} for k in kbs],
        # 前端没指定库时为自动选库
        "auto": not kb_ids,
    }

    # 步骤2: 现搭图并执行
    graph = _build_graph(db, kb_ids, kbs)
    # 初始状态: 与状态定义逐字段对应
    init_state = {
        # 用户原始问题
        "question": question,
        # 复制一份库列表, 避免影响调用方
        "kb_ids": list(kb_ids),
        # 轮次从0开始
        "round_no": 0,
        # 首轮查询暂空, 由分析节点填写
        "query": "",
        # 先假设不需要检索
        "need_retrieval": False,
        # 证据暂空
        "evidence": [],
        # 评估结果占位
        "sufficient": False,
        # 缺少信息占位
        "missing": "",
        # 下一轮查询占位
        "next_query": "",
        # 回答占位
        "answer": "",
    }

    # 总账单
    usage = {}
    # 回答全文
    answer = ""
    # 轨迹事件流
    events = []
    # 引用列表
    citations = []
    # 开始计时
    start = time.perf_counter()

    # 消费图的节点帧, 递归超限时兜底
    try:
        # stream_mode="custom": 只消费节点通过 get_stream_writer 发出的帧
        for chunk in graph.stream(init_state, stream_mode="custom"):
            # 分析帧
            if "analyze" in chunk:
                # 取出帧数据
                data = chunk["analyze"]
                # 记录到轨迹
                events.append({"kind": "analyze", **data})
                # 转发给上层
                yield {"type": "analyze", **data}
            # 检索帧
            elif "retrieve" in chunk:
                # 取出帧数据
                data = chunk["retrieve"]
                # 记录到轨迹
                events.append({"kind": "retrieve", **data})
                # 本轮新增的证据转成引用条目
                for item in data["items"]:
                    # 追加一条引用摘要
                    citations.append({
                        # 证据编号
                        "no": item["no"],
                        # 来源文档
                        "docName": item["docName"],
                        # 块序号
                        "chunkIndex": item["chunkIndex"],
                        # 相关度
                        "score": item["score"],
                        # 摘要
                        "preview": item["preview"],
                    })
                # 转发检索帧
                yield {"type": "retrieve", **data}
            # 评估帧
            elif "grade" in chunk:
                # 取出帧数据
                data = chunk["grade"]
                # 记录到轨迹
                events.append({"kind": "grade", **data})
                # 转发评估帧
                yield {"type": "grade", **data}
            # 改写帧
            elif "rewrite" in chunk:
                # 取出帧数据
                data = chunk["rewrite"]
                # 记录到轨迹
                events.append({"kind": "rewrite", **data})
                # 转发改写帧
                yield {"type": "rewrite", **data}
            # 回答增量帧
            elif "delta" in chunk:
                # 累加回答全文
                answer += chunk["delta"]
                # 转发增量帧
                yield {"type": "delta", "content": chunk["delta"]}
            # 账单帧
            elif "usage" in chunk:
                # 合并本轮账单
                usage = _merge_usage(usage, chunk["usage"])
    # 递归超限兜底
    except GraphRecursionError:
        # 发错误帧并结束
        yield {"type": "error", "error": "检索流程超过步数上限, 已停止"}
        # 结束引擎

        return

    # 步骤3: 结束帧带回答全文、轨迹快照与账单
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


def create_task(db: Session, user_id: int, question: str, kb_ids: list[int]):
    """
    创建任务: 先创建一条状态为执行中的记录, 保证历史里能看到这次检索
    """
    # 空列表, 表示本次由智能体自动选库
    task = AgenticRagTask(user_id=user_id, question=question, kb_ids=kb_ids or None, status="running")
    # 加入会话
    db.add(task)
    db.commit()
    # 回读数据库中自增的id
    db.refresh(task)
    # 转成前端的驼峰命名方式的参数
    return AgenticRagTaskOut.model_validate(task).model_dump(by_alias=True)


def save_result(db: Session, task_id: int, user_id: int, transcript: dict | None = None,
                answer: str | None = None, status: str = "done",
                tokens: int | None = None, elapsed_ms: int | None = None) -> None:
    """
    回填任务结果: 只更新当前用户自己的任务
    """
    # 按任务id+用户id双条件查询
    task = db.execute(
        select(AgenticRagTask).where(AgenticRagTask.id == task_id, AgenticRagTask.user_id == user_id)
    ).scalar_one_or_none()

    # 查不到就安静返回, 不影响流收尾
    if task is None:
        return

    # 覆盖检索轨迹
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
    查询用户的智能检索历史(最新的排最前), 轨迹与回答随行带出
    """
    # 按id倒序查当前用户的全部任务
    rows = db.execute(
        select(AgenticRagTask).where(AgenticRagTask.user_id == user_id).order_by(AgenticRagTask.id.desc())
    ).scalars().all()

    # 转成前端驼峰出参列表
    return [AgenticRagTaskOut.model_validate(t).model_dump(by_alias=True) for t in rows]
