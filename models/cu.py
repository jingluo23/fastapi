"""
网页机器人(Computer Use)模型 cu_task / cu_step
作用: 保存一次网页自动化任务与它执行过程中的每一个步骤
设计原因: 前端要能回放完整时间线, 所以任务头和步骤明细分两张表存, 避免一行越滚越大
"""
# 时间类型: 创建时间字段用
from datetime import datetime

# SQLAlchemy 字段类型与默认值函数
from sqlalchemy import BigInteger, Boolean, DateTime, Float, Integer, String, Text, func
# JSONB: 存计划与每一步的结构化明细(元素表/动作/差异)
from sqlalchemy.dialects.postgresql import JSONB
# ORM 字段声明工具
from sqlalchemy.orm import Mapped, mapped_column

# 共享的模型基类
from models.base import Base


class CuTask(Base):
    """
    网页机器人任务表
    一次"用户下达目标"对应一条记录, 状态机 pending -> running -> waiting_approval -> done/failed/rejected
    """
    # 对应的数据库表名
    __tablename__ = "cu_task"

    # 任务ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="任务ID")
    # 归属用户ID(逻辑外键 -> user.user_id): 所有查询都带它防越权
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True, comment="归属用户ID")
    # 用户目标: 原样保存, 计划/决策都以它为最终判断依据
    goal: Mapped[str] = mapped_column(Text, nullable=False, comment="用户目标")
    # 起始页面: 续跑时若 last_url 为空, 退回到这里重新打开
    start_url: Mapped[str] = mapped_column(String(500), nullable=False, comment="起始页面地址")
    # 任务状态: pending排队(含生成计划) / running执行中 / waiting_approval等审批 / done完成 / failed失败 / rejected拒绝
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending",
                                        comment="任务状态(pending/running/waiting_approval/done/failed/rejected)")
    # 执行计划: {"steps": [...], "successCriteria": "..."}, 计划模型生成后回填
    plan: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="执行计划")
    # 完成说明/拒绝说明: 最终给用户看的一句话结果
    result: Mapped[str | None] = mapped_column(Text, nullable=True, comment="完成说明/拒绝说明")
    # 失败原因: 后台线程捕获到的异常或模型/浏览器错误
    error_msg: Mapped[str | None] = mapped_column(Text, nullable=True, comment="失败原因")
    # 全程token总账: 计划+视觉+决策的用量累加, 续跑段也接着累加
    tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="全程token总账")
    # 执行耗时(毫秒): 只累计真正跑浏览器/模型的段, 不含人工审批干等的时间
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="执行耗时(毫秒)")
    # 当前步骤序号: 与 cu_step.seq 同步, 前端显示"第N步"和续跑时接着编号用
    current_step: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="当前步骤序号")
    # 最近页面地址: 续跑时恢复浏览器的落脚点
    last_url: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="最近页面地址")
    # 最新截图相对路径: 任务列表/详情顶部直接展示, 不用再翻最后一步
    last_screenshot: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="最新截图相对路径")
    # 续跑次数: 前端可以显示这是第几次接着跑
    resume_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="续跑次数")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )


class CuStep(Base):
    """
    网页机器人步骤表
    一轮循环会拆成 观察/决策/(审批)/执行 多条, 保证"每一次落库"可回放
    """
    # 对应的数据库表名
    __tablename__ = "cu_step"

    # 步骤ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="步骤ID")
    # 所属任务ID(逻辑外键 -> cu_task.id): 加索引, 详情页按任务抓步骤
    task_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True, comment="所属任务ID")
    # 任务内顺序号: 时间线严格按它升序, 不依赖时间戳(同一秒可能有多步)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, comment="任务内顺序号")
    # 第几轮: 计划为0, 每轮观察/决策/执行共用一个轮次号
    round_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="第几轮(计划为0)")
    # 步骤类型: plan/observe/decision/approval/action/resume/done/error
    kind: Mapped[str] = mapped_column(String(20), nullable=False, comment="步骤类型")
    # 步骤状态: success/pending/approved/rejected/failed/skipped
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="success", comment="步骤状态")
    # 时间线标题: 一句话说清这一步做了什么
    title: Mapped[str] = mapped_column(String(200), nullable=False, comment="时间线标题")
    # 结构化明细: 元素数组/动作快照/像素差异/模型用量等, 前端按 kind 渲染
    detail: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="结构化明细")
    # 动作类型: click/fill/wait/done/fail(观察/计划/审批步骤为空)
    action: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="动作类型")
    # 目标元素名称: 视觉模型给的名字, 审批卡与时间线展示用
    target_name: Mapped[str | None] = mapped_column(String(200), nullable=True, comment="目标元素名称")
    # 视觉中心点坐标: 执行层直接用它点击, 不信任决策模型自己编坐标
    target_x: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="视觉中心点X")
    target_y: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="视觉中心点Y")
    # 输入文本: 只允许 *** 或 $DEMO_* 占位符; 真实账号密码绝不进数据库
    input_text: Mapped[str | None] = mapped_column(Text, nullable=True, comment="脱敏输入文本")
    # 是否危险动作: 审批卡据此高亮, 也方便回看时统计
    danger: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否危险动作")
    # 主截图相对路径: 观察步骤放执行前截图, 动作步骤放执行后截图
    screenshot_path: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="主截图相对路径")
    # 执行时页面地址/标题: 用来判断是否跳转, 也帮助模型理解当前在哪
    page_url: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="执行时页面地址")
    page_title: Mapped[str | None] = mapped_column(String(300), nullable=True, comment="执行时页面标题")
    # 页面是否变化: 截图像素差异+URL/标题变化共同判断, 连续无变化会触发失败
    changed: Mapped[bool | None] = mapped_column(Boolean, nullable=True, comment="页面是否变化")
    # 像素差异比例: 0~1, 前端可以显示百分比, 也用于判断"几乎没动"
    diff_ratio: Mapped[float | None] = mapped_column(Float, nullable=True, comment="像素差异比例")
    # 动作耗时(毫秒): 从执行到截图验证完成
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="动作耗时(毫秒)")
    # 步骤错误: 该步失败时的原因, 不包含凭据
    error_msg: Mapped[str | None] = mapped_column(Text, nullable=True, comment="步骤错误")
    # 创建时间(数据库默认当前时间)
    create_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
