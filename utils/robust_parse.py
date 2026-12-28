"""
JSON兜底防线
作用: 当解析失败之后, 把'差一点'的坏输出给救回来
三道防线: 一救语法 / 二查语义 / 三喂回给模型
"""
import json

from pydantic import ValidationError

from services import llm_client


def _balance_brackets(text: str) -> str:
    """给截断的JSON补尾巴: 数清字符串外还开着哪些括号, 逆序补上右括号"""
    # 三个状态标志走一遍全文, 像保安逐门检查哪些门没锁:
    stack = []  # 开着的括号栈: '{' 或 '['(栈顶是最近开的, 补的时候逆序关)
    in_string = False  # 当前是否在字符串内部(字符串里的括号不算数——"Java(8年)"里的括号是内容)
    escape = False  # 是否处于转义中(上一个字符是反斜杠: \"是转义引号不是字符串结束)
    for ch in text:
        if escape:  # 转义中的字符直接跳过(不参与任何判断, 它只是被反斜杠带着的乘客)
            escape = False
            continue
        if ch == "\\" and in_string:  # 字符串里的反斜杠: 开启转义(下一个字符特殊对待)
            escape = True
            continue
        if ch == '"':  # 非转义引号: 进出字符串的门(开关切换)
            in_string = not in_string
            continue
        if not in_string and ch in "{[":
            stack.append(ch)  # 字符串外的开括号: 入栈(记下这扇门开了)
        elif not in_string and ch in "}]" and stack:
            # 字符串外的闭括号且栈里有对应的门: 出栈(注意配对关最近开的门; 多余的闭括号直接忽略)
            stack.pop()

    # 补尾: 先补没闭合的字符串引号, 再按开括号的逆序补右括号(后开的先关)
    result = text
    if in_string:  # 字符串没闭合: 先补个引号把它关上
        result += '"'

    for ch in reversed(stack):  # 逆序: "{"开"[",关闭时先"]"后"}"
        result += "}" if ch == "{" else "]"

    return result


def parse_json_safely(text) -> dict | None:
    """
    防线一: 四步字符串手术, 专救"差一点"的坏JSON
    直接解析 -> 剥围栏 -> 补截断括号 -> 单引号转双引号; 全失败返回None
    """
    if not text or not text.strip():  # 空文本没得救(手术台上没有病人)
        return None

    # 候选清单: 原文 + 每步手术的产物, 逐个试解析(哪个先成功用哪个)
    candidates = [text]

    # 第2步: 剥markdown围栏(模型爱把JSON包在```json ... ```里——但解析器只要肉不要壳)
    stripped = text.strip()
    if stripped.startswith("```"):
        # 去掉第一行(```json)和围栏尾行, 中间才是肉(变量名用line: 单字母l容易和数字1混淆)
        inner = "\n".join(line for line in stripped.splitlines()[1:] if not line.strip().startswith("```"))
        candidates.append(inner)  # 剥好的也是候选之一
        stripped = inner  # 后续手术在剥好的文本上继续(不能在壳上补括号)

    # 第3步: 补截断括号(输出被max_tokens掐断, 右括号不够——半截楼补封顶)
    balanced = _balance_brackets(stripped)
    if balanced != stripped:  # 补出了东西(说明确实缺), 也进候选
        candidates.append(balanced)
        stripped = balanced

    # 第4步: 单引号转双引号(python风格的假JSON: {'name': '张三'}——JSON标准只认双引号)
    if "'" in stripped:
        candidates.append(stripped.replace("'", '"'))

    # 逐个候选试解析: 第一个解析成功的dict就是它(手术成功, 病人苏醒)
    for candidate in candidates:
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):  # 是dict才算(数字/字符串/列表不是我们要的抽取结果)
                return data
        except json.JSONDecodeError:  # 这个候选不行, 换下一个(手术失败不声张)
            continue

    return None  # 所有候选全军覆没: 防线一宣告失败(None是信号, 不是错误)


def validate_schema(data: dict, schema_cls):
    """
    防线二: dict过Pydantic校验; 失败产出人话化错误清单(可直接喂回模型)
    返回 (实例, None) 或 (None, 错误清单)
    """
    try:
        # 一步过: dict直接实例化成Schema对象(语法对+语义对, 防线二的活儿干完了)
        return schema_cls.model_validate(data), None
    except ValidationError as e:
        # 校验失败: 把e.errors()的结构化清单翻译成人话——有两个读者:
        # 一是日志前的你(哪里错了), 二是防线三的模型(照着清单修)
        errors = []
        for err in e.errors():
            loc = ".".join(str(x) for x in err["loc"])  # 嵌套字段定位: a.b.c(错误在哪个字段)
            errors.append(f"字段{loc}: {err['msg']}")  # "字段education: 只能取六档之一"

        return None, errors


def repair_round(schema, bad_output: str, error_list: list, format_instructions: str = "") -> dict:
    """
    防线三: 坏输出+错误清单喂回模型当场修复(单轮; 修没修好看返回里的parsed)
    """
    error_text = "\n".join(f"- {e}" for e in error_list)  # 错误清单排版成列表(一条一行, 模型好对照)
    # 修复提示词三要素: 身份(JSON修复助手)+材料(坏输出+清单)+要求(只输出正确json不解释)
    messages = [
        # 可选拼上格式说明(截断的半截缺字段时模型需要知道完整Schema)
        {"role": "system", "content": (
            "你是JSON修复助手。下面这个json有错误, 请修正所有错误, "
            f"只输出修正后的json对象, 不要任何解释。\n{format_instructions}"
        )},
        {"role": "user", "content": f"有错误的json:\n{bad_output}\n\n错误清单:\n{error_text}"},
    ]

    # 走structured_chat发修复请求: 返回里的parsed非None就是修好了(解析失败仍走字段, 调用方决定放弃)
    return llm_client.structured_chat(messages, schema)
