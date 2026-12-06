"""
网页机器人(Computer Use)路由
作用: 对外提供任务创建/列表/详情/审批/续跑/运行元信息六个接口
边界: 路由只管收参、校验归属和转发; 计划/浏览器/模型/落库全部在 service/runner 层
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from core.deps import get_current_user
from core.exception_handler import ServiceError
from db.session import get_db
from schemas.common import ajax_success
from schemas.cu import StartCuTaskBody, ApproveCuBody
from services import cu_service, cu_runner

# 网页机器人路由组: 统一前缀 /api/cu, 统一登录校验
router = APIRouter(prefix="/api/cu", dependencies=[Depends(get_current_user)])


@router.get("/meta", summary="网页机器人运行元信息")
def get_meta():
    """
    返回默认起始地址/视口/轮数/危险词以及演示账号是否就绪
    只回布尔和默认值, 绝不回 .env 里的真实账号密码
    """
    return ajax_success(data=cu_service.get_meta())


@router.post("/tasks", summary="发起网页机器人任务")
def create_task(
        body: StartCuTaskBody,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user),
):
    """
    建任务并立刻返回; 计划生成和浏览器执行在后台线程里做
    这样 HTTP 不会被大模型/浏览器拖住, 前端靠轮询看进度
    """
    user_id = login_user["userId"]
    task = cu_service.create_task(db, user_id, body.goal, body.start_url)
    try:
        started = cu_runner.start_task(task.id)
    except ServiceError as e:
        # 并发超限等业务错误: 任务先标失败, 列表里能看到原因, 不会悬着 pending
        cu_service.update_task(db, task, status="failed", error_msg=e.message)
        raise
    except Exception as e:
        cu_service.update_task(db, task, status="failed", error_msg=f"任务启动失败: {type(e).__name__}")
        raise ServiceError("任务启动失败, 请稍后重试")

    if not started:
        cu_service.update_task(db, task, status="failed", error_msg="任务已有执行线程")
        raise ServiceError("任务启动失败, 请稍后重试")

    # 返回任务头(此时可能还是 pending/running, 计划稍后由轮询带出)
    return ajax_success(data=cu_service.task_to_dict(task))


@router.get("/tasks", summary="网页机器人任务列表")
def list_tasks(
        pageNum: int = 1,
        pageSize: int = 20,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user),
):
    """
    分页查当前用户的任务, 最新在前
    列表只回任务头, 步骤时间线走详情接口, 避免列表响应过大
    """
    result = cu_service.list_tasks(db, login_user["userId"], pageNum, pageSize)
    rows = [cu_service.task_to_dict(row) for row in result["rows"]]

    return ajax_success(data={"total": result["total"], "rows": rows})


@router.get("/tasks/{task_id}", summary="网页机器人任务详情")
def get_task(
        task_id: int,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user),
):
    """
    任务头 + 完整步骤时间线; 只能查自己的任务
    """
    detail = cu_service.get_detail(db, login_user["userId"], task_id)
    if detail is None:
        raise ServiceError("任务不存在")

    return ajax_success(data=detail)


@router.post("/tasks/{task_id}/approve", summary="审批危险动作")
def approve_task(
        task_id: int,
        body: ApproveCuBody,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user),
):
    """
    批准/拒绝当前待审批动作
    有进程内闸门直接唤醒执行线程; 服务重启过则落库并启动续跑段补执行
    """
    task = cu_service.get_task(db, login_user["userId"], task_id)
    if task is None:
        raise ServiceError("任务不存在")

    mode = cu_runner.approve_task(task_id, body.approved, body.reason)

    return ajax_success(data={"mode": mode})


@router.post("/tasks/{task_id}/resume", summary="续跑任务")
def resume_task(
        task_id: int,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user),
):
    """
    从数据库里的 last_url + storage_state 接着跑失败/断线的任务
    等待审批的任务必须先走 approve/reject, 避免绕过审批直接执行危险动作
    """
    task = cu_service.get_task(db, login_user["userId"], task_id)
    if task is None:
        raise ServiceError("任务不存在")

    mode = cu_runner.resume_task(task_id)

    return ajax_success(data={"mode": mode})
