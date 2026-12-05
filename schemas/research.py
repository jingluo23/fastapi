"""
DeepResearch 的数据契约
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# Pydantic: 请求体/出参模型与字段声明
from pydantic import BaseModel, ConfigDict, Field


# 发起研究的请求体模型
class RunResearchBody(BaseModel):
    """
    发起 DeepResearch 的请求体
    """
    # 同时接受 snake_case 与前端驼峰两种入参
    model_config = {"populate_by_name": True}

    # 研究主题: 至少两个字, 最长500字
    topic: str = Field(min_length=2, max_length=500, description="研究主题")


# 研究报告历史出参模型
class ResearchReportOut(BaseModel):
    """
    研究报告历史出参
    """
    # 允许直接从ORM对象构建, 并按别名导出前端驼峰字段
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    # 报告ID
    id: int
    # 研究主题
    topic: str
    # 任务状态(planning/collecting/writing/done/failed)
    status: str
    # 研究大纲
    plan: dict | None = None
    # 研究轨迹快照
    transcript: dict | None = None
    # 最终研究报告
    report: str | None = None
    # 全程token总账
    tokens: int | None = None
    # 全程耗时(毫秒)
    elapsed_ms: int | None = Field(default=None, alias="elapsedMs")
    # 创建时间
    create_at: datetime = Field(alias="createdAt")
