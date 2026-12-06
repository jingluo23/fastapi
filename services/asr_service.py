"""
ASR 转写服务
作用: 调用 DeepSeek 语音识别, 把归一化 WAV 转成文字, 并落 audio_task
"""
import time
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import logger
from core.config import settings
from core.exception_handler import ServiceError
from models import AudioTask, AudioAsset
from services import audio_utils

# DeepSeek 语音识别接口
ASR_URL = "https://api.deepseek.com/v1/tools/asr"
# 单文件上限: 8 MiB
MAX_BYTES = 8 * 1024 * 1024
# 单文件时长上限: 120 秒
MAX_DURATION_MS = 120 * 1000
# 请求超时(秒): 转写一般几秒, 留足余量
REQUEST_TIMEOUT = 120
# 这些状态码值得重试
RETRYABLE_STATUS = (429, 503, 504)


class AsrError(Exception):
    """
    ASR 异常
    message: 给人看的错误信息
    retryable: 是否值得重试
    """

    def __init__(self, message: str, retryable: bool = False):
        self.message = message
        self.retryable = retryable


def _api_key() -> str:
    """
    取 DeepSeek 密钥
    """
    if not settings.deepseek_api_key:
        raise AsrError("未配置 DEEPSEEK_API_KEY")

    return settings.deepseek_api_key


def _error_message(status: int) -> str:
    """
    HTTP 状态码 -> 人话
    """
    return {
        400: "音频格式不支持或缺少file字段",
        408: "音频上传超时",
        413: "音频超过8MB",
        429: "语音识别并发超限, 请稍后重试",
        503: "语音识别服务繁忙, 请稍后重试",
        504: "语音识别超时",
    }.get(status, f"语音识别失败(HTTP {status})")


def transcribe_wav_bytes(content: bytes, filename: str = "audio.wav") -> dict:
    """
    单片 WAV 转写
    校验大小/时长 -> multipart 调 DeepSeek -> 解析 text/duration_ms
    """
    # 1. 本地校验: 空文件 / 超过 8MB / 非 WAV / 超过 120 秒
    if not content:
        raise AsrError("音频文件为空")

    if len(content) > MAX_BYTES:
        raise AsrError("音频不能超过8MB")

    try:
        info = audio_utils.wav_info(content)
    except Exception:
        raise AsrError("音频无法读取")

    if info["duration_ms"] > MAX_DURATION_MS:
        raise AsrError("单片音频不能超过120秒")

    # 2. multipart 请求: 字段名必须是 file
    headers = {"Authorization": f"Bearer {_api_key()}"}
    files = {"file": (filename, content, "audio/wav")}
    try:
        resp = httpx.post(ASR_URL, headers=headers, files=files, timeout=REQUEST_TIMEOUT)
    except httpx.HTTPError as e:
        raise AsrError(f"语音识别请求失败: {type(e).__name__}", retryable=True)

    # 3. 错误分类
    if resp.status_code != 200:
        raise AsrError(_error_message(resp.status_code),
                       retryable=resp.status_code in RETRYABLE_STATUS)
    # 4. 解析结果
    try:
        data = resp.json()
    except ValueError:
        raise AsrError("语音识别返回不是JSON")

    text = data.get("text")
    if text is None:
        raise AsrError("语音识别没有返回text")

    return {
        "text": text.strip(),
        "durationMs": data.get("duration_ms"),
        "requestId": data.get("request_id"),
        "sampleRate": info["sample_rate"],
        "channels": info["channels"],
    }


def transcribe_asset(db: Session, user_id: int, asset_id: int) -> dict:
    """
    按资产ID转写
    建任务 -> 读 WAV -> 转写 -> 落结果
    """
    # 1. 只允许转写自己的音频
    asset = db.scalar(
        select(AudioAsset).where(AudioAsset.id == asset_id, AudioAsset.user_id == user_id)
    )

    if asset is None:
        raise ServiceError("音频不存在或无权访问")

    # 2. 先落 pending 任务, 历史里能看到本次转写
    task = AudioTask(user_id=user_id, task_type="asr", status="pending",
                     audio_id=asset.id, progress=0)
    db.add(task)
    db.commit()
    db.refresh(task)
    task_id = task.id

    # 3. 计时开始
    started = time.perf_counter()
    try:
        task.status = "running"
        task.progress = 10

        db.commit()

        # 4. 读归一化 WAV
        wav_path = Path(settings.fast_profile) / asset.wav_path
        if not wav_path.exists():
            raise AsrError("归一化WAV不存在")
        content = wav_path.read_bytes()

        # 5. 调 DeepSeek ASR
        result = transcribe_wav_bytes(content, wav_path.name)

        # 6. 落结果
        task.status = "done"
        task.progress = 100
        task.result = result
        task.elapsed_ms = round((time.perf_counter() - started) * 1000)

        db.commit()

        logger.info(f"ASR完成: task={task.id}, chars={len(result['text'])}")

        return {"taskId": task.id, **result}
    except AsrError as e:
        # 业务失败: 写失败原因, 不动资产
        task.status = "failed"
        task.error_msg = e.message
        task.elapsed_ms = round((time.perf_counter() - started) * 1000)
        db.commit()
        logger.warning(f"ASR失败: task={task.id}, {e.message}")

        raise ServiceError(e.message)
    except Exception as e:
        # 未预期异常: 回滚后重新取任务, 保证状态能落库
        db.rollback()

        task = db.get(AudioTask, task_id)
        if task is not None:
            task.status = "failed"
            task.error_msg = f"转写异常: {type(e).__name__}"
            task.elapsed_ms = round((time.perf_counter() - started) * 1000)
            db.commit()

        logger.exception(f"ASR异常: task={task_id}")

        raise ServiceError("语音识别失败")
