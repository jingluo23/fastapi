"""
GraphRAG图谱模型
"""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class GraphNode(Base):
    """
    图谱节点表 graph_node(人物卡)
    """
    __tablename__ = "graph_node"

    # 节点ID
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="节点ID(自增主键)")
    # 所属知识库ID(图谱按库隔离: 检索时只认本库的节点, 免得A库的问题串到B库的图上)
    kb_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True, comment="所属知识库ID(图谱按库隔离)")
    # 实体名(去修饰词的干净名字, 如"免费体验课"; 检索时的实体链接就拿它与问题对暗号)
    name: Mapped[str] = mapped_column(String(128), nullable=False, comment="实体名称(去修饰词)")
    # 实体类型(产品/功能/人群/技术...; 前端拿它给节点分类着色, 一眼区分这是人还是物)
    type: Mapped[str] = mapped_column(String(32), nullable=False, server_default="", comment="实体类型(前端按它着色)")
    # 一句话介绍(抽取时LLM顺手写的; 图谱页悬浮在节点上时展示, 不参与检索)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="", comment="实体一句话介绍")
    # 创建时间(数据库默认当前时间)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )

    # 联合唯一: 同库同名只准一张人物卡
    # 设计取舍(同名即同实体): 不同文档抽出"花菜编程网"会自动合成一个节点,
    # 真正的图谱要做实体消歧(向量聚类/别名表), 教学版用唯一约束一刀切, 简单够用
    __table_args__ = (
        UniqueConstraint("kb_id", "name", name="uq_graph_node"),
    )


class GraphEdge(Base):
    """
    图谱边表 graph_edge(GraphRAG的"关系线")
    一行一条三元组: 谁(source) --怎么样(relation)--> 对谁(target)
    """
    __tablename__ = "graph_edge"

    # 边ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="边ID(自增主键)")
    # 所属知识库ID(与节点同库; 冗余存一份, 清空/统计本库图谱时免一次join)
    kb_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="所属知识库ID(与节点同库)")
    # 关系起点节点ID(逻辑外键 -> graph_node.id: 这条线从哪张人物卡牵出)
    source_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True, comment="关系起点节点ID")
    # 关系终点节点ID(逻辑外键 -> graph_node.id: 这条线牵到哪张人物卡)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True, comment="关系终点节点ID")
    # 关系名(包含/支持/分为...; 是三元组里的"谓语", 图谱可视化时标在连线中间)
    relation: Mapped[str] = mapped_column(String(64), nullable=False, comment="关系名(如: 包含/支持/分为)")
    # 证据知识块ID(这条关系是从哪个知识块抽出来的: 溯源用, 检索时回捞该块原文当"证据")
    chunk_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="证据知识块ID(溯源用)")
    # 创建时间(数据库默认当前时间)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )

    # 联合唯一(四元组去重): 同库同起点同终点同关系只存一条
    # 场景: 手册里三个地方都写"花菜编程网包含题库", 抽出来是同一条关系, 不该堆三行
    # 落库方式: 批量插入时配 ON CONFLICT DO NOTHING, 撞约束的静默跳过
    __table_args__ = (
        UniqueConstraint("kb_id", "source_id", "target_id", "relation", name="uq_graph_edge"),
    )
