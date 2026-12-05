"""
Harness智能体运行时的数据契约
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class RunHarnessBody(BaseModel):
    """
    发起harness任务的请求体
    """
    # 双口径开关
    model_config = {"populate_by_name": True}

    # 任务描述: 至少一个字, 最多2000字
    task: str = Field(min_length=1, max_length=2000, description="要交给智能体运行时的任务描述")


class ApproveBody(BaseModel):
    """
    审批请求体: 对卡在审批闸门的工具调用给出人工决定
    """
    model_config = {"populate_by_name": True}

    # 审批哪张单(前端传驼峰taskId)
    task_id: int = Field(alias="taskId", description="待审批的任务ID")
    # 审批结论: True放行执行 / False拒绝(模型会收到拒绝原因, 自己换路)
    approved: bool = Field(description="审批结论: true放行 / false拒绝")
    # 拒绝理由(拒绝时建议填写, 会原话转告模型)
    reason: str = Field(default="", max_length=500, description="拒绝理由(拒绝时转告模型)")


class ResumeBody(BaseModel):
    """
    断点续跑请求体
    """
    model_config = {"populate_by_name": True}

    # 续跑哪张单(前端传驼峰taskId)
    task_id: int = Field(alias="taskId", description="要续跑的任务ID")


class HarnessTaskOut(BaseModel):
    """
    harness任务历史出参
    """
    # 允许直接从ORM对象构建
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)
    # 任务ID
    id: int
    # 任务描述
    task: str
    # 检查点线程号(存档卡号): 断点续跑/审批复活全凭它
    thread_id: str = Field(alias="threadId")
    # 任务状态(running执行中/waiting_approval等待人工审批/done完成/failed失败)
    status: str
    # 执行实录快照
    transcript: dict | None = None
    # 最终回答
    result: str | None = None
    # 全程token总账
    tokens: int | None = None
    # 全程耗时(毫秒)
    elapsed_ms: int | None = Field(default=None, alias="elapsedMs")
    # 创建时间(数据库默认当前时间)
    create_at: datetime = Field(alias="createdAt")
