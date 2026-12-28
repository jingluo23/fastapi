"""
抽取模板注册表(内置四场景)
作用: "场景 -> 模板配置"的统一登记处, 引擎的template参数从此有处可取
三要素业务口径: 场景提示词(system) / Schema / few-shot示例(示例拼进system, 是提示词技法)
局限: 代码级注册表, 改模板要发版重启 —— 第05课把它入库, 运营自己就能改
"""
import json

from langchain_core.output_parsers import PydanticOutputParser

from schemas.extract import MinutesSchema, CommentSchema, ContractSchema, ResumeSchema

# 场景标识: 前端下拉框/模板表/日志统计都用这套口径——全系统对"场景"的统一叫法
SCENES = ("resume", "contract", "comment", "minutes")

# 每场景的静态配置: Schema类 + 场景提示词 + few-shot示例
# 这就是"模板三要素"的代码形态——改这里的任何一项都要发版重启(第05课入库后运营自己改)
_SCENE_CONFIGS = {
    # 简历场景: 抽候选人信息(姓名/学历/技能/年限)
    "resume": {
        "schema": ResumeSchema,  # Pydantic类(字段约束在类定义里)
        "system": "你是简历信息抽取助手, 从用户文本中抽取候选人信息。没提到的字段给null, 不要编造。",
        "example": ("输入'张三, 本科, 会Python, 3年经验' -> "
                    '{"name": "张三", "education": "本科", "skills": ["Python"], "years": 3}'),
    },
    # 合同场景: 抽甲乙方/金额/期限/关键条款(金额换算成元——聚合友好)
    "contract": {
        "schema": ContractSchema,  # Pydantic类(字段约束在类定义里)
        "system": ("你是合同要点抽取助手, 从用户文本中抽取合同关键信息。"
                   "金额换算成以元为单位的数值, 期限保留原文, 没提到的字段给null。"),
        "example": ("输入'甲方A公司, 乙方B公司, 合同金额10万元, 2026年6月30日前交付' -> "
                    '{"party_a": "A公司", "party_b": "B公司", "amount": 100000, '
                    '"due_date": "2026年6月30日前", "key_terms": []}'),
    },
    # 评论场景: 抽情感+关键词+功能点(system里埋了"优缺点并存→中评"的判断规则)
    "comment": {
        "schema": CommentSchema,  # Pydantic类(字段约束在类定义里)
        "system": ("你是商品评论分析助手, 从用户评论中抽取情感倾向与关注点。"
                   "评论同时提到优点和缺点时, 整体偏正面算好评、整体偏负面算差评、说不清算中评。"),
        "example": ("输入'耳机音质不错, 续航给力, 就是有点贵' -> "
                    '{"sentiment": "好评", "keywords": ["音质", "续航", "贵"], "mentions": ["音质", "续航", "价格"]}'),
    },
    # 纪要场景: 抽主题/决议/待办/参会人(待办自带负责人和期限)
    "minutes": {
        "schema": MinutesSchema,  # Pydantic类(字段约束在类定义里)
        "system": "你是会议纪要抽取助手, 从用户文本中抽取主题、决议、待办与参会人。待办条目要带上负责人和期限。",
        "example": ("输入'主题: 上线计划。决定12月1日发布。张三负责测试, 李四负责文档。参会: 王五、赵六。' -> "
                    '{"topic": "上线计划", "decisions": ["12月1日发布"], '
                    '"action_items": ["张三负责测试", "李四负责文档"], '
                    '"attendees": ["王五", "赵六"]}'),
    },
}

# Schema翻译器缓存: 每场景的格式说明只生成一次(build_template反复调用不用重复翻译)
# 格式说明生成是有成本的操作(遍历Pydantic类的所有字段), 批量任务每条都调build_template
# 不缓存的话一万条就翻译一万次——启动时一次建好, 后续零成本复用
_PARSERS = {scene: PydanticOutputParser(pydantic_object=cfg["schema"]) for scene, cfg in _SCENE_CONFIGS.items()}


def build_template(scene: str) -> dict:
    """
    场景 -> 引擎要的模板三要素(system/schema/format_instructions)
    few-shot示例拼进system: 示例本质是提示词的一部分(阶段02的few-shot技法)
    """
    # 从注册表取配置(拼错的场景名在这就被拦下——带可选列表的人话报错)
    cfg = _SCENE_CONFIGS.get(scene)
    if cfg is None:
        raise ValueError(f"未注册的抽取场景: {scene}(可选: {', '.join(SCENES)})")
    # 组装引擎契约形态: 业务三要素(提示词/Schema/示例) -> 引擎三要素(system/schema/格式说明)
    return {
        # system = 场景提示词 + 换行 + few-shot示例(示例拼进system是阶段02的技法)
        "system": f"{cfg['system']}\n示例: {cfg['example']}",
        "schema": cfg["schema"],  # Pydantic类直接传引用
        "format_instructions": _PARSERS[scene].get_format_instructions(),  # 从缓存取(零成本)
    }


# 内置场景的入库种子名(第06课种子导入用; 追加常量, 不动上面的注册表)
# 名字是给人看的——运营在模板管理页看到的"简历抽取"就是这里的值
SEED_NAMES = {
    "resume": "简历抽取",
    "contract": "合同要点抽取",
    "comment": "商品评论分析",
    "minutes": "会议纪要抽取",
}

# 内置场景的入库Schema(简化JSON Schema形态, 与前端编辑器维护的同款;
# 只写字段名/类型/枚举/描述, 编译细节交给compile_schema)
# 注意: 这里的Schema是文本(存库用), 和上面_SCENE_CONFIGS里的Pydantic类是两种形态——
# Pydantic类是开发期契约(IDE有类型检查), JSON Schema文本是运行期配置(管理员可编辑)
SEED_SCHEMAS = {
    # 简历Schema: name必填(唯一required), 其余可空; 学历六档枚举
    "resume": json.dumps({
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "候选人姓名"},
            "education": {"type": "string", "enum": ["大专", "本科", "硕士", "博士", "高中及以下", "其他"],
                          "description": "最高学历, 六档之一; 没提到给null"},
            "skills": {"type": "array", "items": {"type": "string"}, "description": "技能关键词列表"},
            "years": {"type": "integer", "description": "工作年限, 非负整数; 没提到给null"},
        },
        "required": ["name"],  # name是必填(没名字的简历没法用)
    }, ensure_ascii=False),
    # 合同Schema: 全字段可空(合同片段可能只提到部分信息)
    "contract": json.dumps({
        "type": "object",
        "properties": {
            "party_a": {"type": "string", "description": "甲方名称; 没提到给null"},
            "party_b": {"type": "string", "description": "乙方名称; 没提到给null"},
            "amount": {"type": "number", "description": "合同金额, 数值口径单位元(50万元输出500000); 没提到给null"},
            "due_date": {"type": "string", "description": "履行期限, 保留原文表述; 没提到给null"},
            "key_terms": {"type": "array", "items": {"type": "string"}, "description": "关键条款清单"},
        },
        "required": [],  # 合同片段可能只提一个金额, 全部可空
    }, ensure_ascii=False),
    # 评论Schema: sentiment必填(没情感的评论分析没有意义), 三档枚举
    "comment": json.dumps({
        "type": "object",
        "properties": {
            "sentiment": {"type": "string", "enum": ["好评", "中评", "差评"],
                          "description": "情感倾向, 三档: 好评/中评/差评"},
            "keywords": {"type": "array", "items": {"type": "string"}, "description": "评论关键词列表"},
            "mentions": {"type": "array", "items": {"type": "string"}, "description": "评论提及的功能点列表"},
        },
        "required": ["sentiment"],  # 情感是评论分析的地基指标, 必填
    }, ensure_ascii=False),
    # 纪要Schema: 全字段可空(可能只有主题没有待办)
    "minutes": json.dumps({
        "type": "object",
        "properties": {
            "topic": {"type": "string", "description": "会议主题; 没提到给null"},
            "decisions": {"type": "array", "items": {"type": "string"}, "description": "会议决议清单"},
            "action_items": {"type": "array", "items": {"type": "string"},
                             "description": "待办事项清单, 每条含负责人与期限"},
            "attendees": {"type": "array", "items": {"type": "string"}, "description": "参会人姓名列表"},
        },
        "required": [],  # 纪要片段可能只记了主题, 全部可空
    }, ensure_ascii=False),
}
