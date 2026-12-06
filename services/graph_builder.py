"""
图谱构建服务
作用: 让大模型把知识块里的实体和关系抽出来, 存进node和edge表中
流程: 逐块抽取 -> 汇总去重 -> 节点 -> 边
"""
from pydantic import BaseModel, Field
from sqlalchemy import select, func, delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from core import logger
from core.exception_handler import ServiceError
from models import GraphNode, GraphEdge, KnowledgeBase, KnowledgeChunk, KnowledgeDoc
from services import llm_client


class GraphEntity(BaseModel):
    """
    图谱节点: 一个实体(一张人物卡)
    """
    # 实体名: 检索时的实体链接就拿它与问题对暗号, 必须去掉修饰词保持干净
    name: str = Field(description="实体名称, 去掉修饰词")
    # 实体类型: 前端按照它给节点分色, 让大模型自己归类
    type: str = Field(default="概念", description="实体类型, 如: 产品/功能/人群/技术/概念")
    # 一句话介绍: 抽取时顺手待出, 图谱也悬浮提示用
    description: str = Field(default="", description="实体一句话介绍")


class GraphRelation(BaseModel):
    """图谱边: 一条关系三元组(一条关系线)"""
    source: str = Field(description="起点实体名")
    relation: str = Field(description="关系名, 如: 包含/支持/分为")
    target: str = Field(description="终点实体名")


class ExtractedGraph(BaseModel):
    """一次抽取的完整产物: 人物卡清单 + 关系线清单"""
    entities: list[GraphEntity] = Field(default_factory=list, description="实体清单")
    relations: list[GraphRelation] = Field(default_factory=list, description="关系清单")


# 抽取提示词: 每条规则都在防一种具体的翻车
# 规则1防幻觉(图谱错了会一路带偏回答, 这是最要命的)
# 规则2防脏名字("我们的题库系统"这种名字进库, 实体链接永远对不上暗号)
# 规则4防悬空边(边指向没抽出来的实体, 画图时线牵到空气上)
# 规则5宁缺毋滥: 少几条关系只是图瘦, 错一条关系是投毒
# 注意: 末尾必须出现"json"字样——DeepSeek的json_mode硬性要求(阶段04踩过的坑)
EXTRACT_SYSTEM_PROMPT = (
    "你是知识图谱抽取器, 负责从文档片段中抽取实体和关系, 以json格式输出"
    "抽取规则:"
    "1.只抽原文明确写出的实体和关系, 严禁凭常识脑补原文没有的内容"
    "2.实体名要干净: 去掉'我们的/该/这个'等修饰词, 只留名词本体"
    "3.实体type从这些里选: 产品/功能/人群/技术/概念"
    "4.relation的source和target必须都是你抽出来的实体名"
    "5.拿不准的关系宁可不抽"
    "输出json格式: "
    '{"entities": [{"name": "实体名", "type": "类型", "description": "一句话介绍"}],'
    ' "relations": [{"source": "起点实体名", "relation": "关系名", "target": "终点实体名"}]}'
)

# 单块实体数上限: 防LLM一时兴起抽出几十个"实体"把图撑爆(产品手册一块正文撑死十几个)
MAX_ENTITIES_PER_CHUNK = 15


def extract_graph(chunk_text: str) -> ExtractedGraph:
    """
    单块抽取: 拿一块知识块的原文, 让大模型交回实体清单+关系清单
    """
    messages = [
        {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
        {"role": "user", "content": chunk_text[:2000]},
    ]

    r = llm_client.structured_chat(messages, ExtractedGraph, temperature=0.1, max_tokens=8000)

    # 如果解析失败, 直接返回空图(空图 = 这一块没有贡献, 调用方就按照跳过处理)
    if r["parsed"] is None:
        logger.warning(f"图谱抽取解析失败, 该块跳过: {str(r['parsing_error'])[:80]}")

        return ExtractedGraph()

    graph = r["parsed"]

    # 如果超出了显示, 只保留前MAX_ENTITIES_PER_CHUNK个
    if len(graph.entities) > MAX_ENTITIES_PER_CHUNK:
        graph.entities = graph.entities[:MAX_ENTITIES_PER_CHUNK]

    return graph


def build_graph(db: Session, kb_id: int) -> dict:
    """
    图谱构建流水线: 捞就绪的知识块 -> 逐块抽取 -> 汇总去重 -> 节点落库 -> 边落库
    """
    # 判断知识库是否存在
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise ServiceError("知识库不存在")

    # 步骤1: 拿到该知识库全部的就绪的知识块
    rows = db.execute(
        select(KnowledgeChunk.id, KnowledgeChunk.content)
        .join(KnowledgeDoc, KnowledgeDoc.id == KnowledgeChunk.doc_id)
        .where(KnowledgeChunk.kb_id == kb_id, KnowledgeDoc.status == 2)
        .order_by(KnowledgeChunk.id)
    ).all()

    # 如果查询出来是空的, 说明一块都没有
    if not rows:
        raise ServiceError("该知识库没有就绪的知识块, 请先上传文档")

    # 步骤2: 逐块抽取, 全库汇总进两种内存表
    node_map: dict[str, GraphEntity] = {}
    edge_map: dict[tuple, int] = {}
    skipped = 0  # 抽取失败被跳过的块数

    for chunk_id, content in rows:
        graph = extract_graph(content)

        # 如果解析失败或者没有抽出东西来, 直接跳过, 进行下一块抽取
        if not graph.entities:
            skipped += 1
            continue

        # 给同名的实体进行合体
        for ent in graph.entities:
            node_map.setdefault(ent.name.strip(), ent)

        # 起点终点必须在node_map里面
        for rel in graph.relations:
            s, t = rel.source.strip(), rel.target.strip()
            if s in node_map and t in node_map:
                edge_map.setdefault((s, rel.relation.strip(), t), chunk_id)

    # 步骤3: 拿到库里已经有的节点做name到id的映射
    existing = db.execute(
        select(GraphNode.id, GraphNode.name).where(GraphNode.kb_id == kb_id)
    ).all()
    name_to_id = {name: nid for nid, name in existing}

    # 新实体逐个插入: flush立刻拿到自增id(边等着引用它, 不能等commit)
    for name, ent in node_map.items():
        if name in name_to_id:
            continue  # 库里已有的人物卡: 直接复用id
        node = GraphNode(kb_id=kb_id, name=name, type=ent.type or "概念",
                         description=ent.description or "")
        db.add(node)
        db.flush()  # flush≠commit: 先领id不落盘, 全部成功后随事务一起提交
        name_to_id[name] = node.id

    # 步骤4: 边落库——PG方言批量插入 + ON CONFLICT DO NOTHING
    # 撞四元组唯一约束的静默跳过: 重复构建/多块同关系都不堆行(幂等的最后一道保险)
    if edge_map:
        # 注意: 批量values要塞进语句里再链on_conflict(execute的executemany写法链不了)
        db.execute(
            pg_insert(GraphEdge).values([
                {"kb_id": kb_id,
                 "source_id": name_to_id[s], "target_id": name_to_id[t],
                 "relation": rel, "chunk_id": chunk_id}
                for (s, rel, t), chunk_id in edge_map.items()
            ])
            # 指定撞哪个唯一约束: 与建表脚本的uq_graph_edge四元组对齐
            .on_conflict_do_nothing(index_elements=["kb_id", "source_id", "target_id", "relation"])
        )

    db.commit()  # 一个事务收尾: 节点和边要么一起落库, 要么一起回滚(图不残缺)

    # 步骤5: 统计落库后的真实总规模(查库而不是数内存: 增量构建时数字才真实)
    node_count = db.execute(
        select(func.count()).select_from(GraphNode).where(GraphNode.kb_id == kb_id)).scalar_one()
    edge_count = db.execute(
        select(func.count()).select_from(GraphEdge).where(GraphEdge.kb_id == kb_id)).scalar_one()
    logger.info(f"图谱构建完成: kb={kb_id} 节点{node_count} 边{edge_count} 跳过{skipped}块")

    return {
        "nodeCount": node_count,  # 节点总数(驼峰给前端)
        "edgeCount": edge_count,  # 边总数
        "chunkCount": len(rows),  # 参与构建的块数
        "skippedChunks": skipped,  # 被跳过的块数(抽取失败/空结果)
    }


def get_graph(db: Session, kb_id: int) -> dict:
    """
    图谱识图: 把节点和边整理成前端图标组件需要的结构
    """
    # 步骤1: 拿到该知识库的全部节点
    nodes = db.execute(select(GraphNode.id, GraphNode.name, GraphNode.type, GraphNode.description).where(
        GraphNode.kb_id == kb_id).order_by(GraphNode.id)).all()

    # 步骤2: 拿到该知识库的全部边
    edges = db.execute(
        select(GraphEdge.relation, GraphEdge.source_id, GraphEdge.target_id).where(GraphEdge.kb_id == kb_id)).all()

    id_to_name = {n.id: n.name for n in nodes}

    return {
        # 节点: category=实体type, ECharts按category自动分组着色+图例筛选
        "nodes": [
            {"id": n.id, "name": n.name, "category": n.type or "概念", "description": n.description or ""}
            for n in nodes
        ],
        # 边: 一行一条"谁-怎么样-对谁", ECharts吃source/target/relation仨字段
        "edges": [
            {"source": id_to_name.get(e.source_id, ""), "target": id_to_name.get(e.target_id, ""),
             "relation": e.relation}
            for e in edges if e.source_id in id_to_name and e.target_id in id_to_name
        ],
        # 统计: 抽屉顶部的家底条
        "stats": {"nodeCount": len(nodes), "edgeCount": len(edges)},
    }


def clear_graph(db: Session, kb_id: int) -> int:
    """
    清空图谱: 该知识库的节点和边都要全部删除
    """
    edge_count = db.execute(select(func.count()).select_from(GraphEdge).where(GraphEdge.kb_id == kb_id)).scalar_one()
    db.execute(delete(GraphEdge).where(GraphEdge.kb_id == kb_id))
    db.execute(delete(GraphNode).where(GraphNode.kb_id == kb_id))
    db.commit()
    logger.info(f"图谱已经清空: kb={kb_id} 删除{edge_count}条边")

    return edge_count
