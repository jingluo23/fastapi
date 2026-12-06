"""
语音工坊路由
作用: 音频上传、资产列表、转写、合成、任务查询与流式朗读
"""
from fastapi import Depends, BackgroundTasks, UploadFile, File, APIRouter, WebSocket, WebSocketDisconnect
from services.tts_service import TtsError
from sqlalchemy.orm import Session

from core import token_service
from core.deps import get_current_user
from db.session import get_db
from schemas.audio import MinutesBody, AudioTaskOut, SynthesizeBody, TranscribeBody, AudioAssetOut
from schemas.common import ajax_success, ajax_error
from services import audio_service, tts_service
from utils.page import start_page

# HTTP 路由: 统一前缀与登录校验
router = APIRouter(prefix="/api/audio", dependencies=[Depends(get_current_user)])

# WebSocket 路由: 不能用 HTTPBearer 依赖, 在连接里手动校验 token
ws_router = APIRouter(prefix="/api/audio")


@router.post("/upload", summary="上传音频")
async def upload(
        file: UploadFile = File(...),
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """
    上传音频: 归一化 + 原始文件与 WAV 双份落盘 + 入库
    """
    if not file.filename:
        return ajax_error("请选择要上传的音频")

    content = await file.read()
    asset = audio_service.save_upload(db, login_user["userId"], content, file.filename)

    return ajax_success(data=AudioAssetOut.model_validate(asset).model_dump(by_alias=True))


@router.get("/assets", summary="音频资产列表")
def list_assets(
        pageNum: int = 1,
        pageSize: int = 20,
        assetType: str | None = None,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """分页查询当前用户的音频资产"""
    page_num, page_size = start_page(pageNum, pageSize)
    result = audio_service.list_assets(db, login_user["userId"], page_num, page_size, assetType)
    rows = [AudioAssetOut.model_validate(row).model_dump(by_alias=True) for row in result["rows"]]

    return ajax_success(data={"total": result["total"], "rows": rows})


@router.post("/transcribe", summary="发起转写")
def transcribe(
        body: TranscribeBody,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """
    发起转写任务
    先落 pending 返回任务ID, 切片与转写在后台执行
    """
    task = audio_service.create_asr_task(db, login_user["userId"], body.asset_id)
    background_tasks.add_task(audio_service.run_asr_task, task.id, login_user["userId"])

    return ajax_success(data=AudioTaskOut.model_validate(task).model_dump(by_alias=True))


@router.post("/synthesize", summary="发起合成")
def synthesize(
        body: SynthesizeBody,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """
    发起语音合成任务
    先落 pending 返回任务ID, 合成在后台执行
    """
    task = tts_service.create_tts_task(db, login_user["userId"], body.text, body.voice_id)
    background_tasks.add_task(tts_service.run_tts_task, task.id, login_user["userId"])

    return ajax_success(data=AudioTaskOut.model_validate(task).model_dump(by_alias=True))


@router.get("/tasks", summary="语音任务列表")
def list_tasks(
        pageNum: int = 1,
        pageSize: int = 20,
        taskType: str | None = None,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """分页查询当前用户的语音任务"""
    page_num, page_size = start_page(pageNum, pageSize)
    result = audio_service.list_tasks(db, login_user["userId"], page_num, page_size, taskType)
    rows = [AudioTaskOut.model_validate(row).model_dump(by_alias=True) for row in result["rows"]]

    return ajax_success(data={"total": result["total"], "rows": rows})


@router.get("/tasks/{task_id}", summary="语音任务详情")
def get_task(
        task_id: int,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """按ID查询语音任务, 只能查自己的"""
    task = audio_service.get_task(db, login_user["userId"], task_id)
    if task is None:
        return ajax_error("任务不存在")

    return ajax_success(data=AudioTaskOut.model_validate(task).model_dump(by_alias=True))


@ws_router.websocket("/tts/stream")
async def tts_stream(websocket: WebSocket):
    """
    流式朗读
    客户端先发 {"text": "..."}, 服务端边收 PCM 边下发, 最后发 finish
    """
    # 1. 手动鉴权: query 参数 token
    token = websocket.query_params.get("token")
    voice_id = websocket.query_params.get("voiceId", "stella")
    login_user = None
    if token:
        login_user = token_service.get_login_user(token_service.get_token(f"Bearer {token}"))

    if login_user is None or not token_service.verify_token(login_user):
        await websocket.close(code=1008)
        return

    # 2. 接受连接, 等客户端发文本
    await websocket.accept()
    try:
        data = await websocket.receive_json()
        text = (data or {}).get("text", "").strip()
        if not text:
            await websocket.send_json({"event": "error", "message": "文本不能为空"})
            return
        # 3. 边合成边转发 PCM
        async for chunk in tts_service.stream_pcm(text, voice_id):
            await websocket.send_bytes(chunk)
        await websocket.send_json({"event": "finish", "code": "success"})
    except TtsError as e:
        await websocket.send_json({"event": "error", "message": e.message})
    except WebSocketDisconnect:
        # 客户端主动断开, 不用回错误
        pass
    except Exception as e:
        try:
            await websocket.send_json({"event": "error", "message": f"流式朗读失败: {type(e).__name__}"})
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


@router.post("/minutes", summary="生成会议纪要")
def minutes(
        body: MinutesBody,
        db: Session = Depends(get_db),
        login_user: dict = Depends(get_current_user)
):
    """根据已完成的转写任务生成会议纪要, 结果回填到任务 result.minutes"""
    result = audio_service.generate_minutes(db, login_user["userId"], body.task_id)

    return ajax_success(data=result)
