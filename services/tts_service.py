"""
TTS 合成服务
作用: 调用 DeepSeek 语音合成, 把文本转成 WAV, 支持长文分段拼接
"""
import datetime
import json
import re
import time
import uuid
import wave
from io import BytesIO
from pathlib import Path

import httpx
from fastapi import websockets
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import logger
from core.config import settings
from core.exception_handler import ServiceError
from db.session import SessionLocal
from models import AudioTask, AudioAsset

# DeepSeek 语音合成接口
TTS_URL = "https://api.deepseek.com/v1/tools/tts"

# 两个音色: stella 女声 / tide 男声
VOICES = ("stella", "tide")

# 单次上限: 10,000 计费字符(汉字算2)
MAX_BILLING_CHARS = 10000

# 分段上限: 4,500 汉字 = 9,000 计费字符, 留 1,000 余量
SEGMENT_BILLING_CHARS = 9000

# PCM 参数: 24kHz / 16位 / 单声道
PCM_RATE = 24000

PCM_SAMPLE_WIDTH = 2

PCM_CHANNELS = 1

# 请求超时(秒): 长文合成可能较慢
REQUEST_TIMEOUT = 300

# 值得重试的状态码
RETRYABLE_STATUS = (429, 503, 504)


class TtsError(Exception):
    """
    TTS 异常
    message: 给人看的错误信息
    retryable: 是否值得重试
    """

    def __init__(self, message: str, retryable: bool = False):
        self.message = message
        self.retryable = retryable


def _api_key() -> str:
    """取 DeepSeek 密钥"""
    if not settings.deepseek_api_key:
        raise TtsError("未配置 DEEPSEEK_API_KEY")

    return settings.deepseek_api_key


def _billing_len(text: str) -> int:
    """
    计费字符数: 汉字算2, 字母/数字/空格/标点算1
    """
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def _error_message(status: int) -> str:
    """HTTP 状态码 -> 人话"""
    return {
        400: "文本为空或未通过内容审核",
        429: "语音合成并发超限, 请稍后重试",
        503: "语音合成服务繁忙, 请稍后重试",
        504: "语音合成超时",
    }.get(status, f"语音合成失败(HTTP {status})")


def _validate(text: str, voice_id: str) -> None:
    """本地校验: 文本与音色"""
    if not text or not text.strip():
        raise TtsError("合成文本不能为空")

    if voice_id not in VOICES:
        raise TtsError("音色只支持 stella 或 tide")

    if _billing_len(text) > MAX_BILLING_CHARS:
        raise TtsError("单次合成不能超过10,000计费字符(约5,000汉字)")


def split_text(text: str, max_billing: int = SEGMENT_BILLING_CHARS) -> list[str]:
    """
    长文分段
    先按句子/段落切, 单句仍超限时按字符硬切; 返回每段文本
    """
    # 在句号/问号/叹号/分号/换行之后切开, 保留标点
    parts = re.split(r"(?<=[。！？!?；;\n])", text)
    segments = []
    current = ""
    for part in parts:
        if not part:
            continue

        # 当前段再加这一句还不超限, 就继续攒
        if _billing_len(current + part) <= max_billing:
            current += part
            continue

        # 超限: 先把当前段收走
        if current:
            segments.append(current)
            current = ""

        # 这一句本身不超限, 作为新段开头
        if _billing_len(part) <= max_billing:
            current = part
            continue

        # 单句超限: 按字符硬切
        buf = ""
        for ch in part:
            if _billing_len(buf + ch) > max_billing:
                segments.append(buf)
                buf = ""
            buf += ch
        current = buf

    if current:
        segments.append(current)

    return segments or [text]


def _write_wav(pcm: bytes) -> bytes:
    """裸 PCM -> 24k 单声道 16 位 WAV"""
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(PCM_CHANNELS)
        w.setsampwidth(PCM_SAMPLE_WIDTH)
        w.setframerate(PCM_RATE)
        w.writeframes(pcm)

    return buf.getvalue()


def _synthesize_segment(text: str, voice_id: str) -> bytes:
    """
    单片合成
    统一请求 pcm, 返回裸 PCM, 最后只补一次 WAV 头
    """
    headers = {
        "Authorization": f"Bearer {_api_key()}",
        "Content-Type": "application/json",
    }
    payload = {
        "text": text,
        "voice_id": voice_id,
        "format": "pcm",
        "filter_markdown": True,
    }

    try:
        resp = httpx.post(TTS_URL, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
    except httpx.HTTPError as e:
        raise TtsError(f"语音合成请求失败: {type(e).__name__}", retryable=True)
    if resp.status_code != 200:
        raise TtsError(_error_message(resp.status_code),
                       retryable=resp.status_code in RETRYABLE_STATUS)

    if not resp.content:
        raise TtsError("语音合成返回空音频")

    return resp.content


def synthesize_text(text: str, voice_id: str = "stella",
                    max_billing: int = SEGMENT_BILLING_CHARS) -> tuple[bytes, dict]:
    """
    文本 -> WAV
    长文分段合成, PCM 拼接后只写一个 WAV 头
    """
    _validate(text, voice_id)
    # 按段切分: 短文本就是一段
    segments = split_text(text, max_billing)
    pcm = bytearray()
    for index, segment in enumerate(segments, 1):
        logger.info(f"TTS分段 {index}/{len(segments)}: {_billing_len(segment)} 计费字符")
        pcm.extend(_synthesize_segment(segment, voice_id))

    if not pcm:
        raise TtsError("语音合成没有返回音频")

    wav_bytes = _write_wav(bytes(pcm))
    duration_ms = round(len(pcm) / (PCM_RATE * PCM_SAMPLE_WIDTH) * 1000)
    meta = {
        "voiceId": voice_id,
        "segments": len(segments),
        "chars": len(text),
        "billingChars": _billing_len(text),
        "durationMs": duration_ms,
    }
    
    return wav_bytes, meta


def _asset_dir() -> tuple[Path, str]:
    """本月音频目录: 绝对路径 + 相对路径"""
    month = datetime.now().strftime("%Y%m")
    rel_dir = f"audio/{month}"
    abs_dir = Path(settings.fast_audio) / month
    abs_dir.mkdir(parents=True, exist_ok=True)

    return abs_dir, rel_dir


def create_tts_task(db: Session, user_id: int, text: str, voice_id: str = "stella") -> AudioTask:
    """
    创建合成任务
    先校验文本与音色, 再落 pending
    """
    _validate(text, voice_id)
    task = AudioTask(
        user_id=user_id,
        task_type="tts",
        status="pending",
        input_text=text,
        params={"voiceId": voice_id},
        progress=0,
    )

    db.add(task)
    db.commit()
    db.refresh(task)

    logger.info(f"TTS任务已创建: id={task.id}, voice={voice_id}, billing={_billing_len(text)}")

    return task


def run_tts_task(task_id: int, user_id: int) -> None:
    """
    后台执行合成任务
    合成 -> WAV 落盘 -> 建资产 -> 更新任务
    """
    db = SessionLocal()
    task = db.scalar(
        select(AudioTask).where(AudioTask.id == task_id, AudioTask.user_id == user_id)
    )

    if task is None:
        db.close()
        return

    started = time.perf_counter()
    try:
        # 1. 进入 running
        task.status = "running"
        task.progress = 10
        db.commit()

        # 2. 取参数并合成
        params = task.params or {}
        voice_id = params.get("voiceId", "stella")
        wav_bytes, meta = synthesize_text(task.input_text or "", voice_id)

        # 3. 落盘
        abs_dir, rel_dir = _asset_dir()
        file_name = f"{uuid.uuid4().hex}.wav"
        (abs_dir / file_name).write_bytes(wav_bytes)
        rel_path = f"{rel_dir}/{file_name}"

        # 4. 建资产: 合成音频的 original 与 wav 指向同一个文件
        asset = AudioAsset(
            user_id=user_id,
            asset_type="generated",
            original_path=rel_path,
            wav_path=rel_path,
            format="wav",
            duration_ms=meta["durationMs"],
            file_size=len(wav_bytes),
            source_task_id=task.id,
        )

        db.add(asset)
        db.flush()

        # 5. 任务收尾
        task.audio_out_id = asset.id
        task.result = {"text": task.input_text, **meta}
        task.status = "done"
        task.progress = 100
        task.elapsed_ms = round((time.perf_counter() - started) * 1000)

        db.commit()
        logger.info(f"TTS完成: task={task.id}, audio={asset.id}, duration={meta['durationMs']}ms")
    except (TtsError, ServiceError) as e:
        task.status = "failed"
        task.error_msg = getattr(e, "message", str(e))
        task.elapsed_ms = round((time.perf_counter() - started) * 1000)

        db.commit()
        logger.warning(f"TTS失败: task={task.id}, {task.error_msg}")
    except Exception as e:
        db.rollback()

        task = db.get(AudioTask, task_id)
        if task is not None:
            task.status = "failed"
            task.error_msg = f"合成异常: {type(e).__name__}"
            task.elapsed_ms = round((time.perf_counter() - started) * 1000)
            db.commit()
        logger.exception(f"TTS异常: task={task_id}")
    finally:
        db.close()


async def stream_pcm(text: str, voice_id: str = "stella"):
    """
    流式合成: 连 DeepSeek WebSocket, 边发文本边产出 PCM 帧
    鉴权走 Authorization 请求头; 音频是 24k 单声道 16 位裸流
    """
    _validate(text, voice_id)
    url = f"wss://api.deepseek.com/v1/tools/tts?voice_id={voice_id}&format=pcm"
    headers = {"Authorization": f"Bearer {_api_key()}"}
    try:
        async with websockets.connect(url, additional_headers=headers, max_size=None) as ws:
            # 文本分段发送: 每 200 字一段, 最后发 finish_text
            for start in range(0, len(text), 200):
                await ws.send(json.dumps({"event": "text", "text": text[start:start + 200]},
                                         ensure_ascii=False))
            await ws.send(json.dumps({"event": "finish_text"}))
            # 二进制帧就是 PCM, 文本帧是结束/错误事件
            async for message in ws:
                if isinstance(message, bytes):
                    yield message
                    continue
                data = json.loads(message)
                if data.get("event") == "finish":
                    if data.get("code") != "success":
                        raise TtsError(f"流式合成失败: {data.get('code')}")
                    break
    except TtsError:
        raise
    except Exception as e:
        raise TtsError(f"流式合成连接失败: {type(e).__name__}", retryable=True)
