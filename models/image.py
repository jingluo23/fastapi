"""
图像工坊模型 image_asset / image_task
作用: 保存图片资产(上传/生成)与文生图任务
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# SQLAlchemy 字段类型与默认值函数
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
# JSONB: 存生成参数与生成结果
from sqlalchemy.dialects.postgresql import JSONB
# ORM 字段声明工具
from sqlalchemy.orm import Mapped, mapped_column

# 共享的模型基类
from models.base import Base


# 图片资产表模型
class ImageAsset(Base):
    """
    图片资产表
    上传的图与生成的图都落在这张表, 区别只在 asset_type
    """
    # 对应的数据库表名
    __tablename__ = "image_asset"

    # 资产ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="资产ID")
    # 归属用户ID(逻辑外键 -> user.user_id)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 资产类型: upload上传 / generated生成
    asset_type: Mapped[str] = mapped_column(String(20), nullable=False, default="upload",
                                            comment="资产类型(upload上传/generated生成)")
    # 文件相对路径: 相对 file 根目录, 例如 image/202611/xxx.png
    file_path: Mapped[str] = mapped_column(String(500), nullable=False, comment="文件相对路径")
    # 缩略图相对路径: 列表页用, 为空表示还没生成缩略图
    thumb_path: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="缩略图相对路径")
    # 图片格式: jpg/png/webp, 按文件内容判断后写入
    format: Mapped[str] = mapped_column(String(20), nullable=False, comment="图片格式(jpg/png/webp)")
    # 图片宽度(像素)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="图片宽度(像素)")
    # 图片高度(像素)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="图片高度(像素)")
    # 文件大小(字节)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="文件大小(字节)")
    # 来源任务ID: 生成图回填 image_task.id, 上传图为空
    source_task_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True,
                                                       comment="来源任务ID(生成图回填)")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )


# 文生图任务表模型
class ImageTask(Base):
    """
    文生图任务表
    一次生成请求一条记录, 状态机 pending -> running -> done/failed
    """
    # 对应的数据库表名
    __tablename__ = "image_task"

    # 任务ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="任务ID")
    # 归属用户ID(逻辑外键 -> user.user_id)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 任务类型: generate文生图
    task_type: Mapped[str] = mapped_column(String(20), nullable=False, default="generate",
                                           comment="任务类型(generate文生图)")
    # 任务状态: pending排队 / running生成中 / done完成 / failed失败
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending",
                                        comment="任务状态(pending排队/running生成中/done完成/failed失败)")
    # 正向提示词
    prompt: Mapped[str] = mapped_column(Text, nullable=False, comment="正向提示词")
    # 生成参数: size/n/seed/negative_prompt 等
    params: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="生成参数(size/n/seed等)")
    # 生成结果: results 数组(远端URL/orig_prompt/actual_prompt) + 本地资产ID
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="生成结果(远端结果与本地资产)")
    # 产出的图片资产ID: 课程固定 n=1, 只记一张
    image_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, comment="产出的图片资产ID")
    # 任务进度(0-100)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="任务进度(0-100)")
    # 失败原因: 审核拒绝/超时/服务错误
    error_msg: Mapped[str | None] = mapped_column(Text, nullable=True, comment="失败原因")
    # 全程耗时(毫秒)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="全程耗时(毫秒)")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
