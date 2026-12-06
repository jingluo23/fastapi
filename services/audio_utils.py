"""
音频工具
作用: PyAV 解码任意常见格式 -> 16k 单声道 16 位 WAV; 标准库 wave 切片
"""
import wave
from io import BytesIO
from pathlib import Path

import av
from av.audio.resampler import AudioResampler

from core.exception_handler import ServiceError

# 目标参数: DeepSeek ASR 要求 16 位 PCM WAV, 统一 16k 单声道
TARGET_RATE = 16000

TARGET_CHANNELS = 1

TARGET_SAMPLE_WIDTH = 2

# 切片时长: 110 秒, 留 10 秒余量给 ASR 的 120 秒上限
CHUNK_SECONDS = 110

# 支持的上传格式: 扩展名 -> 格式名
SUPPORTED_FORMATS = {
    ".mp3": "mp3", ".m4a": "m4a", ".wav": "wav",
    ".ogg": "ogg", ".flac": "flac", ".aac": "aac",
}


def format_from_filename(filename: str) -> str:
    """
    按扩展名判断原始格式
    """
    suffix = Path(filename or "").suffix.lower()
    fmt = SUPPORTED_FORMATS.get(suffix)
    if fmt is None:
        raise ServiceError("只支持 mp3/m4a/wav/ogg/flac/aac 音频")

    return fmt


def _write_wav(pcm: bytes) -> bytes:
    """
    裸 PCM -> WAV 字节
    """
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(TARGET_CHANNELS)
        w.setsampwidth(TARGET_SAMPLE_WIDTH)
        w.setframerate(TARGET_RATE)
        w.writeframes(pcm)

    return buf.getvalue()


def normalize_to_wav(content: bytes, filename: str) -> tuple[bytes, dict]:
    """
    任意常见音频 -> 16k 单声道 16 位 WAV
    返回 (wav字节, 元信息)
    """
    # 空文件直接拒绝
    if not content:
        raise ServiceError("音频文件为空")

    # 先按扩展名判断格式
    fmt = format_from_filename(filename)

    # 解码容器: 失败统一翻译成人话
    try:
        container = av.open(BytesIO(content))
    except Exception:
        raise ServiceError("音频无法解码")

    # 没有音频轨道: 典型是视频文件或损坏文件
    if not container.streams.audio:
        container.close()
        raise ServiceError("文件里没有音频轨道")

    stream = container.streams.audio[0]
    # 重采样: s16 / mono / 16000
    resampler = AudioResampler(format="s16", layout="mono", rate=TARGET_RATE)
    pcm = bytearray()
    try:
        # 逐帧解码并重采样
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                pcm.extend(bytes(out.planes[0]))
        # 冲刷重采样器里剩下的帧
        for out in resampler.resample(None):
            pcm.extend(bytes(out.planes[0]))
    except ServiceError:
        raise
    except Exception:
        raise ServiceError("音频无法解码")
    finally:
        container.close()

    # 空音频: 解码成功但一帧都没有
    if not pcm:
        raise ServiceError("音频解码后没有数据")

    # 写标准 WAV
    wav_bytes = _write_wav(bytes(pcm))
    # 时长 = 字节数 / (采样率 * 每个采样字节数)
    duration_ms = round(len(pcm) / (TARGET_RATE * TARGET_SAMPLE_WIDTH) * 1000)
    meta = {
        "format": fmt,
        "duration_ms": duration_ms,
        "sample_rate": TARGET_RATE,
        "channels": TARGET_CHANNELS,
        "sample_width": TARGET_SAMPLE_WIDTH,
        "original_bytes": len(content),
        "wav_bytes": len(wav_bytes),
    }

    return wav_bytes, meta


def wav_info(wav_bytes: bytes) -> dict:
    """
    读 WAV 头: 采样率/声道/位深/帧数/时长
    """
    with wave.open(BytesIO(wav_bytes), "rb") as r:
        rate = r.getframerate()
        frames = r.getnframes()

        return {
            "sample_rate": rate,
            "channels": r.getnchannels(),
            "sample_width": r.getsampwidth(),
            "frames": frames,
            "duration_ms": round(frames / rate * 1000) if rate else 0,
        }


def slice_wav(wav_bytes: bytes, chunk_seconds: int = CHUNK_SECONDS) -> list[bytes]:
    """
    按固定时长切片
    每片仍是完整 WAV, 单片不超过 110 秒
    """
    with wave.open(BytesIO(wav_bytes), "rb") as r:
        params = r.getparams()
        frames = r.readframes(r.getnframes())
    # 一帧占多少字节: 声道数 * 每个采样字节数
    frame_bytes = params.nchannels * params.sampwidth
    # 每片多少帧, 再换算成字节
    chunk_frames = chunk_seconds * params.framerate
    chunk_size = chunk_frames * frame_bytes
    chunks = []
    for start in range(0, len(frames), chunk_size):
        part = frames[start:start + chunk_size]
        buf = BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(params.nchannels)
            w.setsampwidth(params.sampwidth)
            w.setframerate(params.framerate)
            w.writeframes(part)
        chunks.append(buf.getvalue())

    if not chunks:
        raise ServiceError("音频切片失败")

    return chunks
