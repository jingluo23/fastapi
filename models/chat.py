"""
AI对话模型 chat_session / chat_message
"""
# datetime: 给时间戳字段做类型注解用
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, func, Text
from sqlalchemy.orm import Mapped, mapped_column

# 所有模型共享的"地基"
from models.base import Base


class ChatSession(Base):
    """
    会话表 chat_session (一场对话的"文件夹")
    """
    __tablename__ = "chat_session"

    # 会话ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="会话ID")
    # 会话标题(自动命名: 首条用户消息的前20字)
    title: Mapped[str] = mapped_column(String(100), nullable=False, default="新会话", comment="会话标题")
    # 归属用户ID(逻辑外键 -> user.user_id)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
    # 最后活跃时间(每轮对话后由应用层更新, 会话列表按照它来倒序排序)
    update_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="最后活跃时间"
    )


class ChatMessage(Base):
    """
    消息表 chat_message (文件夹里面的一条条消息)
    """
    __tablename__ = "chat_message"

    # 消息ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="会话ID")
    # 所属会话ID
    session_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="归属用户ID")
    # 角色(user用户发言 / assistant模型回答; system提示词每次会动态拼接, 不存数据库)
    role: Mapped[str] = mapped_column(String(20), nullable=False, comment="角色(user/assistant)")
    # 消息内容(模型的回答通常很长, 所以用Text不设长度)
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="消息内容")
    # 本条消息的token数
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="本条消息的token数")
    interrupted: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="是否回答半截(0完整 1中断)")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
