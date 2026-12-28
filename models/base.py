"""
模型基类定义
作用: 单独一个文件定义 Base, 保证"Base 只被创建一次"且不引起循环导入
说明: 每个模型文件都 from models.base import Base, models/__init__.py 再把
      所有模型统一汇总导出 -- 这样 __init__ 里的导入就能全部放在文件顶部
"""
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """所有模型类的基类"""
