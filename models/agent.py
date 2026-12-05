"""
agent任务模型 agent_task
作用: 一次"交给agent委托的一张单子"
与之前写的AI聊天的区别: 聊天存"一问一答". Agent存的是"一张委托单"(计划+执行+汇报的全过程快照)
"""

from datetime import datetime

# SmallInteger: PG里的smallint, 2字节足够装状态码
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from models import Base


class AgentTask(Base):
    """
    任务表 agent_task
    """
    __tablename__ = "agent_task"

    # 任务ID
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="任务ID")

    # 归属用户ID
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")

    # 任务描述
    task: Mapped[str] = mapped_column(Text, nullable=False, comment="任务描述")

    # 计划单快照
    plan: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="计划单快照")

    # 任务状态(running执行中/done完成/failed失败)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running",
                                        comment="任务状态(running执行中/done完成/failed失败)")

    # 最终报告
    result: Mapped[str | None] = mapped_column(Text, nullable=True, comment="最终报告")

    # 全程token总账
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程token总账")

    # 全程耗时(毫秒)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程耗时(毫秒)")

    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
