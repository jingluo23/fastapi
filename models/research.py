"""
DeepResearch 报告模型 research_report
作用: 保存一次研究的主题、大纲、轨迹、最终报告与费用账单
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# SQLAlchemy 字段类型与默认值函数
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
# JSONB: 存研究大纲与轨迹快照
from sqlalchemy.dialects.postgresql import JSONB
# ORM 字段声明工具
from sqlalchemy.orm import Mapped, mapped_column

# 共享的模型基类
from models.base import Base


# DeepResearch 报告表模型
class ResearchReport(Base):
    """
    DeepResearch 报告表
    """
    # 对应的数据库表名
    __tablename__ = "research_report"

    # 报告ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="报告ID")
    # 归属用户ID(逻辑外键 -> user.user_id)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 研究主题
    topic: Mapped[str] = mapped_column(Text, nullable=False, comment="研究主题")
    # 任务状态: planning规划中 / collecting采集中 / writing写作中 / done完成 / failed失败
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="planning",
                                        comment="任务状态(planning规划中/collecting采集中/writing写作中/done完成/failed失败)")
    # 研究大纲: {"title": 报告标题, "sections": [{"no": 1, "title": 章标题, "points": [], "queries": []}]}
    plan: Mapped[dict | None] = mapped_column(JSONB, nullable=True,
                                              comment="研究大纲(标题+章节列表: 标题/要点/检索词)")
    # 研究轨迹快照: {"plan": 大纲, "events": [规划/采集/反思/写作事件], "citations": [材料库]}
    transcript: Mapped[dict | None] = mapped_column(JSONB, nullable=True,
                                                    comment="研究轨迹快照(事件流+材料库+引用列表)")
    # 最终研究报告(Markdown全文)
    report: Mapped[str | None] = mapped_column(Text, nullable=True, comment="最终研究报告(Markdown全文)")
    # 全程token总账(规划+反思+写作+摘要多轮累加)
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程token总账")
    # 全程耗时(毫秒)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程耗时(毫秒)")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
