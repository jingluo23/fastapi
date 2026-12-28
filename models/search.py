"""
AI搜索任务模型 search_task
作用: 保存一次AI搜索问答的问题、搜索轨迹、最终回答与费用账单
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# SQLAlchemy 字段类型与默认值函数
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
# JSONB: 存搜索轨迹快照
from sqlalchemy.dialects.postgresql import JSONB
# ORM 字段声明工具
from sqlalchemy.orm import Mapped, mapped_column

# 共享的模型基类
from models.base import Base


# AI搜索任务表模型
class SearchTask(Base):
    """
    AI搜索任务表
    """
    # 对应的数据库表名
    __tablename__ = "search_task"

    # 任务ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="任务ID")
    # 归属用户ID(逻辑外键 -> user.user_id)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 用户原始问题
    question: Mapped[str] = mapped_column(Text, nullable=False, comment="用户原始问题")
    # 任务状态: running执行中 / done完成 / failed失败
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running",
                                        comment="任务状态(running执行中/done完成/failed失败)")
    # 搜索轨迹快照: {"events": [理解/搜索/精读事件], "citations": [引用网页]}
    transcript: Mapped[dict | None] = mapped_column(JSONB, nullable=True,
                                                    comment="搜索轨迹快照(事件流+引用网页列表)")
    # 最终回答(带引用编号的完整正文)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True, comment="最终回答(带引用编号)")
    # 全程token总账(理解+回答多轮累加)
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程token总账(理解+回答)")
    # 全程耗时(毫秒)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程耗时(毫秒)")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
