"""
工具注册
作用: 定义AI可以调用的全部"工具", 并统一登记造册
本文件只回答两个问题--"有哪些工具可以使用"和"一个工具怎么执行"
"""
import ast
import operator
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from langchain_core.tools import tool
from pydantic import BaseModel, Field


class GetCurrentTimeInput(BaseModel):
    """
    时间工具的参数说明书
    作用: 告诉模型"这个工具收什么参数、什么格式"
    """
    timezone: str = Field(
        default="Asia/Shanghai",
        description="标准时区名, 此处使用上海时间"
    )


# 星期翻译表
_WEEK_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日", ]


@tool(args_schema=GetCurrentTimeInput)
def get_current_time(timezone: str = "Asia/Shanghai") -> str:
    """
    获取指定时区的当前日期和时间(问"现在几点""今天几号"必须调用我, 你自己并不知道当下时间)
    """
    try:
        now = datetime.now(ZoneInfo(timezone))
    except (KeyError, ValueError):
        # 时区不认识: 不抛异常, 返回一句人话, 让模型自己向用户圆场
        return f"工具执行失败, 不认识时区名\"{timezone}\", 请使用标准写法, 比如:Asia/Shanghai"

    # 拼接回答: 日期 时间 星期(时区)
    return f"{now.strftime('%Y-%m-%d %H:%M:%S')} {_WEEK_CN[now.weekday()]} ({timezone})"


class CalculatorInput(BaseModel):
    """计算器工具的参数说明书"""
    # 表达式: 模型把用户的话翻译成标准算式填进来, 如"(3.5+2.8)*12"
    expression: str = Field(description="数学表达式字符串, 支持+ - * / // % **和括号, 例如(3.5+2.8)*12")


# 二元运算白名单: 允许出现的运算符 -> 对应的operator函数
# 加减乘除/整除/取余/乘方, 七种够教学用了; 不在名单上的(如位运算)一律拒绝
_BIN_OPS = {
    ast.Add: operator.add,  # +
    ast.Sub: operator.sub,  # -
    ast.Mult: operator.mul,  # *
    ast.Div: operator.truediv,  # /
    ast.FloorDiv: operator.floordiv,  # // 整除
    ast.Mod: operator.mod,  # % 取余
    ast.Pow: operator.pow,  # ** 乘方
}

# 一元运算白名单: 负号(-5)和正号(+5)
_UNARY_OPS = {
    ast.USub: operator.neg,  # -x
    ast.UAdd: operator.pos,  # +x
}

# 乘方指数上限: 防"2**99999999"这类炸弹——天文数字的幂运算能把CPU卡死(DoS攻击)
_MAX_EXPONENT = 64


def _safe_eval(node: ast.AST) -> float:
    """
    递归求值语法树: 只放行白名单节点, 见到任何"生面孔"立即拒绝
    原理: eval危险在于它什么都执行; 我们先把表达式解析成树,
    再亲手检查每一个节点——就像机场安检, 包里的东西一件件过机器
    """
    # 根节点: 语法树的"包装盒", 求值里面的正文即可
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)

    # 数字字面量: 只认int/float, 字母/字符串一律不放行
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value

    # 二元运算(a+b): 运算符要在白名单里, 左右两边再递归安检
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        # 乘方单独设卡: 指数太大直接拒(防DoS), 其余运算照常递归
        if isinstance(node.op, ast.Pow) and abs(_safe_eval(node.right)) > _MAX_EXPONENT:
            raise ValueError(f"乘方指数过大(上限{_MAX_EXPONENT}), 拒绝计算")
        return _BIN_OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))

    # 一元运算(-a): 同款白名单检查
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_safe_eval(node.operand))

    # 走到这说明出现了白名单外的东西(函数调用/变量名/__import__...): 安检不过, 整体拒绝
    raise ValueError(f"表达式含不允许的元素: {type(node).__name__}")


@tool(args_schema=CalculatorInput)
def calculator(expression: str) -> str:
    """
    精确计算数学表达式(所有算数题必须调用我, 你心算大数字会错)
    """
    try:
        # 第一步: 文本 -> 语法树
        tree = ast.parse(expression, mode="eval")
        # 第二步: 将白名单递归求值(任何非法元素在这个地方都要被拦下)
        result = _safe_eval(tree)
    except ZeroDivisionError:
        return "工具执行失败: 除数为0, 表达式无法计算"
    except (SyntaxError, ValueError, TypeError) as e:
        # 非法表达式(含注入攻击): 翻译成人话返回, 让模型换个方式回应用户
        return f"工具执行失败: 表达式不合法({e})"

    # 整数结果去掉多余的.0, 浮点数保持原样
    shown = int(result) if isinstance(result, float) and result.is_integer() else result

    return f"{expression} = {shown}"


class GetWeatherInput(BaseModel):
    """天气工具的参数说明书"""
    # 城市名: 模型从用户话里提取城市填进来; 中文英文都行(接口支持多语言)
    city: str = Field(description="城市名称, 支持中文(如北京)或英文(如Beijing)")


# 城市名转坐标接口(免费无Key): 逗号都不用注册, 拿来就用
_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
# 天气预报接口(免费无Key): 拿坐标换实时天气
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
# HTTP超时(秒): 外部接口再慢也不能让用户干等, 到点掐线
_HTTP_TIMEOUT = 10.0


def _geocode(city: str) -> dict | None:
    """
    城市名 -> 经纬度
    """
    try:
        resp = httpx.get(_GEOCODE_URL, params={"name": city, "count": 1, "language": "zh"}, timeout=_HTTP_TIMEOUT)
        # 如果出现了(4xx, 5xx)的错误码, 直接抛出
        resp.raise_for_status()
    except httpx.HTTPError:
        return None

    # 如果出现了一个现实中不存在的城市名
    results = resp.json().get("results") or []
    # 没查到
    if not results:
        return None

    # 只取第一个结果
    first = results[0]

    return {"name": first.get("name", city), "latitude": first.get("latitude"), "longitude": first.get("longitude")}


def _describe_weather(code: int) -> str:
    """
    天气码 -> 中文天气描述
    Open-Meteo用整数天气码(WMO标准): 0=晴, 1-3=多云族, 51-67=雨族...
    模型看"码61"没感觉, 翻译成"小雨"它才会说人话
    """
    # 分段映射表: (区间上限, 描述) 从小到大排列, 命中即返回
    bands = [
        (0, "晴"), (3, "多云"), (48, "雾"), (57, "冻毛毛雨"), (67, "雨"),
        (77, "小雪"), (82, "阵雨"), (86, "阵雪"), (99, "雷暴"),
    ]

    for limit, text in bands:
        if code <= limit:
            return text

    return "未知天气"  # 超出对照表的码(理论上不会出现), 兜底描述


@tool(args_schema=GetWeatherInput)
def get_weather(city: str) -> str:
    """
    查询指定城市的天气(问天气时必须调用我, 你不能联网, 编造的天气会误导用户)
    """
    # 第一步: 将城市名转换为坐标
    location = _geocode(city)
    if location is None:
        # 查不到城市
        return f"工具执行失败: 没有找到城市\"{city}\", 请确认城市名称是否正确"

    # 第二部: 通过坐标查询实时天气
    try:
        resp = httpx.get(_FORECAST_URL, params={
            "latitude": location["latitude"],
            "longitude": location["longitude"],
            "current_weather": True  # 只要现在的实时天气数据
        }, timeout=_HTTP_TIMEOUT)
        resp.raise_for_status()
    except httpx.HTTPError:
        return f"工具执行失败: 天气服务暂时不可用, 请稍后再试"

    # 实况数据藏在current_weather字段里(温度/风速/天气码三件套)
    current = resp.json().get("current_weather") or {}
    temperature = current.get("temperature")  # 气温(摄氏度)
    windspeed = current.get("windspeed")  # 风速(公里/小时)
    weathercode = current.get("weathercode", -1)  # 天气码(-1=接口没给, 走"未知"兜底)

    # 拼成一句给模型看的实况汇报: 城市(天气), 气温, 风速
    return (f"{location['name']}当前天气: {_describe_weather(weathercode)}, "
            f"气温{temperature}°C, 风速{windspeed}km/h")


class SendNoticeInput(BaseModel):
    """
    公告工具的参数说明书
    """
    # 标题
    title: str = Field(description="公告标题, 简短一句话")
    # 公告内容
    content: str = Field(description="公告正文, 把要告诉所有用户的事情写清楚")


# 公告存档文件: 模拟"对外可见"的副作用(查天气错了重查就行, 公告发错了可收不回来)
_NOTICE_FILE = Path(__file__).resolve().parents[2] / "file" / "notices.txt"


@tool(args_schema=SendNoticeInput)
def send_notice(title: str, content: str) -> str:
    """
    发布一条系统公告, 所有用户都会看到(敏感操作: 调用后会由运行时自动拦截并转人工审批, 你直接调用即可)
    """
    _NOTICE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(_NOTICE_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {title}\n{content}\n\n")

    return f"公告已发布: 标题《{title}》, 正文: {content}"


# 工具总清单: 新工具写好后在这里登记一行
TOOL_LIST = [get_current_time, calculator, get_weather, send_notice]

# 按名字索引的字典
TOOL_MAP = {t.name: t for t in TOOL_LIST}

# 敏感工具名单: 在这里面的工具在执行前前必须先通过人工审批
SENSITIVE_TOOLS = {"send_notice"}

# 前端展示用的工具清单: 名字+用途+是否敏感(敏感的工具前端会打上"需审批"的标记)
TOOL_VIEW = [
    {"name": "get_current_time", "label": "当前时间", "sensitive": False},
    {"name": "calculator", "label": "计算器", "sensitive": False},
    {"name": "get_weather", "label": "天气查询", "sensitive": False},
    {"name": "send_notice", "label": "发布公告", "sensitive": True},
]
