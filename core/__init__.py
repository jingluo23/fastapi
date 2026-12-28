"""
core包入口
"""
# 把配置好格式的loguru logger对象直接挂到core包上
# 这样各处才能用 "from core import logger" 拿到logger对象本身
# (不挂的话拿到的是core/logger.py这个模块, 调logger.info会报AttributeError)
# "as logger"是显式再导出的惯用写法, 消除"导入未使用"的告警
from core.logger import logger as logger
