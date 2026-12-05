"""
team任务模型 team_task
作用: 一次交给多智能体团队的一张委托单
"""
from datetime import datetime

# SmallInteger: PG里的smallint, 2字节足够装状态码
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from models import Base


class TeamTask(Base):
    """
    团队任务表 team_task
    """
    __tablename__ = "team_task"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="任务ID")

    # 归属用户ID
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")

    # 任务描述
    task: Mapped[str] = mapped_column(Text, nullable=False, comment="任务描述")

    # 协作实录快照: {"workers": [成员名单], "rounds": [每轮派单指令与工人产出]}
    transcript: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="协作实录快照")

    # 任务状态(running执行中/done完成/failed失败)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running",
                                        comment="任务状态(running执行中/done完成/failed失败)")

    # 最终报告(撰写员智能体的完整输出)
    result: Mapped[str | None] = mapped_column(Text, nullable=True, comment="最终报告")

    # 全程token总账
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程token总账")

    # 全程耗时(毫秒)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程耗时(毫秒)")

    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
