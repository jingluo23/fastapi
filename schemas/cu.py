"""
网页机器人(Computer Use)的数据契约
作用: 定义发起任务/审批的请求体, 以及任务/步骤/运行元信息的出参模型
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# Pydantic: 请求体/出参模型、字段校验与别名
from pydantic import BaseModel, ConfigDict, Field, field_validator


class StartCuTaskBody(BaseModel):
    """
    发起网页机器人任务的请求体
    """
    # 同时接受 snake_case 与前端驼峰两种入参
    model_config = {"populate_by_name": True}

    # 用户目标: 至少一个字, 最多1000字(太长会稀释提示词重点)
    goal: str = Field(min_length=1, max_length=1000, description="要让网页机器人完成的目标")
    # 起始地址: 可选; 不传时服务层用 settings.cu_target_url 兜底
    start_url: str | None = Field(default=None, max_length=500, alias="startUrl",
                                  description="起始页面地址(http/https)")

    @field_validator("goal")
    @classmethod
    def strip_goal(cls, value: str) -> str:
        """去掉首尾空白: 全是空格的目标没有执行意义, 提前拦下"""
        value = value.strip()
        if not value:
            raise ValueError("目标不能为空")
        return value

    @field_validator("start_url")
    @classmethod
    def check_url(cls, value: str | None) -> str | None:
        """
        只放行 http/https:
        浏览器最终由后端启动, 不能让 file:// 或 javascript: 这类地址借机读本机文件
        """
        if not value:
            return None
        value = value.strip()
        if not value.startswith(("http://", "https://")):
            raise ValueError("起始地址只支持 http:// 或 https://")
        return value


class ApproveCuBody(BaseModel):
    """
    危险动作审批请求体
    """
    # 同时接受 snake_case 与前端驼峰两种入参
    model_config = {"populate_by_name": True}

    # 审批结论: true放行执行 / false拒绝并结束任务
    approved: bool = Field(description="审批结论: true批准 / false拒绝")
    # 拒绝理由: 原样写进审批步骤, 方便回看当时为什么拒绝
    reason: str = Field(default="", max_length=500, description="审批理由(拒绝时建议填写)")


class CuTaskOut(BaseModel):
    """
    网页机器人任务出参
    """
    # 允许直接从ORM对象构建, 并按别名导出前端驼峰字段
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    # 任务ID
    id: int
    # 用户目标
    goal: str
    # 起始页面地址
    start_url: str = Field(alias="startUrl")
    # 任务状态
    status: str
    # 执行计划(生成前为空)
    plan: dict | None = None
    # 完成说明/拒绝说明
    result: str | None = None
    # 失败原因
    error_msg: str | None = Field(default=None, alias="errorMsg")
    # 全程token总账
    tokens: int = 0
    # 执行耗时(毫秒)
    elapsed_ms: int | None = Field(default=None, alias="elapsedMs")
    # 当前步骤序号
    current_step: int = Field(default=0, alias="currentStep")
    # 最近页面地址
    last_url: str | None = Field(default=None, alias="lastUrl")
    # 最新截图相对路径
    last_screenshot: str | None = Field(default=None, alias="lastScreenshot")
    # 续跑次数
    resume_count: int = Field(default=0, alias="resumeCount")
    # 创建时间
    create_at: datetime = Field(alias="createdAt")


class CuStepOut(BaseModel):
    """
    网页机器人步骤出参(时间线的一格)
    """
    # 允许直接从ORM对象构建, 并按别名导出前端驼峰字段
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    # 步骤ID
    id: int
    # 所属任务ID
    task_id: int = Field(alias="taskId")
    # 任务内顺序号
    seq: int
    # 第几轮
    round_no: int = Field(alias="roundNo")
    # 步骤类型
    kind: str
    # 步骤状态
    status: str
    # 时间线标题
    title: str
    # 结构化明细
    detail: dict | None = None
    # 动作类型
    action: str | None = None
    # 目标元素名称
    target_name: str | None = Field(default=None, alias="targetName")
    # 视觉中心点坐标
    target_x: int | None = Field(default=None, alias="targetX")
    target_y: int | None = Field(default=None, alias="targetY")
    # 脱敏输入文本(只有***或占位符)
    input_text: str | None = Field(default=None, alias="inputText")
    # 是否危险动作
    danger: bool = False
    # 主截图相对路径
    screenshot_path: str | None = Field(default=None, alias="screenshotPath")
    # 执行时页面地址/标题
    page_url: str | None = Field(default=None, alias="pageUrl")
    page_title: str | None = Field(default=None, alias="pageTitle")
    # 页面是否变化/差异比例
    changed: bool | None = None
    diff_ratio: float | None = Field(default=None, alias="diffRatio")
    # 动作耗时(毫秒)
    duration_ms: int | None = Field(default=None, alias="durationMs")
    # 步骤错误
    error_msg: str | None = Field(default=None, alias="errorMsg")
    # 创建时间
    create_at: datetime = Field(alias="createdAt")


class CuTaskDetailOut(BaseModel):
    """
    任务详情出参: 任务头 + 完整步骤时间线
    """
    # 任务头
    task: CuTaskOut
    # 步骤列表(按seq升序)
    steps: list[CuStepOut]


class CuMetaOut(BaseModel):
    """
    网页机器人运行元信息
    只回布尔/默认值, 绝不回真实演示账号密码
    """
    # 允许按字段名或别名构造, 服务层用字段名更直观
    model_config = ConfigDict(populate_by_name=True)

    # 演示账号是否已配置(前后端都用它决定是否提示用户)
    demo_credential_ready: bool = Field(alias="demoCredentialReady")
    # 默认起始地址(前端输入框预填)
    default_start_url: str = Field(alias="defaultStartUrl")
    # 固定视口尺寸
    viewport: dict
    # 单任务最大轮数
    max_steps: int = Field(alias="maxSteps")
    # 危险动作关键词(前端可展示策略说明)
    danger_keywords: list[str] = Field(alias="dangerKeywords")
