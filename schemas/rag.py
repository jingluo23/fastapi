"""
RAG知识库请求响应模型
作用: rag模块对前端的数据契约——知识库/文档/检索/问答的出入参定义
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_serializer


class KBCreate(BaseModel):
    """
    新建知识库请求体(驼峰入参, 双口径都收)
    """
    # 双口径开关: 前端传驼峰chunkSize, 后端代码里用蛇形chunk_size
    model_config = {"populate_by_name": True}

    # 知识库名称: 1~64字, 全库唯一(唯一约束兜底)
    name: str = Field(min_length=1, max_length=64, description="知识库名称")
    # 知识库描述: 可不填, 默认空串
    description: str = Field(default="", max_length=500, description="知识库描述")
    # 切块长度: 100~2000字符(太碎检索碎、太大语义糊, 给个合理活动范围)
    chunk_size: int = Field(alias="chunkSize", default=500, ge=100, le=2000, description="切块长度(字符)")
    # 相邻块重叠: 0~500字符(必须小于切块长度, 服务层还会再校验一次)
    chunk_overlap: int = Field(alias="chunkOverlap", default=50, ge=0, le=500, description="相邻块重叠(字符)")


class KBUpdate(BaseModel):
    """
    编辑知识库请求体(全字段可选, 传了才改)
    """
    model_config = {"populate_by_name": True}

    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    chunk_size: int | None = Field(default=None, alias="chunkSize", ge=100, le=2000)
    chunk_overlap: int | None = Field(default=None, alias="chunkOverlap", ge=0, le=500)


class KBOut(BaseModel):
    """
    知识库出参(驼峰; 附带文档数/块数统计, 列表页一眼看清家底)
    """
    # from_attributes=True: 允许直接从ORM对象构建; populate_by_name: 别名双口径
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int  # 知识库ID
    name: str  # 知识库名称
    description: str  # 描述
    chunk_size: int = Field(alias="chunkSize")  # 切块长度
    chunk_overlap: int = Field(alias="chunkOverlap")  # 相邻块重叠
    doc_count: int = Field(default=0, alias="docCount")  # 文档数(服务层聚合填充)
    chunk_count: int = Field(default=0, alias="chunkCount")  # 知识块数(服务层聚合填充)
    created_at: datetime = Field(alias="createdAt")  # 创建时间
    updated_at: datetime = Field(alias="updatedAt")  # 更新时间

    # 时间格式化: 返回给前端时统一显示为 xxxx-xx-xx xx:xx:xx
    @field_serializer("created_at", "updated_at")
    def serialize_time(self, value: datetime | None):
        if value is None:
            return None
        return value.strftime("%Y-%m-%d %H:%M:%S")


class DocOut(BaseModel):
    """
    文档出参(驼峰; 状态用数字, 前端按状态码亮标签)
    """
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int  # 文档ID
    file_name: str = Field(alias="fileName")  # 原始文件名
    file_type: str = Field(alias="fileType")  # 文件类型(txt/md/pdf)
    status: int  # 状态(0解析中 1向量化中 2就绪 3失败)
    chunk_count: int = Field(alias="chunkCount")  # 切分块数
    error_msg: str | None = Field(default=None, alias="errorMsg")  # 失败原因
    created_at: datetime = Field(alias="createdAt")  # 创建时间

    @field_serializer("created_at")
    def serialize_time(self, value: datetime | None):
        """时间格式化: 与KBOut同款"""
        if value is None:
            return None
        return value.strftime("%Y-%m-%d %H:%M:%S")


class RetrieveBody(BaseModel):
    """
    检索测试请求体
    """
    model_config = {"populate_by_name": True}

    query: str = Field(min_length=1, max_length=500, description="检索问题")
    top_k: int = Field(default=4, alias="topK", ge=1, le=10, description="检索条数")
    # 检索策略: 默认vector保持基础篇兼容; 检索抽屉切换策略时会显式带上
    strategy: str = Field(default="vector", pattern="^(vector|hybrid|hybrid_rerank|graph)$", description="检索策略")
    # HyDE开关: 开了以后先让LLM按问题编一段"假设答案", 用假设答案的向量去检索
    # 直观理解: 拿着"想象中的答案"去找"长得像答案的原文", 比拿问题找答案更合拍
    hyde: bool = Field(default=False, description="是否启用HyDE假设文档检索")
