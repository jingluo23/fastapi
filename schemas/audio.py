"""
语音工坊的数据契约
作用: 定义音频资产与语音任务的出参模型
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# Pydantic: 出参模型与字段声明
from pydantic import BaseModel, ConfigDict, Field


# 音频资产出参模型
class AudioAssetOut(BaseModel):
    """
    音频资产出参
    """
    # 允许直接从ORM对象构建, 并按别名导出前端驼峰字段
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    # 资产ID
    id: int
    # 资产类型(upload/generated)
    asset_type: str = Field(alias="assetType")
    # 原始文件相对路径
    original_path: str = Field(alias="originalPath")
    # 归一化WAV相对路径
    wav_path: str = Field(alias="wavPath")
    # 原始格式
    format: str
    # 音频时长(毫秒)
    duration_ms: int = Field(alias="durationMs")
    # 原始文件大小(字节)
    file_size: int = Field(alias="fileSize")
    # 来源任务ID
    source_task_id: int | None = Field(default=None, alias="sourceTaskId")
    # 创建时间
    create_at: datetime = Field(alias="createdAt")


# 语音任务出参模型
class AudioTaskOut(BaseModel):
    """
    语音任务出参
    """
    # 允许直接从ORM对象构建, 并按别名导出前端驼峰字段
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    # 任务ID
    id: int
    # 任务类型(asr/tts)
    task_type: str = Field(alias="taskType")
    # 任务状态
    status: str
    # 输入音频资产ID
    audio_id: int | None = Field(default=None, alias="audioId")
    # 输入文本
    input_text: str | None = Field(default=None, alias="inputText")
    # 任务参数
    params: dict | None = None
    # 任务结果
    result: dict | None = None
    # 输出音频资产ID
    audio_out_id: int | None = Field(default=None, alias="audioOutId")
    # 任务进度
    progress: int = 0
    # 失败原因
    error_msg: str | None = Field(default=None, alias="errorMsg")
    # 全程耗时(毫秒)
    elapsed_ms: int | None = Field(default=None, alias="elapsedMs")
    # 创建时间
    create_at: datetime = Field(alias="createdAt")


# 发起转写的请求体
class TranscribeBody(BaseModel):
    """
    发起转写的请求体
    """
    # 同时接受 snake_case 与前端驼峰
    model_config = {"populate_by_name": True}

    # 音频资产ID
    asset_id: int = Field(alias="assetId", ge=1, description="音频资产ID")


# 发起合成的请求体
class SynthesizeBody(BaseModel):
    """
    发起合成的请求体
    """
    # 同时接受 snake_case 与前端驼峰
    model_config = {"populate_by_name": True}

    # 合成文本
    text: str = Field(min_length=1, max_length=10000, description="合成文本")
    # 音色: stella / tide
    voice_id: str = Field(default="stella", pattern="^(stella|tide)$", alias="voiceId",
                          description="音色")


# 生成会议纪要的请求体
class MinutesBody(BaseModel):
    """
    生成会议纪要的请求体
    """
    # 同时接受 snake_case 与前端驼峰
    model_config = {"populate_by_name": True}

    # 已完成的转写任务ID
    task_id: int = Field(alias="taskId", ge=1, description="转写任务ID")
