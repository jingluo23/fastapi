"""
AI对话请求响应模型
作用: chat模块对前端的数据契约(会话/消息的出参定义)
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChatSessionOut(BaseModel):
    """
    会话响应模型(出参使用驼峰命名)
    """
    # from_attributes=True: 允许直接从ORM对象构建
    # populate_by_name=True: 既认别名userID, 也认本名user_id
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int  # 会话ID
    title: str  # 会话标题
    user_id: int = Field(alias="userId")  # 归属用户(出参显示驼峰命名userID)
    create_at: datetime  # 创建时间
    update_at: datetime  # 最后活跃时间


class ChatMessageOut(BaseModel):
    """
    消息响应模型
    """
    model_config = ConfigDict(from_attributes=True)

    id: int  # 消息ID
    role: str  # 谁说的(角色)
    content: str  # 说了什么
    tokens: int | None  # 这条消息烧了多少token(用户消息为None)


class AskBody(BaseModel):
    """
    提问请求体
    """
    # 双口径开关
    model_config = {"populate_by_name": True}

    # min_length/max_length: 必须至少要有一个字, 并且不得超过8000个
    content: str = Field(min_length=1, max_length=8000, description="用户的问题")
    # 温度(可选): 不传走服务层默认属性
    temperature: float | None = Field(default=None, ge=0, le=2, description="采样温度(0严谨~2发散)")
    # 工具模式开关, 如果设置为True = 可以使用工具查真实数据(时间/算数/天气....); 不传默认为纯对话
    use_tools: bool = Field(default=False, alias="useTools", description="是否开启工具模式")
    # 工具菜单来源三态: node=纯对话 / local=本地工具 / mcp=MCP工具服务器
    tool_mode: str | None = Field(default=None, pattern="^(none|local|mcp)$", alias="toolMode",
                                  description="工具菜单来源(none/local/mcp)")
    # 知识库ID: 传了就走RAG增强检索, 不传/null走原来的路
    kb_id: int | None = Field(default=None, alias="kbId", ge=0, description="知识库ID(传了走RAG增强)")
    # 图谱增强开关
    use_graph: bool = Field(default=False, alias="useGraph", description="是否启动图谱增强")

    @model_validator(mode="after")
    def _resolve_tool_mode(self):
        """
        新旧字段合流
        规则: 谁后到谁说了不算--toolMode显式传了就以它为准; 没传的话才看老的useTools推算
        这样的话老的前端/脚本只传useTools也照样工作
        """
        if self.tool_mode is None:
            # 说明前端没有传tool_mode参数, 按照工具模式开关推算
            self.tool_mode = "local" if self.use_tools else "none"
        return self
