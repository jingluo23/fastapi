"""
Team多智能体的数据契约
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class RunTeamBody(BaseModel):
    """
    发起团队任务的请求体
    """
    # 双口径开关
    model_config = {"populate_by_name": True}

    # 任务描述: 至少有一个字, 最多2000字
    task: str = Field(min_length=1, max_length=2000, description="要交给多智能体团队的任务描述")
    # 温度(可选): 不传的话各环节走自己的默认(规划的时候小一点, 汇总的时候多一点)
    temperature: float | None = Field(default=None, ge=0, le=2, description="采样温度(0严谨~2发散)")


class TeamTaskOut(BaseModel):
    """
    团队任务历史出参
    """
    # 允许直接从ORM对象构建
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)
    # 任务ID
    id: int
    # 任务描述
    task: str
    # 协作实录快照
    transcript: dict | None = None
    # 任务状态(running执行中/done完成/failed失败)
    status: str
    # 最终报告
    result: str | None = None
    # 全程token总账
    tokens: int | None = None
    # 全程耗时(毫秒)
    elapsed_ms: int | None = Field(default=None, alias="elapsedMs")
    # 创建时间(数据库默认当前时间)
    create_at: datetime = Field(alias="createdAt")
