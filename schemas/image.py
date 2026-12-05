"""
图像工坊的数据契约
作用: 定义文生图请求体与图片资产/任务的出参模型
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# Pydantic: 请求体/出参模型与字段声明
from pydantic import BaseModel, ConfigDict, Field


# 发起文生图的请求体模型
class GenerateImageBody(BaseModel):
    """
    发起文生图的请求体
    """
    # 同时接受 snake_case 与前端驼峰两种入参
    model_config = {"populate_by_name": True}

    # 正向提示词: 至少一个字, 最长2000字
    prompt: str = Field(min_length=1, max_length=2000, description="正向提示词")
    # 输出尺寸: 用wan2.6-t2i的预设字符串
    size: str = Field(default="1280*1280", max_length=20, description="输出尺寸(宽*高)")
    # 反向提示词: 不希望在画面中出现的内容
    negative_prompt: str = Field(default="", max_length=500, alias="negativePrompt",
                                 description="反向提示词")
    # 随机种子: 相同种子结果相对稳定, 但不保证完全一致
    seed: int | None = Field(default=None, ge=0, le=2147483647, description="随机种子")
    # 是否加AI生成水印: 课程固定不加
    watermark: bool = Field(default=False, description="是否添加水印")
    # 是否开启提示词智能改写: 课程固定关闭, 突出提示词工程
    prompt_extend: bool = Field(default=False, alias="promptExtend", description="是否开启提示词改写")


# 图片资产出参模型
class ImageAssetOut(BaseModel):
    """
    图片资产出参
    """
    # 允许直接从ORM对象构建, 并按别名导出前端驼峰字段
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    # 资产ID
    id: int
    # 资产类型(upload/generated)
    asset_type: str = Field(alias="assetType")
    # 文件相对路径
    file_path: str = Field(alias="filePath")
    # 缩略图相对路径
    thumb_path: str | None = Field(default=None, alias="thumbPath")
    # 图片格式
    format: str
    # 宽度
    width: int | None = None
    # 高度
    height: int | None = None
    # 文件大小(字节)
    file_size: int = Field(alias="fileSize")
    # 来源任务ID
    source_task_id: int | None = Field(default=None, alias="sourceTaskId")
    # 创建时间
    create_at: datetime = Field(alias="createdAt")


# 文生图任务出参模型
class ImageTaskOut(BaseModel):
    """
    文生图任务出参
    """
    # 允许直接从ORM对象构建, 并按别名导出前端驼峰字段
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    # 任务ID
    id: int
    # 任务类型(generate)
    task_type: str = Field(alias="taskType")
    # 任务状态
    status: str
    # 正向提示词
    prompt: str
    # 生成参数
    params: dict | None = None
    # 生成结果
    result: dict | None = None
    # 产出的图片资产ID
    image_id: int | None = Field(default=None, alias="imageId")
    # 任务进度
    progress: int = 0
    # 失败原因
    error_msg: str | None = Field(default=None, alias="errorMsg")
    # 全程耗时(毫秒)
    elapsed_ms: int | None = Field(default=None, alias="elapsedMs")
    # 创建时间
    create_at: datetime = Field(alias="createdAt")


# 图片理解的请求体模型
class UnderstandImageBody(BaseModel):
    """
    图片理解请求体
    """
    # 同时接受 snake_case 与前端驼峰两种入参
    model_config = {"populate_by_name": True}

    # 图片资产ID
    asset_id: int = Field(alias="assetId", description="图片资产ID")
    # 针对图片的问题
    question: str = Field(min_length=1, max_length=1000, description="针对图片的问题")
    # 细节级别: low 省 token, original 保留原图
    detail: str = Field(default="low", pattern="^(low|original)$", description="细节级别")
