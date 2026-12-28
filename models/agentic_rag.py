"""
AgenticRAG 任务模型 agentic_rag_task
作用: 保存一次智能检索的输入、检索轨迹、最终回答与费用账单
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# SQLAlchemy 字段类型与默认值函数
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
# JSONB: 存知识库ID列表与检索轨迹
from sqlalchemy.dialects.postgresql import JSONB
# ORM 字段声明工具
from sqlalchemy.orm import Mapped, mapped_column

# 共享的模型基类
from models.base import Base


# AgenticRAG 任务表模型
class AgenticRagTask(Base):
    """
    AgenticRAG 任务表
    """
    # 对应的数据库表名
    __tablename__ = "agentic_rag_task"

    # 任务ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="任务ID")
    # 归属用户ID(逻辑外键 -> user.user_id)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 用户原始问题
    question: Mapped[str] = mapped_column(Text, nullable=False, comment="用户原始问题")
    # 参与检索的知识库ID列表: 为空表示由分析节点自动选库
    kb_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True,
                                                comment="参与检索的知识库ID列表(空表示自动选库)")
    # 任务状态: running执行中 / done完成 / failed失败
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running",
                                        comment="任务状态(running执行中/done完成/failed失败)")
    # 检索轨迹快照: {"events": [分析/检索/评估/改写事件], "citations": [引用]}
    transcript: Mapped[dict | None] = mapped_column(JSONB, nullable=True,
                                                    comment="检索轨迹快照(事件流+引用列表)")
    # 最终回答(带引用编号的完整正文)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True, comment="最终回答(带引用编号)")
    # 全程token总账(分析+评估+回答多轮累加)
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程token总账")
    # 全程耗时(毫秒)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程耗时(毫秒)")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
