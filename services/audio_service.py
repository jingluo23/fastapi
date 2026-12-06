"""
音频资产服务
作用: 音频上传归一化、资产入库与列表查询
"""
import datetime
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from core import logger
from core.config import settings
from core.exception_handler import ServiceError
from db.session import SessionLocal
from models import AudioTask, AudioAsset
from services import llm_client, asr_service, audio_utils

# 会议纪要系统提示词: 只依据文稿, 固定五节
MINUTES_SYSTEM_PROMPT = (
    "你是会议纪要助手。根据转写文稿整理纪要, 只依据文稿, 不编造。\n"
    "输出 Markdown, 固定五节:\n"
    "# 会议纪要\n"
    "## 一、会议主题\n## 二、核心结论\n## 三、讨论要点\n## 四、待办事项\n## 五、风险与待确认\n"
    "信息缺失写“文稿未提及”; 待办没有负责人或时间就写“待确认”。"
)

# 文稿截断长度: 控制提示词长度
MAX_MINUTES_CHARS = 12000


def _asset_dir() -> tuple[Path, str]:
    """
    返回本月音频目录的绝对路径与相对路径
    """
    # 按年月分目录: 202611
    month = datetime.now().strftime("%Y%m")
    # 数据库里存的相对路径: audio/202611
    rel_dir = f"audio/{month}"
    # 磁盘上的绝对目录: ./file/audio/202611
    abs_dir = Path(settings.fast_audio) / month
    # 目录不存在就创建
    abs_dir.mkdir(parents=True, exist_ok=True)

    return abs_dir, rel_dir


def save_upload(db: Session, user_id: int, content: bytes, filename: str) -> AudioAsset:
    """
    保存上传音频
    流程: 归一化 -> 原始文件与 WAV 双份落盘 -> 入库
    """
    # 1. 归一化: 任意格式 -> 16k 单声道 16 位 WAV
    wav_bytes, meta = audio_utils.normalize_to_wav(content, filename)

    # 2. 落盘: 原始文件按真实格式留档, 归一化文件单独一份
    abs_dir, rel_dir = _asset_dir()
    stem = uuid.uuid4().hex
    ext = meta["format"]
    original_name = f"{stem}.{ext}"
    wav_name = f"{stem}.wav"
    (abs_dir / original_name).write_bytes(content)
    (abs_dir / wav_name).write_bytes(wav_bytes)

    # 3. 入库: 两个相对路径都存, 前端播放用 original, ASR 用 wav
    asset = AudioAsset(
        user_id=user_id,
        asset_type="upload",
        original_path=f"{rel_dir}/{original_name}",
        wav_path=f"{rel_dir}/{wav_name}",
        format=ext,
        duration_ms=meta["duration_ms"],
        file_size=len(content),
    )

    db.add(asset)
    db.commit()
    db.refresh(asset)

    logger.info(f"音频上传成功: id={asset.id}, wav={asset.wav_path}, duration={asset.duration_ms}ms")

    return asset


def list_assets(db: Session, user_id: int, page_num: int, page_size: int,
                asset_type: str | None = None) -> dict:
    """
    分页查询当前用户的音频资产, 最新的排最前
    """
    conditions = [AudioAsset.user_id == user_id]

    if asset_type:
        conditions.append(AudioAsset.asset_type == asset_type)

    total = db.scalar(select(func.count()).select_from(AudioAsset).where(*conditions)) or 0

    rows = db.scalars(
        select(AudioAsset)
        .where(*conditions)
        .order_by(AudioAsset.id.desc())
        .offset((page_num - 1) * page_size)
        .limit(page_size)
    ).all()

    return {"total": total, "rows": rows}


def get_asset(db: Session, user_id: int, asset_id: int) -> AudioAsset | None:
    """
    按ID查音频资产: 必须带 user_id, 防越权
    """
    return db.scalar(
        select(AudioAsset).where(AudioAsset.id == asset_id, AudioAsset.user_id == user_id)
    )


def create_asr_task(db: Session, user_id: int, asset_id: int) -> AudioTask:
    """
    创建转写任务
    先落 pending, 后台线程再改成 running/done/failed
    """
    # 校验资产归属
    asset = get_asset(db, user_id, asset_id)
    if asset is None:
        raise ServiceError("音频不存在或无权访问")

    task = AudioTask(
        user_id=user_id,
        task_type="asr",
        status="pending",
        audio_id=asset.id,
        progress=0,
    )

    db.add(task)
    db.commit()
    db.refresh(task)
    logger.info(f"ASR任务已创建: id={task.id}, audio={asset.id}")

    return task


def run_asr_task(task_id: int, user_id: int, max_workers: int = 3) -> None:
    """
    后台执行长音频转写
    切片 -> 并发转写(默认3片) -> 按片偏移合并 -> 更新任务进度与结果
    """
    # 后台任务不能复用请求会话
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
        task.progress = 5
        db.commit()

        # 2. 取资产与归一化 WAV
        asset = db.get(AudioAsset, task.audio_id) if task.audio_id else None
        if asset is None or asset.user_id != user_id:
            raise ServiceError("音频不存在或无权访问")

        wav_path = Path(settings.fast_profile) / asset.wav_path
        if not wav_path.exists():
            raise ServiceError("归一化WAV不存在")

        # 3. 按 110 秒切片
        chunks = audio_utils.slice_wav(wav_path.read_bytes())
        total = len(chunks)
        task.result = {"chunkCount": total, "segments": []}
        db.commit()

        # 4. 单片转写: 返回片序号/该片时长/文本
        def work(index: int, chunk: bytes):
            info = audio_utils.wav_info(chunk)
            result = asr_service.transcribe_wav_bytes(
                chunk, f"{wav_path.stem}_{index:03d}.wav"
            )
            return index, info["duration_ms"], result["text"]

        # 5. 并发跑, 每完成一片更新一次进度
        results = []
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(work, i, chunk) for i, chunk in enumerate(chunks)]
            for future in as_completed(futures):
                results.append(future.result())
                task.progress = 10 + int(80 * len(results) / total)
                db.commit()

        # 6. 按片序号排序, 用每片时长累加偏移
        results.sort(key=lambda item: item[0])
        segments = []
        offset = 0
        for index, duration_ms, text in results:
            segments.append({
                "index": index,
                "startMs": offset,
                "endMs": offset + duration_ms,
                "text": text,
            })
            offset += duration_ms
        full_text = "\n".join(seg["text"] for seg in segments if seg["text"])

        # 7. 任务收尾
        task.result = {"text": full_text, "segments": segments, "chunkCount": total}
        task.status = "done"
        task.progress = 100
        task.elapsed_ms = round((time.perf_counter() - started) * 1000)

        db.commit()
        logger.info(f"长音频转写完成: task={task.id}, chunks={total}, chars={len(full_text)}")
    except (asr_service.AsrError, ServiceError) as e:
        # 业务失败: 写失败原因
        task.status = "failed"
        task.error_msg = getattr(e, "message", str(e))
        task.elapsed_ms = round((time.perf_counter() - started) * 1000)
        db.commit()
        logger.warning(f"长音频转写失败: task={task.id}, {task.error_msg}")
    except Exception as e:
        # 未预期异常: 回滚后重新取任务
        db.rollback()
        task = db.get(AudioTask, task_id)
        if task is not None:
            task.status = "failed"
            task.error_msg = f"转写异常: {type(e).__name__}"
            task.elapsed_ms = round((time.perf_counter() - started) * 1000)
            db.commit()
        logger.exception(f"长音频转写异常: task={task_id}")
    finally:
        db.close()


def list_tasks(db: Session, user_id: int, page_num: int, page_size: int,
               task_type: str | None = None) -> dict:
    """分页查询当前用户的语音任务, 最新的排最前"""
    conditions = [AudioTask.user_id == user_id]
    if task_type:
        conditions.append(AudioTask.task_type == task_type)

    total = db.scalar(select(func.count()).select_from(AudioTask).where(*conditions)) or 0
    rows = db.scalars(
        select(AudioTask)
        .where(*conditions)
        .order_by(AudioTask.id.desc())
        .offset((page_num - 1) * page_size)
        .limit(page_size)
    ).all()

    return {"total": total, "rows": rows}


def get_task(db: Session, user_id: int, task_id: int) -> AudioTask | None:
    """按ID查语音任务: 必须带 user_id, 防越权"""
    return db.scalar(
        select(AudioTask).where(AudioTask.id == task_id, AudioTask.user_id == user_id)
    )


def generate_minutes(db: Session, user_id: int, task_id: int) -> dict:
    """
    根据已完成的转写任务生成会议纪要
    只依据转写文稿, 固定五节, 结果回填到任务 result.minutes
    """
    task = get_task(db, user_id, task_id)
    if task is None:
        raise ServiceError("任务不存在或无权访问")

    if task.task_type != "asr":
        raise ServiceError("只有转写任务能生成纪要")

    if task.status != "done":
        raise ServiceError("请先完成转写")

    result = task.result or {}
    transcript = (result.get("text") or "").strip()

    if not transcript:
        raise ServiceError("转写文稿为空")

    # 长文稿截断, 避免提示词过长
    if len(transcript) > MAX_MINUTES_CHARS:
        transcript = transcript[:MAX_MINUTES_CHARS] + "\n...(文稿过长, 已截断)"

    # 调大模型生成纪要: 关闭深度思考, 降低耗时
    reply = llm_client.chat(
        [
            {"role": "system", "content": MINUTES_SYSTEM_PROMPT},
            {"role": "user", "content": f"会议转写文稿:\n{transcript}"},
        ],
        temperature=0.3,
        max_tokens=2000,
        thinking=False,
    )

    minutes = (reply.get("content") or "").strip()
    if not minutes:
        raise ServiceError("纪要生成失败, 模型没有返回内容")

    # 回填任务结果: 整体赋值, 触发 JSONB 更新
    data = dict(result)
    data["minutes"] = minutes
    task.result = data

    db.commit()

    return {
        "taskId": task.id,
        "minutes": minutes,
        "usage": reply.get("usage"),
        "elapsedMs": reply.get("elapsed_ms"),
    }
