"""
图像资产服务
作用: 图片上传校验、缩略图生成、资产入库与列表查询
"""
import datetime
import time
import uuid
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from core import logger
from core.config import settings
from core.exception_handler import ServiceError
from db.session import SessionLocal
from models import ImageTask, ImageAsset
from services import image_gen
from services.image_gen import ImageGenError

# 支持上传的图片格式: Pillow 读出的 format -> 落盘扩展名
ALLOWED_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


def _asset_dir() -> tuple[Path, str]:
    """
    返回本月图片目录的绝对路径与相对路径
    相对路径存进数据库, 绝对路径用于落盘
    """
    # 按年月分目录: 202611
    month = datetime.now().strftime("%Y%m")
    # 数据库里存的相对路径: image/202611
    rel_dir = f"image/{month}"
    # 磁盘上的绝对目录: ./file/image/202611
    abs_dir = Path(settings.fast_image) / month
    # 目录不存在就创建, 重复创建不报错
    abs_dir.mkdir(parents=True, exist_ok=True)
    return abs_dir, rel_dir


def _make_thumb(img: Image.Image, thumb_path: Path) -> None:
    """
    生成缩略图
    最长边压到 image_thumb_size, 统一存 JPEG
    """
    # 复制一份, 不破坏原图对象
    thumb = img.copy()
    # thumbnail 会按比例缩放, 不会变形
    thumb.thumbnail((settings.image_thumb_size, settings.image_thumb_size))
    # 带透明通道的图先铺白底, 否则存 JPEG 会报错或变黑
    if thumb.mode in ("RGBA", "LA", "P"):
        rgba = thumb.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        thumb = background
    else:
        thumb = thumb.convert("RGB")
    # 质量 85: 列表页够用, 体积可控
    thumb.save(thumb_path, format="JPEG", quality=85)


def save_upload(db: Session, user_id: int, content: bytes) -> ImageAsset:
    """
    保存上传图片
    流程: 大小校验 -> 真伪校验 -> 落盘 -> 缩略图 -> 入库
    """
    # 1. 大小校验: 空文件与超过上限都拒绝
    if not content:
        raise ServiceError("上传文件为空")

    if len(content) > settings.image_max_size:
        raise ServiceError("图片不能超过10MB")

    # 2. 真伪校验: 按文件内容判断格式, 扩展名不作数
    try:
        with Image.open(BytesIO(content)) as probe:
            # Pillow 读出的真实格式
            img_format = (probe.format or "").upper()
            if img_format not in ALLOWED_FORMATS:
                raise ServiceError("只支持 JPG/PNG/WEBP 图片")
            # verify 会检查文件结构, 损坏的图片在这里被拦下
            probe.verify()
    except (UnidentifiedImageError, OSError, ValueError):
        raise ServiceError("文件不是有效图片")

    # verify 之后对象不能再用, 重新打开读宽高并生成缩略图
    with Image.open(BytesIO(content)) as img:
        # 原图宽高: 入库给前端展示
        width, height = img.size
        # 扩展名按真实格式来, 不按上传文件名
        ext = ALLOWED_FORMATS[img_format]
        # 本月目录
        abs_dir, rel_dir = _asset_dir()
        # 文件名用 UUID, 避免重名与中文路径问题
        stem = uuid.uuid4().hex
        file_name = f"{stem}.{ext}"
        thumb_name = f"{stem}_thumb.jpg"
        abs_path = abs_dir / file_name
        thumb_path = abs_dir / thumb_name
        # 原图落盘
        abs_path.write_bytes(content)
        # 缩略图落盘
        _make_thumb(img, thumb_path)

    # 3. 入库: file_path 相对 file 根目录, 前端拼 /media 访问
    asset = ImageAsset(
        user_id=user_id,
        asset_type="upload",
        file_path=f"{rel_dir}/{file_name}",
        thumb_path=f"{rel_dir}/{thumb_name}",
        format=ext,
        width=width,
        height=height,
        file_size=len(content),
    )

    db.add(asset)
    db.commit()
    db.refresh(asset)
    logger.info(f"图片上传成功: id={asset.id}, path={asset.file_path}")

    return asset


def list_assets(db: Session, user_id: int, page_num: int, page_size: int,
                asset_type: str | None = None) -> dict:
    """
    分页查询当前用户的图片资产
    最新的排最前
    """
    # 基础条件: 只看自己的资产
    conditions = [ImageAsset.user_id == user_id]
    # 类型筛选: upload / generated
    if asset_type:
        conditions.append(ImageAsset.asset_type == asset_type)

    # 总数
    total = db.scalar(select(func.count()).select_from(ImageAsset).where(*conditions)) or 0
    # 当前页: 按 id 倒序
    rows = db.scalars(
        select(ImageAsset)
        .where(*conditions)
        .order_by(ImageAsset.id.desc())
        .offset((page_num - 1) * page_size)
        .limit(page_size)
    ).all()

    return {"total": total, "rows": rows}


def create_generate_task(db: Session, user_id: int, prompt: str, params: dict) -> ImageTask:
    """
    创建文生图任务
    先落 pending, 后台线程再改成 running/done/failed
    """
    task = ImageTask(
        user_id=user_id,
        task_type="generate",
        status="pending",
        prompt=prompt,
        params=params,
        progress=0,
    )

    db.add(task)
    db.commit()
    db.refresh(task)
    logger.info(f"文生图任务已创建: id={task.id}")

    return task


def _download_image(url: str) -> bytes:
    """下载生成图: OSS 链接带过期时间, 必须马上取"""
    resp = httpx.get(url, timeout=60)
    if resp.status_code != 200:
        raise ImageGenError(f"下载生成图失败(HTTP {resp.status_code})", retryable=True)

    return resp.content


def run_generate(task_id: int, user_id: int) -> None:
    """
    后台执行文生图任务
    独立会话: 提交 -> 轮询 -> 下载 -> 缩略图 -> 入库 -> 更新任务
    """
    # 后台任务不能复用请求会话, 自己开一个
    db = SessionLocal()

    # 只处理属于该用户的任务
    task = db.scalar(
        select(ImageTask).where(ImageTask.id == task_id, ImageTask.user_id == user_id)
    )

    if task is None:
        db.close()
        return

    # 计时: 从进入后台开始
    started = time.perf_counter()
    try:
        # 1. 进入 running
        task.status = "running"
        task.progress = 10
        db.commit()

        # 2. 调百炼同步生成
        params = task.params or {}
        results = image_gen.generate(
            task.prompt,
            params.get("size", "1280*1280"),
            params.get("negative_prompt", ""),
            params.get("seed"),
        )

        # 3. 拿到结果, 进度推进
        task.progress = 70
        db.commit()

        # 4. 逐张下载并入库
        abs_dir, rel_dir = _asset_dir()
        local = []
        first_id = None
        for item in results:
            url = item.get("url")
            if not url:
                # 失败项没有 url, 跳过
                continue
            content = _download_image(url)
            with Image.open(BytesIO(content)) as img:
                width, height = img.size
                stem = uuid.uuid4().hex
                file_name = f"{stem}.png"
                thumb_name = f"{stem}_thumb.jpg"
                (abs_dir / file_name).write_bytes(content)
                _make_thumb(img, abs_dir / thumb_name)
            asset = ImageAsset(
                user_id=user_id,
                asset_type="generated",
                file_path=f"{rel_dir}/{file_name}",
                thumb_path=f"{rel_dir}/{thumb_name}",
                format="png",
                width=width,
                height=height,
                file_size=len(content),
                source_task_id=task.id,
            )

            db.add(asset)
            db.flush()

            first_id = first_id or asset.id
            local.append({
                "assetId": asset.id,
                "url": url,
                "origPrompt": item.get("orig_prompt"),
                "actualPrompt": item.get("actual_prompt"),
            })

        if not local:
            raise ImageGenError("生成结果下载失败")

        # 5. 任务收尾
        task.result = {"remote": results, "local": local}
        task.image_id = first_id
        task.status = "done"
        task.progress = 100
        task.elapsed_ms = round((time.perf_counter() - started) * 1000)

        db.commit()
        logger.info(f"文生图完成: task={task.id}, assets={len(local)}")
    except ImageGenError as e:
        # 业务失败: 审核/超时/服务错误
        task.status = "failed"
        task.error_msg = e.message
        task.elapsed_ms = round((time.perf_counter() - started) * 1000)

        db.commit()
        logger.warning(f"文生图失败: task={task.id}, {e.message}")
    except Exception as e:
        # 未预期异常: 回滚后重新取任务, 保证状态能落库
        db.rollback()

        task = db.get(ImageTask, task_id)
        if task is not None:
            task.status = "failed"
            task.error_msg = f"生成异常: {type(e).__name__}"
            task.elapsed_ms = round((time.perf_counter() - started) * 1000)
            db.commit()
        logger.exception(f"文生图异常: task={task_id}")
    finally:
        db.close()


def list_tasks(db: Session, user_id: int, page_num: int, page_size: int) -> dict:
    """分页查询当前用户的生成任务, 最新的排最前"""
    conditions = [ImageTask.user_id == user_id]
    total = db.scalar(select(func.count()).select_from(ImageTask).where(*conditions)) or 0
    rows = db.scalars(
        select(ImageTask)
        .where(*conditions)
        .order_by(ImageTask.id.desc())
        .offset((page_num - 1) * page_size)
        .limit(page_size)
    ).all()

    return {"total": total, "rows": rows}


def get_task(db: Session, user_id: int, task_id: int) -> ImageTask | None:
    """按ID查任务: 必须带 user_id, 防越权"""
    return db.scalar(
        select(ImageTask).where(ImageTask.id == task_id, ImageTask.user_id == user_id)
    )
