"""
Agent的数据契约
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AgentStep(BaseModel):
    """
    计划单的一步
    两个身份: 既是规划器输出json里的一条步骤, 也是执行器手里的一个工单
    """
    # 步骤编号: 从1开始
    step_no: int = Field(description="步骤序号, 从1开始连续编号")
    # 这一步要干什么: 一句话说明(前端时间线上直接亮给用户看)
    description: str = Field(description="这一步要干什么, 一句话说清楚")
    # 要用的工具名
    tool_name: str | None = Field(default=None, description="要用的工具名, 纯思考步骤默认为None")
    # 工具参数: 与工具说明书一一对应, 比如{\"city\":\"成都\"}, 纯思考模式给空对象
    tool_args: dict = Field(default_factory=dict, description="工具参数字典, 纯思考步骤默认为空对象{}")
    # 选这条路的理由: 给用户看的解释, 为什么任务需要这一步
    reason: str = Field(default="", description="为什么任务需要这一步(一句话理由)")


class AgentPlan(BaseModel):
    """
    规划器产出的完整计划单
    """
    # 任务目标: 规划器对任务的一句话复述(确认它读懂了任务)
    goal: str = Field(description="任务目标, 一句话复述")
    # 步骤清单: 按照执行顺序排列, 每个步骤要么调用工具要么纯思考
    steps: list[AgentStep] = Field(description="步骤清单, 按照执行顺序排列")


class RunAgentBody(BaseModel):
    """
    发起Agent任务的请求体
    """
    # 双口径开关
    model_config = {"populate_by_name": True}

    # 任务描述: 至少有一个字, 最多2000字
    task: str = Field(min_length=1, max_length=2000, description="要交给Agent的任务描述")
    # 温度(可选): 不传的话各环节走自己的默认(规划的时候小一点, 汇总的时候多一点)
    temperature: float | None = Field(default=None, ge=0, le=2, description="采样温度(0严谨~2发散)")


class AgentTaskOut(BaseModel):
    """
    任务历史出参
    """
    # 允许直接从ORM对象构建
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)
    # 任务ID
    id: int
    # 任务描述
    task: str
    # 计划单快照
    plan: dict | None = None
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
