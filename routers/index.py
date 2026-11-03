"""
首页路由
"""
from fastapi import APIRouter

from core.logger import logger

# 创建一个路由对象(一个路由对象就代表一个接口)
router = APIRouter()

@router.get("/", summary="后端首页")
def home():
    logger.info("有人访问了首页")
    # 接口要返回的内容
    return "你好呀, 恭喜你成功启动了后端~"