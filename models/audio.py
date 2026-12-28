"""
语音工坊模型 audio_asset / audio_task
作用: 保存音频资产(上传/合成)与转写、合成任务
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# SQLAlchemy 字段类型与默认值函数
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
# JSONB: 存任务参数与结果
from sqlalchemy.dialects.postgresql import JSONB
# ORM 字段声明工具
from sqlalchemy.orm import Mapped, mapped_column

# 共享的模型基类
from models.base import Base


# 音频资产表模型
class AudioAsset(Base):
    """
    音频资产表
    上传音频与合成音频都落在这张表, 区别只在 asset_type
    """
    # 对应的数据库表名
    __tablename__ = "audio_asset"

    # 资产ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="资产ID")
    # 归属用户ID(逻辑外键 -> user.user_id)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 资产类型: upload上传 / generated合成
    asset_type: Mapped[str] = mapped_column(String(20), nullable=False, default="upload",
                                            comment="资产类型(upload上传/generated合成)")
    # 原始文件相对路径
    original_path: Mapped[str] = mapped_column(String(500), nullable=False, comment="原始文件相对路径")
    # 归一化WAV相对路径: 16k单声道16位
    wav_path: Mapped[str] = mapped_column(String(500), nullable=False, comment="归一化WAV相对路径")
    # 原始格式: mp3/m4a/wav/ogg/flac/aac
    format: Mapped[str] = mapped_column(String(20), nullable=False,
                                        comment="原始格式(mp3/m4a/wav/ogg/flac/aac)")
    # 音频时长(毫秒)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, comment="音频时长(毫秒)")
    # 原始文件大小(字节)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="原始文件大小(字节)")
    # 来源任务ID: 合成音频回填 audio_task.id
    source_task_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True,
                                                       comment="来源任务ID(合成音频回填)")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )


# 语音任务表模型
class AudioTask(Base):
    """
    语音任务表
    转写与合成共用, 状态机 pending -> running -> done/failed
    """
    # 对应的数据库表名
    __tablename__ = "audio_task"

    # 任务ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="任务ID")
    # 归属用户ID(逻辑外键 -> user.user_id)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 任务类型: asr转写 / tts合成
    task_type: Mapped[str] = mapped_column(String(20), nullable=False, default="asr",
                                           comment="任务类型(asr转写/tts合成)")
    # 任务状态
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending",
                                        comment="任务状态(pending排队/running执行中/done完成/failed失败)")
    # 输入音频资产ID(转写用)
    audio_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, comment="输入音频资产ID")
    # 输入文本(合成用)
    input_text: Mapped[str | None] = mapped_column(Text, nullable=True, comment="输入文本")
    # 任务参数: 音色/说话人开关等
    params: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="任务参数")
    # 任务结果: 文稿JSON/音频信息
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="任务结果")
    # 输出音频资产ID(合成用)
    audio_out_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, comment="输出音频资产ID")
    # 任务进度(0-100)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="任务进度(0-100)")
    # 失败原因
    error_msg: Mapped[str | None] = mapped_column(Text, nullable=True, comment="失败原因")
    # 全程耗时(毫秒)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程耗时(毫秒)")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
