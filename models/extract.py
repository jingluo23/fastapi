"""
抽取模板模型 extract_template
"""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class ExtractTemplate(Base):
    """抽取模板对象 extract_template"""
    __tablename__ = "extract_template"

    # 模板ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="模板ID")
    # 模板名称
    name: Mapped[str] = mapped_column(String(64), nullable=False, comment="模板名称")
    # 场景标识(一个场景只允许一个模板, 唯一索引兜底拒收重复)
    scene: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True, comment="场景标识")
    # 场景提示词(业务三要素之一)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False, comment="场景提示词")
    # Schema的JSON文本(业务三要素之二, 运行时compile_schema动态编译成Pydantic类)
    # 字段名避开schema_json: 它撞了Pydantic BaseModel的保留属性名, 会持续告警
    schema_text: Mapped[str] = mapped_column(Text, nullable=False, comment="JSON Schema文本")
    # few-shot示例(业务三要素之三; MySQL严格模式TEXT列不许带默认值, 空串默认由应用层给)
    example: Mapped[str] = mapped_column(Text, nullable=False, comment="few-shot示例")
    # 版本号: 每次编辑自增, 审计从第一天就位(抽取结果会记录当时的模板版本)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", comment="模板版本(编辑自增)")
    # 启用状态: 0停用 1启用(停用的模板不能正式跑, 只能试跑)
    is_enabled: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1",
                                            comment="启用状态(0停用 1启用)")
    # 创建时间(数据库默认当前时间)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp(), comment="创建时间")
    # 更新时间(默认当前时间, 行更新时自动刷新)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.current_timestamp(), onupdate=func.current_timestamp(), comment="更新时间"
    )
