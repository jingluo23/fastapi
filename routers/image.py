"""
图像工坊路由
作用: 提供图片上传与图片资产列表接口
"""
from fastapi import Depends, BackgroundTasks, UploadFile, File, APIRouter
from sqlalchemy.orm import Session

from core.deps import get_current_user
from db.session import get_db
from schemas.common import ajax_error, ajax_success
from schemas.image import ImageTaskOut, GenerateImageBody, UnderstandImageBody, ImageAssetOut
from services import image_service, vl_service
from utils.page import start_page

# 图像工坊路由组: 统一前缀与登录校验
router = APIRouter(prefix="/api/image", dependencies=[Depends(get_current_user)])


@router.post("/upload", summary="上传图片")
async def upload(
        file: UploadFile = File(...),
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """
    上传一张图片
    校验格式与大小后入资产表, 返回资产信息
    """
    # 前端没选文件时 filename 为空
    if not file.filename:
        return ajax_error("请选择要上传的图片")
    # 一次性读完, 交给服务层校验
    content = await file.read()
    # 服务层负责真伪校验、落盘、缩略图与入库
    asset = image_service.save_upload(db, login_user["userId"], content)
    # 按别名导出前端驼峰字段
    return ajax_success(data=ImageAssetOut.model_validate(asset).model_dump(by_alias=True))


@router.get("/assets", summary="图片资产列表")
def list_assets(
        pageNum: int = 1,
        pageSize: int = 20,
        assetType: str | None = None,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """
    分页查询当前用户的图片资产
    assetType 可选: upload / generated
    """
    # 分页参数合理化
    page_num, page_size = start_page(pageNum, pageSize)
    # 服务层查询
    result = image_service.list_assets(db, login_user["userId"], page_num, page_size, assetType)
    # ORM 对象转出参
    rows = [ImageAssetOut.model_validate(row).model_dump(by_alias=True) for row in result["rows"]]

    return ajax_success(data={"total": result["total"], "rows": rows})


@router.post("/understand", summary="看图问答")
def understand(
        body: UnderstandImageBody,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """
    针对一张已上传的图片提问
    detail=low 省 token, detail=original 保留原图
    """
    # 服务层先校验资产归属, 再读文件调模型
    result = vl_service.analyze_asset(
        db, login_user["userId"], body.asset_id, body.question, body.detail
    )

    return ajax_success(data=result)


@router.post("/generate", summary="发起文生图")
def generate(
        body: GenerateImageBody,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """
    发起文生图任务
    先落 pending 返回任务ID, 生成与下载在后台执行
    """
    # 入参落成任务参数, 服务层不再碰请求体
    params = {
        "size": body.size,
        "negative_prompt": body.negative_prompt,
        "seed": body.seed,
    }
    task = image_service.create_generate_task(db, login_user["userId"], body.prompt, params)
    # 后台任务自己开会话, 上传请求会话在这里关闭
    background_tasks.add_task(image_service.run_generate, task.id, login_user["userId"])

    return ajax_success(data=ImageTaskOut.model_validate(task).model_dump(by_alias=True))


@router.get("/tasks", summary="生成任务列表")
def list_tasks(
        pageNum: int = 1,
        pageSize: int = 20,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """分页查询当前用户的生成任务"""
    page_num, page_size = start_page(pageNum, pageSize)
    result = image_service.list_tasks(db, login_user["userId"], page_num, page_size)
    rows = [ImageTaskOut.model_validate(row).model_dump(by_alias=True) for row in result["rows"]]

    return ajax_success(data={"total": result["total"], "rows": rows})


@router.get("/tasks/{task_id}", summary="生成任务详情")
def get_task(
        task_id: int,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """按ID查询生成任务, 只能查自己的"""
    task = image_service.get_task(db, login_user["userId"], task_id)
    if task is None:
        return ajax_error("任务不存在")

    return ajax_success(data=ImageTaskOut.model_validate(task).model_dump(by_alias=True))
