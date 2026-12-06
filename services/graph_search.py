"""
图检索服务
作用: 拿着问题在图谱上"顺藤摸瓜"--认出问题里的实体 -> 拼成三元组线索
"""
from sqlalchemy import text
from sqlalchemy.orm import Session

from services import hybrid_search

# 三元组截断上限: 图谱线索最终要拼进提示词, 条数失控会吃光token预算
MAX_GRAPH_TRIPLES = 30

# 兜底路只用关键词榜前几块认实体: 全部候选块都算的话, 小库会把图上实体一网打尽(等于整图返回)
KEYWORD_SEED_BLOCKS = 3

# 种子数上限: 问题含糊时兜底路可能认出一堆实体, 超过上限只留前几个(多了, 图必然爆炸)
MAX_SEEDS = 6

# 证据块预览长度: 三元组卡片只露一眼原文, 全文太长页面装不下(与RAG引用预览同口径)
EVIDENCE_CHARS = 120


def graph_retrieve(db: Session, kb_id: int, query: str, top_k: int = 4) -> dict:
    """
    图检索三步曲: 实体链接 -> 跳拓展 -> 三元组文本化
    """
    # 找到该知识库中的全部节点
    nodes = db.execute(text("select id, name from graph_node where kb_id = :kb_id"),
                       {"kb_id": kb_id}).mappings().all()

    # 问题文本里出现了节点名 = 命中种子(如问"会员有几档", 实体"会员"就被点名)
    seeds = [n for n in nodes if n["name"] in query]

    # 步骤2: 实体链接第二路(兜底)——问题问得含糊没点名, 先让关键词路捞相关块, 再从块里认人
    # 场景: 用户问"怎么收费"没提任何实体, 但关键词捞回的块里写着"会员/定价", 实体就有了
    # 为什么用关键词路不用向量路: hybrid_search不依赖rag_service, 不会循环导入
    if not seeds:
        # 只看关键词榜前几块: 块的排名=实体的优先级(第1名块里的实体优先当种子)
        keyword_rows = hybrid_search.keyword_search(db, kb_id, query)[:KEYWORD_SEED_BLOCKS]
        seen: set[int] = set()  # 已入选的节点id(同一实体多块出现只当一次种子)
        for row in keyword_rows:  # 从排名最高的块开始逐块认人
            for n in nodes:
                if n["id"] not in seen and n["name"] in row["content"]:
                    seen.add(n["id"])
                    seeds.append(n)
            if len(seeds) >= MAX_SEEDS:  # 凑够就收手, 别让后面的低排名块再塞人
                break

    # 两路都颗粒无收: 空结果返回(调用方决定怎么兜底, 图谱路没有产出不是事故)
    if not seeds:
        return {"triples": [], "seedNames": []}

    # 种子超额: 只留前MAX_SEEDS个(种子越多子图越大, 一跳扩展后边数失控)
    if len(seeds) > MAX_SEEDS:
        seeds = seeds[:MAX_SEEDS]

    # 步骤3: 一跳扩展——从种子出发, 沿边把邻居牵出来
    # 设计取舍(只走一跳不递归): 一跳已覆盖"实体+直接关系"的主干; 多跳子图爆炸且噪音大, 留作展望
    # = any(:ids): PG的数组等值匹配(等价于in, 但参数直接传Python列表更顺手)
    limit = min(top_k * 3, MAX_GRAPH_TRIPLES)  # 一条三元组比一块短得多, 条数给到块数的3倍
    edges = db.execute(
        text("""
             select e.relation,
                    e.chunk_id,
                    sn.name as source_name,
                    tn.name as target_name
             from graph_edge e
                      join graph_node sn on sn.id = e.source_id
                      join graph_node tn on tn.id = e.target_id
             where e.kb_id = :kb_id
               and (e.source_id = any (:ids) or e.target_id = any (:ids)) limit :limit
             """),
        {"kb_id": kb_id, "ids": [s["id"] for s in seeds], "limit": limit},
    ).mappings().all()

    # 步骤4: 回捞证据块原文——图给"关系骨架", 块给"血肉原文"(边上的chunk_id就是溯源线索)
    chunk_ids = list({e["chunk_id"] for e in edges})  # set去重: 多条边可能出自同一块
    chunks = db.execute(
        text("select id, content from knowledge_chunk where id = any(:ids)"),
        {"ids": chunk_ids},
    ).mappings().all()
    chunk_map = {c["id"]: c["content"] for c in chunks}  # 块id -> 原文, 组装时查表

    # 步骤5: 三元组组装(证据预览截断, 与RAG引用卡片同口径)
    triples = [
        {
            "source": e["source_name"],  # 谁
            "relation": e["relation"],  # 怎么样
            "target": e["target_name"],  # 对谁
            "evidence": chunk_map.get(e["chunk_id"], "")[:EVIDENCE_CHARS],  # 溯源原文
        }
        for e in edges
    ]

    return {"triples": triples, "seedNames": [s["name"] for s in seeds]}


def build_graph_context(graph: dict) -> str:
    """
    增强: 把图检索结果拼成给模型看的"知识图谱线索"文本
        花菜编程网 --包含--> 题库
        会员 --分为--> 免费会员
        一行一条三元组, 模型一眼看清"谁和谁有什么关系"
    """
    lines = [f"{t['source']} --{t['relation']}--> {t['target']}" for t in graph["triples"]]

    return "\n".join(lines)
