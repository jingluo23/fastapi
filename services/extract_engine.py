"""
抽取引擎
作用: 单条抽取的五段管线, 是整个抽取模块的心脏
纯函数层: 只负责"文本+模板 -> 定档结果", 不碰数据库(建任务/落结果是任务层的事)
"""
from services import llm_client
from utils import robust_parse


def _merge_usage(base: dict, extra: dict) -> dict:
    """账单累加: 一次抽取可能花两笔钱(主调用+防线三修复), 账要合起来算"""
    # 四个账本科目逐一累加(两笔消费合并成一张发票)
    for key in ("input_tokens", "output_tokens", "total_tokens", "thinking_tokens"):
        base[key] = base.get(key, 0) + extra.get(key, 0)  # 没有就当0(第一笔时base是空字典)
    return base


def extract(text: str, template: dict) -> dict:
    """
    单条抽取五段管线: 组装提示词 -> structured_chat -> 解析异常捕获 -> robust_parse兜底 -> 结果定档
    template三要素: {"system": 场景提示词, "schema": Pydantic类, "format_instructions": 格式说明}
    定档: valid一次过 / repaired防线救回 / failed全失败
    注意: 网络故障(LLMServiceError)不是failed——那是系统故障, 原样上抛给接口层
    """
    schema = template["schema"]  # Pydantic类(要从模板里拿出来传给各段用)
    # 结果骨架: 七个字段既是返回值, 也是全程证据(哪一步、花了多少、为什么定这个档)
    # 就像病人的病历首页——先建好空表, 五段管线边跑边填
    result = {
        "status": "failed",    # 定档: valid / repaired / failed(先按最坏打算填failed)
        "data": None,          # 抽取结果(dict口径); failed时为None(没抽出来就没有数据)
        "missing": [],         # 值为None的字段清单(降级依据——告诉运营哪些字段要人工补)
        "raw_content": "",     # 模型原始输出(证据+重跑原料——就算失败也留着)
        "usage": {},           # 全程账单(含修复调用的累加——可能不止一笔)
        "elapsed_ms": 0,       # 全程耗时(毫秒——主调用+可能的一次修复)
        "trace": [],           # 证据链: 每一段的关键决策留痕(排查"为什么定这个档"的第一现场)
    }

    # 第1段: 组装提示词(场景system与格式说明拼接, 后者含json字样满足平台要求)
    # system = 场景设定 + 格式说明——格式说明里有"json"这个词, DeepSeek平台要求的
    messages = [
        {"role": "system", "content": f"{template['system']}\n{template['format_instructions']}"},
        {"role": "user", "content": text},  # 用户消息就是待抽取的原文(一字不改)
    ]

    # 第2段: 结构化调用(网络故障llm_client已重试过, 耗尽则LLMServiceError上抛=系统故障)
    # 这里的调用不try——网络级别的异常让llm_client自己处理(重试/翻译/抛出)
    r = llm_client.structured_chat(messages, schema)
    result["raw_content"] = r["raw_content"]            # 原始输出先存证(不管解析成功与否)
    result["usage"] = _merge_usage(result["usage"], r["usage"])  # 第一笔账入账
    result["elapsed_ms"] += r["elapsed_ms"]             # 第一段耗时入账
    result["trace"].append(
        f"主调用: finish={r['finish_reason']}, parsed={'成功' if r['parsed'] else '失败'}")  # 首条证据

    # 第3段: 一次过 -> valid, 最快的回家路(绝大多数请求走这里)
    if r["parsed"] is not None:                         # parsed非None = 模型一次就交了合法作业
        result["status"] = "valid"                      # 定档valid(一次过, 最干净的档)
        result["data"] = r["parsed"].model_dump()       # Pydantic实例转dict(后续好序列化)
        result["missing"] = [k for k, v in result["data"].items() if v is None]  # 通用缺失扫描

        return result                                   # 直接收工, 防线都不用上

    # 第4段: 解析失败, 上防线(原料是raw_content——第02课造的三道防线在这里接线)
    result["trace"].append(f"解析失败: {(r['parsing_error'] or '未知原因')[:80]}")  # 失败原因留痕(截80字防刷屏)
    data = robust_parse.parse_json_safely(r["raw_content"])  # 防线一: 四步字符串手术救语法
    if data is None:
        # 连dict都救不出(如空输出): 没原料没错误清单, 修复无从谈起
        result["trace"].append("防线一: 没救回, 直接failed")  # 证据链记下防线一失败

        return result                                   # 维持骨架的failed档, 收工

    instance, errors = robust_parse.validate_schema(data, schema)  # 防线二: dict过Pydantic校验
    if instance is not None:
        # 语法修好+语义过关(剥围栏/补括号/换单引号救回): 零额外费用
        result["status"] = "repaired"                   # 定档repaired(被防线救回——和valid区分, 人工修正重点关照)
        result["data"] = instance.model_dump()          # 救回的实例也转dict
        result["missing"] = [k for k, v in result["data"].items() if v is None]  # 缺失扫描(修复档也可能有缺失)
        result["trace"].append("防线一二: 语法修复成功, 零额外费用")  # 零成本救援的证据

        return result

    # 第5段: 语义错误, 防线三喂回模型修复(唯一花钱的救援, 单轮)
    # 走到这里说明: 语法过了但语义不过(如学历给了"本科以上")——防线三拿着错误清单让模型自己改
    rr = robust_parse.repair_round(schema, r["raw_content"], errors, template["format_instructions"])
    result["usage"] = _merge_usage(result["usage"], rr["usage"])  # 第二笔账入账(修复的账单)
    result["elapsed_ms"] += rr["elapsed_ms"]            # 修复耗时也入账

    if rr["parsed"] is not None:                        # 修复成功(parsed有货 = 模型改对了)
        result["status"] = "repaired"                   # 也是repaired档(但证据链会记"防线三"——花了钱的救援)
        result["data"] = rr["parsed"].model_dump()
        result["missing"] = [k for k, v in result["data"].items() if v is None]
        result["trace"].append("防线三: 语义修复成功(一次额外调用)")  # 记下"花钱救回"
    else:
        # 三道防线全失败: 维持failed(骨架初始值就是failed, 不用改)
        result["trace"].append(f"防线三: 修复失败, 最终failed: {(rr['parsing_error'] or '未知')[:80]}")

    return result
