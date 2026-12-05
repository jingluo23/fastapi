"""
抽取内容
作用: 定义"抽取结果长什么样子"--字段/类型/约束/缺失策略, 是整个抽取模块的数据契约
"""
from datetime import datetime
from typing import Literal, Optional

from langchain_core.output_parsers import PydanticOutputParser
from pydantic import BaseModel, Field, field_serializer


class ResumeSchema(BaseModel):
    """
    简历抽取
    """
    # 姓名: 必抓字段; 可以为None
    name: Optional[str] = Field(default=None, description="候选人姓名")
    # 学历: 六档枚举, 模型自创"本科以上"这种词会被直接打回; 没提到是None
    education: Optional[Literal["大专", "本科", "硕士", "博士", "高中及以下", "其他"]] = Field(
        default=None, description="最高学历, 只能取六档之一: 大专/本科/硕士/博士/高中及以下/其他"
    )
    # 技能: 没提到给空列表(列表的缺失形态就是空, 不用None)
    skills: list[str] = Field(default_factory=list, description="技能关键词列表")
    # 年限: 允许缺失(应届简历常不写); 给了就必须是0~50的整数
    years: Optional[int] = Field(default=None, ge=0, le=50, description="工作年限, 非负整数; 简历没写是null")


class CommentSchema(BaseModel):
    """商品评论抽取Schema: 情感三档 + 关注点清单"""
    # 情感: 三档枚举, 评论分析的地基指标
    sentiment: Literal["好评", "中评", "差评"] = Field(description="情感倾向, 三档: 好评/中评/差评")
    # 关键词: 评论里的高频关注点
    keywords: list[str] = Field(default_factory=list, description="评论关键词列表")
    # 提及的功能点: 用户实际点名的功能(产品改进的输入)
    mentions: list[str] = Field(default_factory=list, description="评论提及的功能点列表")


class ContractSchema(BaseModel):
    """合同要点抽取Schema: 甲乙方/金额/期限/关键条款"""
    # 设计口径: 法务对名字/财务要金额/项目盯期限——字段全按下游报表反推
    # 甲方: 可空——合同片段常只提到一方, 缺一方不让整单报废
    party_a: Optional[str] = Field(default=None, description="甲方名称; 没提到给null")
    party_b: Optional[str] = Field(default=None, description="乙方名称; 没提到给null")  # 乙方同理可空
    # 金额用float: 下游要汇总统计, 数值口径才好聚合("50万元"应输出500000)
    amount: Optional[float] = Field(default=None,
                                    description="合同金额, 数值口径单位元(50万元输出500000); 没提到给null")
    # 期限用str: 日期表述五花八门("2026年12月31日"/"验收后30日内"), 保留原文最稳
    due_date: Optional[str] = Field(default=None, description="履行期限, 保留原文表述; 没提到给null")
    # 关键条款: 违约金/保密/验收标准等法务关注的点(空列表=原文没提)
    key_terms: list[str] = Field(default_factory=list, description="关键条款清单(如违约金/保密/验收标准)")


class MinutesSchema(BaseModel):
    """会议纪要抽取Schema: 议题/决议/待办/参会人"""
    # 设计口径: 决议跟进展/待办追责任——待办自带责任人才追得动人
    # 主题: 可空——有的纪要开门见山没写主题
    topic: Optional[str] = Field(default=None, description="会议主题; 没提到给null")
    # 决议清单: 会议定下的事(空列表=没形成决议)
    decisions: list[str] = Field(default_factory=list, description="会议决议清单")
    # 待办条目自带负责人和期限(如"张三负责测试, 12月1日前")
    action_items: list[str] = Field(default_factory=list, description="待办事项清单, 每条含负责人与期限")
    attendees: list[str] = Field(default_factory=list, description="参会人姓名列表")  # 签到表口径, 空列表=没记


# 必抓字段: 这些字段缺失时结果降级处理(比如转人工补录), 而不是整条报废
CORE_FIELDS = ("name", "education")


def missing_fields(data: ResumeSchema) -> list[dict]:
    """
    缺失字段钩子: 缺失不等于错误, 是降级依据
    (实例化成功的对象也可能带着None字段--这是设计出来的宽容, 不是错误)
    """
    return [f for f in CORE_FIELDS if getattr(data, f) is None]


# Schema翻译器: get_format_instructions()产出一段含json字样的格式说明, 塞进system提示词
RESUME_PARSER = PydanticOutputParser(pydantic_object=ResumeSchema)


# ---------- 模板出入参 ----------

class TemplateCreate(BaseModel):
    """新建模板请求体(驼峰入参, populate_by_name双口径都收)"""
    model_config = {"populate_by_name": True}

    name: str = Field(min_length=1, max_length=64, description="模板名称")
    scene: str = Field(min_length=1, max_length=32, description="场景标识, 全库唯一")
    system_prompt: str = Field(alias="systemPrompt", min_length=1, description="场景提示词")
    schema_text: str = Field(alias="schemaJson", min_length=2, description="JSON Schema文本")
    example: str = Field(default="", description="few-shot示例")


class TemplateUpdate(BaseModel):
    """编辑模板请求体(全字段可选, 传了才改)"""
    model_config = {"populate_by_name": True}

    name: str | None = Field(default=None, min_length=1, max_length=64)
    scene: str | None = Field(default=None, min_length=1, max_length=32)
    system_prompt: str | None = Field(default=None, alias="systemPrompt", min_length=1)
    schema_text: str | None = Field(default=None, alias="schemaJson", min_length=2)
    example: str | None = None


class TemplateOut(BaseModel):
    """模板出参(驼峰)"""
    model_config = {"populate_by_name": True, "from_attributes": True}

    id: int
    name: str
    scene: str
    system_prompt: str = Field(alias="systemPrompt")
    schema_text: str = Field(alias="schemaJson")
    example: str
    version: int
    is_enabled: int = Field(alias="isEnabled")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")

    @field_serializer("created_at", "updated_at")
    def serialize_time(self, value: datetime | None):
        """时间格式化: 返回给前端时统一显示为 xxxx-xx-xx xx:xx:xx"""
        if value is None:
            return None
        return value.strftime("%Y-%m-%d %H:%M:%S")


class TrialBody(BaseModel):
    """试跑请求体(模板ID在路径上, 只传文本)"""
    text: str = Field(min_length=1, max_length=8000, description="待抽取文本")  # 上下限与阶段03提问同口径


class RunBody(BaseModel):
    """正式抽取请求体"""
    # 双口径开关: 前端传驼峰templateId, 后端代码里用蛇形template_id
    model_config = {"populate_by_name": True}

    template_id: int = Field(alias="templateId", gt=0, description="模板ID")  # 正式跑指定用哪个库模板
    text: str = Field(min_length=1, max_length=8000, description="待抽取文本")
