"""
模型统一导出
作用: 保证定义模型时 Base 只被创建一次, 所有模型共享一个 Base
"""
from sqlalchemy.orm import DeclarativeBase

from models.relation import UserRole
from schemas.role import Role


class Base(DeclarativeBase):
    """所有模型类的基类"""
    pass


from models.user import User

__all__ = ["Base", "User", "UserRole", "Role"]
