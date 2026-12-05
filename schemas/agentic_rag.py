"""
AgenticRAG 智能检索的数据契约
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# Pydantic: 请求体/出参模型与字段声明
from pydantic import BaseModel, ConfigDict, Field


# 发起智能检索的请求体模型
class RunAgenticRagBody(BaseModel):
    """
    发起智能检索的请求体
    """
    # 同时接受 snake_case 与前端驼峰两种入参
    model_config = {"populate_by_name": True}

    # 用户问题: 至少一个字, 最长2000字
    question: str = Field(min_length=1, max_length=2000, description="用户问题")
    # 参与检索的知识库ID列表: 不传或空列表表示由智能体自动选库
    kb_ids: list[int] = Field(default_factory=list, alias="kbIds",
                              description="知识库ID列表(空表示自动选库)")


# 智能检索任务历史出参模型
class AgenticRagTaskOut(BaseModel):
    """
    智能检索任务历史出参
    """
    # 允许直接从ORM对象构建, 并按别名导出前端驼峰字段
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    # 任务ID
    id: int
    # 用户问题
    question: str
    # 参与检索的知识库ID列表
    kb_ids: list[int] | None = Field(default=None, alias="kbIds")
    # 任务状态(running/done/failed)
    status: str
    # 检索轨迹快照
    transcript: dict | None = None
    # 最终回答
    answer: str | None = None
    # 全程token总账
    tokens: int | None = None
    # 全程耗时(毫秒)
    elapsed_ms: int | None = Field(default=None, alias="elapsedMs")
    # 创建时间
    create_at: datetime = Field(alias="createdAt")
