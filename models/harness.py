"""
harness任务模型 harness_task
作用: 一次交给"带存档槽的智能体"的委托单
与agent_task/team_task的关键区别: 多了thread_id(检查点存档卡号, 断点续跑全靠它)
"""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class HarnessTask(Base):
    """
    任务表 harness_task
    """
    __tablename__ = "harness_task"

    # 任务ID
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="任务ID")

    # 归属用户ID
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")

    # 任务描述
    task: Mapped[str] = mapped_column(Text, nullable=False, comment="任务描述")

    # 检查点线程号: LangGraph存档柜里的"存档卡号", 审批续跑/断点恢复都凭它找回进度
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="检查点线程号(存档卡号)")

    # 任务状态(running执行中/waiting_approval等待人工审批/done完成/failed失败)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running",
                                        comment="任务状态(running执行中/waiting_approval等待人工审批/done完成/failed失败)")

    # 执行实录快照: {"tools": [工具清单], "events": [轮次/工具/审批事件]}
    transcript: Mapped[dict | None] = mapped_column(JSONB, nullable=True,
                                                    comment="执行实录快照(工具清单+事件流, 历史回看重画时间线)")

    # 最终回答
    result: Mapped[str | None] = mapped_column(Text, nullable=True, comment="最终回答")

    # 全程token总账
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程token总账")

    # 全程耗时(毫秒)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程耗时(毫秒)")

    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
