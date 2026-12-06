"""
视觉理解服务
作用: 把本地图片转成多模态消息, 调用 deepseek-flash 看图回答
"""
import base64
from io import BytesIO
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import logger
from core.config import settings
from core.exception_handler import ServiceError
from models import ImageAsset
from services import llm_client

# 预压缩阈值: 超过 1MB 先压缩, 控制 base64 体积与请求体大小
COMPRESS_THRESHOLD = 1024 * 1024

# 压缩最长边候选: 从大到小尝试
MAX_SIDES = (1600, 1280, 1024)

# 压缩质量候选
QUALITIES = (85, 75, 65)

# 视觉问答的系统提示词: 只根据可见内容回答, 不确定就说不确定
SYSTEM_PROMPT = (
    "你是图像理解助手。只根据图片中实际可见的内容回答；"
    "看不清或信息不足时直接说明不确定，不要编造。"
)

# 图片后缀 -> MIME: 拼 data URL 用
MIME_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def _compress_image(content: bytes) -> tuple[bytes, str]:
    """
    把大图压到 1MB 以内
    返回 (图片字节, MIME)
    """
    # 兜底值: 所有档位都压不下来时返回最后一档
    data = content
    try:
        with Image.open(BytesIO(content)) as img:
            # 带透明通道的图铺白底, 统一转 RGB
            if img.mode in ("RGBA", "LA", "P"):
                rgba = img.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.split()[-1])
                img = background
            else:
                img = img.convert("RGB")

            # 从大边长到小边长、从高质量到低质量逐个试
            for side in MAX_SIDES:
                for quality in QUALITIES:
                    candidate = img.copy()
                    candidate.thumbnail((side, side))
                    buf = BytesIO()
                    candidate.save(buf, format="JPEG", quality=quality)
                    data = buf.getvalue()
                    if len(data) <= COMPRESS_THRESHOLD:
                        return data, "image/jpeg"
    except OSError:
        raise ServiceError("图片无法读取")

    return data, "image/jpeg"


def _load_image(image_path: str, detail: str) -> tuple[str, dict]:
    """
    读取本地图片, 返回 data URL 与元信息
    image_path 是数据库里的相对路径, 例如 image/202611/xxx.png
    """
    # 相对路径拼成磁盘路径
    abs_path = Path(settings.fast_profile) / image_path
    if not abs_path.exists():
        raise ServiceError("图片不存在或已被删除")

    # 原始字节
    content = abs_path.read_bytes()
    # 按后缀给 MIME, 没有后缀时按 jpeg 处理
    mime = MIME_TYPES.get(abs_path.suffix.lower(), "image/jpeg")
    compressed = False

    # 超过 1MB 的图先压缩, 避免 base64 膨胀后请求体过大
    if len(content) > COMPRESS_THRESHOLD:
        content, mime = _compress_image(content)
        compressed = True

    # 转 base64 data URL
    b64 = base64.b64encode(content).decode("utf-8")
    data_url = f"data:{mime};base64,{b64}"
    # 元信息带回给调用方: 体积、格式、是否压缩、细节级别
    meta = {"bytes": len(content), "mime": mime, "compressed": compressed, "detail": detail}

    return data_url, meta


def analyze(image_path: str, question: str, detail: str = "low") -> dict:
    """
    对单张图片提问
    detail: low 先缩到 512x512 省 token; original 保留原图
    """
    # 细节级别只放行 low 与 original
    if detail not in ("low", "original"):
        raise ServiceError("detail 只支持 low 或 original")
    # 本地图片 -> data URL
    data_url, meta = _load_image(image_path, detail)
    # 多模态消息: 一个 text 块 + 一个 image_url 块
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": [
            {"type": "text", "text": question},
            {"type": "image_url", "image_url": {"url": data_url, "detail": detail}},
        ]},
    ]
    # 看图不需要深度思考, 关掉 thinking 降低耗时
    result = llm_client.chat(messages, temperature=0.2, max_tokens=1200, thinking=False)
    # 日志留痕: 体积、是否压缩、token
    logger.info(f"视觉问答完成: bytes={meta['bytes']}, compressed={meta['compressed']}, "
                f"tokens={result['usage']['total_tokens']}")
    return {
        "content": result["content"],
        "usage": result["usage"],
        "elapsedMs": result["elapsed_ms"],
        "image": meta,
    }


def analyze_asset(db: Session, user_id: int, asset_id: int, question: str,
                  detail: str = "low") -> dict:
    """
    按资产ID看图问答
    先校验资产归属, 再读文件
    """
    # 只允许看自己的图
    asset = db.scalar(
        select(ImageAsset).where(ImageAsset.id == asset_id, ImageAsset.user_id == user_id)
    )

    if asset is None:
        raise ServiceError("图片不存在或无权访问")

    # 复用单图问答
    result = analyze(asset.file_path, question, detail)
    # 把资产ID带回给前端
    result["assetId"] = asset.id

    return result
