"""
RAG知识库路由
作用: rag模块的多个接口 -- 知识库的增删改查 + 文档上传/列表/删除 + 检索测试 + RAG问答
"""
from fastapi import APIRouter, Depends, UploadFile, File
from sqlalchemy.orm import Session

from core.deps import get_current_user
from db.session import get_db
from schemas.common import ajax_success, to_ajax, ajax_error
from schemas.rag import KBCreate, KBUpdate, RetrieveBody
from services import rag_service, graph_builder

router = APIRouter(prefix="/api/rag", dependencies=[Depends(get_current_user)])

# 上传文件的大小上限(10MB)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@router.post("/kb", summary="新建知识库")
def create_kb(body: KBCreate, db: Session = Depends(get_db)):
    """
    新建知识库
    """
    return ajax_success(msg="新建成功", data=rag_service.create_kb(db, body))


@router.get("/kb", summary="知识库列表")
def create_kb(db: Session = Depends(get_db)):
    """
    知识库列表
    """
    return ajax_success(msg="操作成功", data=rag_service.list_kbs(db))


@router.get("/kb/{kb_id}", summary="知识库详情")
def get_kb(kb_id: int, db: Session = Depends(get_db)):
    """知识库详情(编辑对话框回显用)"""
    return ajax_success(data=rag_service.get_kb(db, kb_id))


@router.put("/kb/{kb_id}", summary="编辑知识库")
def update_kb(kb_id: int, body: KBUpdate, db: Session = Depends(get_db)):
    """编辑知识库(改切分参数只影响之后上传的文档)"""
    return ajax_success(msg="修改成功", data=rag_service.update_kb(db, kb_id, body))


@router.delete("/kb/{kb_id}", summary="删除知识库")
def delete_kb(kb_id: int, db: Session = Depends(get_db)):
    """删除知识库(级联清掉全部文档/知识块/盘上文件)"""
    return to_ajax(rag_service.delete_kb(db, kb_id))


@router.post("/kb/{kb_id}/doc", summary="上传文档")
async def upload_document(kb_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    上传文档并且入库
    """
    # 超过限定的文件大小直接拒绝
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        return _reject_too_large()

    file_name = file.filename or "未命名.txt"

    return ajax_success(msg="上传成功", data=rag_service.upload_document(db, kb_id, file_name, content))


def _reject_too_large():
    """
    文件大小超过限制
    """
    return ajax_error(msg="文件大小超过上限", code=500)


@router.get("/kb/{kb_id}/doc", summary="文档列表")
def list_documents(kb_id: int, db: Session = Depends(get_db)):
    """
    某个知识库下的全部文档
    """
    return ajax_success(data=rag_service.list_documents(db, kb_id))


@router.delete("/doc/{doc_id}", summary="删除文档")
def delete_documents(doc_id: int, db: Session = Depends(get_db)):
    """
    删除文档
    """
    return to_ajax(rag_service.delete_document(db, doc_id))


@router.post("/kb/{kb_id}/retrieve", summary="检索测试")
def retrieve(kb_id: int, body: RetrieveBody, db: Session = Depends(get_db)):
    """
    检索测试: 问题向量化后按照余弦相似度找块
    """
    return ajax_success(
        data=rag_service.retrieve(db, kb_id, body.query, body.top_k, strategy=body.strategy, hyde=body.hyde))


@router.post("/kb/{kb_id}/graph/build", summary="构建知识图谱")
def delete_documents(kb_id: int, db: Session = Depends(get_db)):
    """
    构建图谱
    """
    return ajax_success(msg="图谱构建成功", data=graph_builder.build_graph(db, kb_id))


@router.get("/kb/{kb_id}/graph", summary="知识图谱视图")
def get_graph(kb_id: int, db: Session = Depends(get_db)):
    """
    图谱视图
    """
    return ajax_success(data=graph_builder.get_graph(db, kb_id))


@router.delete("/kb/{kb_id}/graph", summary="清空知识图谱")
def clear_graph(kb_id: int, db: Session = Depends(get_db)):
    """
    清空图谱
    """
    edge_count = graph_builder.clear_graph(db, kb_id)

    return to_ajax(edge_count)
