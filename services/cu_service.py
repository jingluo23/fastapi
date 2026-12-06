"""
网页机器人任务服务
作用: 负责任务头与步骤的落库、查询、审批状态更新和前端出参转换
为什么单独成模块: runner 只关心"跑", 数据库增删改查和状态机校验都收在这里
"""
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from core import logger
from core.config import settings
from core.exception_handler import ServiceError
from models import CuStep, CuTask
from schemas.cu import CuMetaOut, CuStepOut, CuTaskOut
from services import cu_model
from utils.page import start_page

# 任务状态机: 只允许这些值, 防止后台线程写进拼写错误的状态
TASK_STATUSES = ("pending", "running", "waiting_approval", "done", "failed", "rejected")

# 步骤状态: pending=等审批, approved/rejected=审批结果, failed=执行失败
STEP_STATUSES = ("success", "pending", "approved", "rejected", "failed", "skipped")

# 步骤类型: 与前端时间线渲染分支一一对应
STEP_KINDS = ("plan", "observe", "decision", "approval", "action", "resume", "done", "error")

# update_task 允许改的字段白名单: 不把 id/user_id/create_at 这类归属字段暴露给调用方
TASK_UPDATABLE_FIELDS = {
    "status", "plan", "result", "error_msg", "tokens", "elapsed_ms",
    "current_step", "last_url", "last_screenshot", "resume_count",
}


def _check_task_status(status: str) -> None:
    """状态机校验: 发现越界值立即停下, 不把脏状态写进数据库"""
    if status not in TASK_STATUSES:
        raise ServiceError(f"任务状态不合法: {status}")


def _check_step_fields(kind: str, status: str) -> None:
    """步骤类型/状态校验: 前端按 kind 渲染, 写错会导致时间线空白"""
    if kind not in STEP_KINDS:
        raise ServiceError(f"步骤类型不合法: {kind}")

    if status not in STEP_STATUSES:
        raise ServiceError(f"步骤状态不合法: {status}")


def create_task(db: Session, user_id: int, goal: str, start_url: str | None = None) -> CuTask:
    """
    建任务: 先落 pending, 计划由后台线程生成后再回填
    先返回任务再后台生成计划, 是为了不让 HTTP 请求干等大模型
    """
    goal = (goal or "").strip()
    if not goal:
        raise ServiceError("目标不能为空")

    url = (start_url or settings.cu_target_url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ServiceError("起始地址只支持 http:// 或 https://")

    task = CuTask(
        user_id=user_id,
        goal=goal,
        start_url=url,
        status="pending",
        tokens=0,
        current_step=0,
        resume_count=0,
    )

    db.add(task)
    db.commit()
    db.refresh(task)

    logger.info(f"网页机器人任务已创建: task={task.id}")

    return task


def get_task(db: Session, user_id: int, task_id: int) -> CuTask | None:
    """
    查单: id + user_id 双条件, 防越权
    """
    return db.scalar(
        select(CuTask).where(CuTask.id == task_id, CuTask.user_id == user_id)
    )


def list_tasks(db: Session, user_id: int, page_num: int, page_size: int) -> dict:
    """
    分页查任务: 最新的排最前, 前端左侧任务列表用
    """
    page_num, page_size = start_page(page_num, page_size)
    conditions = [CuTask.user_id == user_id]
    total = db.scalar(select(func.count()).select_from(CuTask).where(*conditions)) or 0

    rows = db.scalars(
        select(CuTask)
        .where(*conditions)
        .order_by(CuTask.id.desc())
        .offset((page_num - 1) * page_size)
        .limit(page_size)
    ).all()

    return {"total": total, "rows": rows}


def get_steps(db: Session, task_id: int) -> list[CuStep]:
    """按 seq 升序取任务的全部步骤: 时间线顺序不能依赖创建时间"""
    return list(db.scalars(
        select(CuStep).where(CuStep.task_id == task_id).order_by(CuStep.seq.asc())
    ).all())


def get_detail(db: Session, user_id: int, task_id: int) -> dict | None:
    """
    任务详情: 任务头 + 步骤时间线, 已转成前端驼峰字段
    """
    task = get_task(db, user_id, task_id)

    if task is None:
        return None

    return {
        "task": task_to_dict(task),
        "steps": [step_to_dict(step) for step in get_steps(db, task_id)],
    }


def task_to_dict(task: CuTask) -> dict:
    """ORM任务 -> 前端出参; 统一在这里转, 路由层就不用重复写映射"""
    return CuTaskOut.model_validate(task).model_dump(by_alias=True)


def step_to_dict(step: CuStep) -> dict:
    """ORM步骤 -> 前端出参"""
    return CuStepOut.model_validate(step).model_dump(by_alias=True)


def add_usage(task: CuTask, usage: dict | None) -> int:
    """
    把一次模型调用的 token 加到任务总账上
    只改内存对象, 由紧接着的 add_step/update_task 提交, 避免每调一次模型就多一次写库
    """
    tokens = int((usage or {}).get("total_tokens", 0) or 0)
    task.tokens = (task.tokens or 0) + tokens

    return tokens


def add_step(db: Session, task: CuTask, round_no: int, kind: str, title: str,
             status: str = "success", detail: dict | None = None,
             action: str | None = None, target_name: str | None = None,
             target_x: int | None = None, target_y: int | None = None,
             input_text: str | None = None, danger: bool = False,
             screenshot_path: str | None = None, page_url: str | None = None,
             page_title: str | None = None, changed: bool | None = None,
             diff_ratio: float | None = None, duration_ms: int | None = None,
             error_msg: str | None = None, task_status: str | None = None) -> CuStep:
    """
    落一条步骤
    为什么 seq 从数据库最大值算: 续跑/审批回退时 task 对象可能不是最新, 用库里的序号才不会重复
    task_status 允许把任务状态和步骤放在同一次 commit, 前端不会看到"状态已变但步骤还没到"的中间态
    """
    _check_step_fields(kind, status)
    if task_status is not None:
        _check_task_status(task_status)

    next_seq = int(db.scalar(
        select(func.max(CuStep.seq)).where(CuStep.task_id == task.id)
    ) or 0) + 1

    step = CuStep(
        task_id=task.id,
        seq=next_seq,
        round_no=round_no,
        kind=kind,
        status=status,
        title=(title or kind)[:200],
        detail=detail,
        action=action,
        # 字符串字段按列宽截断: 页面标题/URL 来自浏览器, 长度不可控, 不能让写库直接报错
        target_name=(target_name or "")[:200] or None,
        target_x=target_x,
        target_y=target_y,
        input_text=input_text,
        danger=bool(danger),
        screenshot_path=(screenshot_path or "")[:500] or None,
        page_url=(page_url or "")[:500] or None,
        page_title=(page_title or "")[:300] or None,
        changed=changed,
        diff_ratio=diff_ratio,
        duration_ms=duration_ms,
        error_msg=error_msg,
    )

    db.add(step)

    # 任务头同步最新进度: 列表页/续跑都靠这几个字段
    task.current_step = next_seq

    if screenshot_path:
        task.last_screenshot = screenshot_path

    if page_url:
        task.last_url = page_url

    if task_status is not None:
        task.status = task_status

    db.commit()
    db.refresh(step)
    logger.info(f"网页机器人步骤已落库: task={task.id}, seq={next_seq}, kind={kind}, status={status}")

    return step


def update_task(db: Session, task: CuTask, **fields) -> CuTask:
    """
    更新任务头(状态/计划/结果/账单等)
    白名单限制 + 状态校验: 后台线程手滑写错字段时立刻暴露, 而不是悄悄改坏归属
    """
    unknown = set(fields) - TASK_UPDATABLE_FIELDS
    if unknown:
        raise ServiceError(f"不允许更新任务字段: {','.join(sorted(unknown))}")

    if "status" in fields:
        _check_task_status(fields["status"])

    for key, value in fields.items():
        setattr(task, key, value)

    db.commit()
    db.refresh(task)

    return task


def latest_round(db: Session, task_id: int) -> int:
    """取当前最大轮次: 续跑时接着编号, 时间线不断档"""
    return int(db.scalar(
        select(func.max(CuStep.round_no)).where(CuStep.task_id == task_id)
    ) or 0)


def pending_approval(db: Session, task_id: int) -> CuStep | None:
    """取最新一张未签字的审批单: 审批接口/续跑前检查用"""
    return db.scalar(
        select(CuStep)
        .where(CuStep.task_id == task_id, CuStep.kind == "approval", CuStep.status == "pending")
        .order_by(CuStep.seq.desc())
        .limit(1)
    )


def approved_unexecuted(db: Session, task_id: int) -> CuStep | None:
    """
    取"已批准但还没执行"的审批单
    进程重启后审批 Event 丢了, 续跑段靠它先把人批准的那一下补执行, 不能装作没批准过
    """
    rows = db.scalars(
        select(CuStep)
        .where(CuStep.task_id == task_id, CuStep.kind == "approval", CuStep.status == "approved")
        .order_by(CuStep.seq.desc())
    ).all()

    for row in rows:
        if not (row.detail or {}).get("executed"):
            return row

    return None


def mark_approval(db: Session, task: CuTask, step: CuStep, status: str, reason: str = "",
                  executed: bool | None = None, task_status: str | None = None) -> CuStep:
    """
    给审批单盖章
    detail 整体赋新 dict: JSONB 原地修改不一定被 SQLAlchemy 检测到, 重新赋值才可靠
    """
    if status not in ("approved", "rejected", "failed"):
        raise ServiceError(f"审批状态不合法: {status}")

    if task_status is not None:
        _check_task_status(task_status)

    detail = dict(step.detail or {})
    detail["decision"] = status
    detail["decisionReason"] = (reason or "")[:500]

    if executed is not None:
        detail["executed"] = bool(executed)
    step.status = status
    step.detail = detail

    if task_status is not None:
        task.status = task_status

    db.commit()
    db.refresh(step)
    logger.info(f"网页机器人审批已更新: task={task.id}, seq={step.seq}, status={status}")

    return step


def mark_approval_executed(db: Session, step: CuStep) -> CuStep:
    """动作真正执行完后做标记: 续跑段据此知道这张批文已经兑现过"""
    detail = dict(step.detail or {})
    detail["executed"] = True
    step.detail = detail

    db.commit()
    db.refresh(step)

    return step


def get_meta() -> dict:
    """
    运行元信息: 前端用它预填起始地址、显示凭据是否就绪
    只回布尔与危险词清单, 绝不回 .env 里的账号密码
    """
    meta = CuMetaOut(
        demo_credential_ready=cu_model.credential_ready(),
        default_start_url=settings.cu_target_url,
        viewport={"width": settings.cu_viewport_width, "height": settings.cu_viewport_height},
        max_steps=settings.cu_max_steps,
        danger_keywords=list(cu_model.DANGER_KEYWORDS),
    )

    return meta.model_dump(by_alias=True)
