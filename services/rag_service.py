"""
RAG知识库核心服务
作用: 知识库/文档/知识块的全部业务--增删查、入库流水线、相似度检查、rag问答
"""
import uuid
from pathlib import Path

from sqlalchemy import select, func, delete, text
from sqlalchemy.orm import Session

from core import logger
from core.config import settings
from core.exception_handler import ServiceError
from models import KnowledgeBase, KnowledgeDoc, KnowledgeChunk
from schemas.rag import KBCreate, KBUpdate, DocOut
from services import document_loader, embedding_client, graph_search, rerank_client, query_rewrite, hybrid_search

# ---------- 知识库状态常量(与前端约定: 按码亮标签) ----------
DOC_STATUS_PARSING = 0  # 解析中: 正在读文件切文本
DOC_STATUS_EMBEDDING = 1  # 向量化中: 正在调百炼把块变向量
DOC_STATUS_READY = 2  # 就绪: 可以被检索
DOC_STATUS_FAILED = 3  # 失败: 任何一步翻车

# 上传文件的落盘根目录: ./file/knowledge/ (与头像的./file/同族)
KNOWLEDGE_DIR = Path(settings.fast_profile) / "knowledge"

# RAG问答提示词
RAG_SYSTEM_PROMPT = (
    "你是鲸落的知识库问答助手"
    "回答必须依据下面给出的【参考资料】, 资料里有的按资料答;"
    "资料里没有的就直说'知识库中暂无相关内容', 严禁凭自己的记忆编造;"
    "回答末尾不需要罗列资料编号。回答准确、简洁。"
)

# 检索结果的预览截断(引用来源给前端展示用, 太长的页面装不下)
PREVIEW_CHARS = 120

# 混合检索的召回候选数
CANDIDATE_POOL = 20


def _get_kb(db: Session, kb_id: int) -> KnowledgeBase:
    """
    查知识库并且校验存在
    """
    kb = db.get(KnowledgeBase, kb_id)  # 没有就是NONE
    if kb is None:
        raise ServiceError("知识库不存在")

    return kb


def _to_kb_dict(kb: KnowledgeBase, doc_count: int = 0, chunk_count: int = 0) -> dict:
    """
    ORM对象 -> 驼峰的dict(附文档数/块数统计)
    """
    # 先从ORM构建出参模型, 再按照别名导出前端需要的驼峰dict
    from app.schemas.rag import KBOut
    data = KBOut.model_validate(kb).model_dump(by_alias=True)
    # 统计字段服务层计算, ORM身上没有, 落袋之后手动塞进去
    data["docCount"] = doc_count
    data["chunkCount"] = chunk_count
    return data


def create_kb(db: Session, body: KBCreate) -> dict:
    """
    新建知识库(如果重名拒收;重叠必须小于块长)
    """
    # 业务校验: 重叠大于等于块长的话, 切出来全是重叠, 没有任何意义
    if body.chunk_overlap >= body.chunk_size:
        raise ServiceError(f"块重叠({body.chunk_overlap})必须小于块长度({body.chunk_size})")

    # 重名检查
    exists = db.execute(select(KnowledgeBase).where(KnowledgeBase.name == body.name)).scalar_one_or_none()
    if exists is not None:
        raise ServiceError(f"知识库'{body.name}'已存在")

    kb = KnowledgeBase(
        name=body.name,
        description=body.description,
        chunk_size=body.chunk_size,
        chunk_overlap=body.chunk_overlap
    )

    db.add(kb)
    db.commit()
    db.refresh(kb)

    return _to_kb_dict(kb)


def list_kbs(db: Session) -> list[dict]:
    """
    知识库列表
    """
    # 步骤1: 查全部数据库(按创建时间正序排序)
    kbs = db.execute(select(KnowledgeBase).order_by(KnowledgeBase.id)).scalars().all()

    # 步骤2: 一条聚合SQL同时查询出来每个库的文档数和块数
    stats = db.execute(
        select(
            KnowledgeDoc.kb_id.label("kb_id"),
            func.count(KnowledgeDoc.id).label("doc_count"),
            func.coalesce(func.sum(KnowledgeDoc.chunk_count), 0).label("chunk_count"),
        ).group_by(KnowledgeDoc.kb_id)
    ).mappings().all()

    # 步骤3: 聚合结果做成字典, 方便逐库取用
    stat_map = {s["kb_id"]: (s["doc_count"], s["chunk_count"]) for s in stats}

    # 步骤4: 逐库转换, 没有文档记录的库补(0,0)
    return [_to_kb_dict(kb, *stat_map.get(kb.id, (0, 0))) for kb in kbs]


def get_kb(db: Session, kb_id: int) -> dict:
    """
    知识库详情(编辑对话框回显用)
    """
    kb = _get_kb(db, kb_id)
    doc_count, chunk_count = db.execute(
        select(
            func.count(KnowledgeDoc.id),
            func.coalesce(func.sum(KnowledgeDoc.chunk_count), 0),
        ).where(KnowledgeDoc.kb_id == kb_id)
    ).one()

    return _to_kb_dict(kb, doc_count, chunk_count)


def update_kb(db: Session, kb_id: int, body: KBUpdate) -> dict:
    """
    编辑知识库(传了才改; 改切分参数只影响之后上传的文档, 已有文档不动)
    """
    kb = _get_kb(db, kb_id)

    # 重名检查: 改的名字不能撞别人(排除自己)
    if body.name and body.name != kb.name:
        exists = db.execute(select(KnowledgeBase).where(KnowledgeBase.name == body.name)).scalar_one_or_none()
        if exists is not None:
            raise ServiceError(f"知识库名称'{body.name}'已存在")
        kb.name = body.name

    if body.description is not None:
        kb.description = body.description

    if body.chunk_size is not None:
        kb.chunk_size = body.chunk_size

    if body.chunk_overlap is not None:
        kb.chunk_overlap = body.chunk_overlap

    # 改完再整体校验一次重叠关系(两个字段可能一前一后改)
    if kb.chunk_overlap >= kb.chunk_size:
        raise ServiceError(f"块重叠({kb.chunk_overlap})必须小于块长度({kb.chunk_size})")

    db.commit()
    db.refresh(kb)

    return _to_kb_dict(kb)


def delete_kb(db: Session, kb_id: int) -> int:
    """
    删除知识库(级联清掉全部文档行+知识块+盘上文件)
    """
    kb = _get_kb(db, kb_id)

    # 步骤1: 收集盘上文件路径(行删了文件也得删, 不然磁盘越积越满)
    docs = db.execute(select(KnowledgeDoc).where(KnowledgeDoc.kb_id == kb_id)).scalars().all()

    # 步骤2: 先删子(知识块) -> 再删中(文档行) -> 最后删父(知识库)
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.kb_id == kb_id))
    db.execute(delete(KnowledgeDoc).where(KnowledgeDoc.kb_id == kb_id))
    db.delete(kb)
    db.commit()  # 一个事务里提交, 要么全删完, 要么什么都不发生

    # 步骤3: 盘上文件尽力删(删不掉只记日志, 不回滚数据库——文件残留不算事故)
    for doc in docs:
        _remove_file_quietly(doc.file_path)

    return kb_id


def _remove_file_quietly(rel_path: str) -> None:
    """
    尽力删文件: 文件不存在/被占用都不抛错, 只记日志
    """
    try:
        target = Path(settings.fast_profile) / rel_path
        target.unlink(missing_ok=True)
    except Exception as e:
        logger.warning(f"知识文件清理失败({rel_path}): {e}")


def upload_document(db: Session, kb_id: int, file_name: str, file_bytes: bytes) -> dict:
    """
    文档上传入口: 落盘 -> 建立doc行 -> 立刻跑入库流水线
    """
    kb = _get_kb(db, kb_id)

    # 步骤1: 后缀白名单校验
    suffix = Path(file_name).suffix.lower()
    if suffix not in document_loader.ALLOWED_SUFFIXES:
        raise ServiceError("含有不支持的文件类型")

    # 步骤2: 落盘
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)  # 目录不存在就创建
    stored_name = f"{uuid.uuid4().hex[:8]}_{file_name}"  # ab12cd34_手册.txt
    stored_path = KNOWLEDGE_DIR / stored_name  # 完整落盘路径
    stored_path.write_bytes(file_bytes)  # 字节原样写盘

    # 步骤3: 建doc行, 状态为"解析中"
    doc = KnowledgeDoc(
        kb_id=kb_id,
        file_name=file_name,
        file_type=suffix.lstrip("."),
        file_path=f"knowledge/{stored_name}",
        status=DOC_STATUS_PARSING,
    )

    db.add(doc)
    db.commit()
    db.refresh(doc)

    # 步骤4: 跑入库流水线
    _ingest_document(db, doc, kb)

    return _to_doc_dict(doc)


def _to_doc_dict(doc: KnowledgeDoc) -> dict:
    """
    文档ORM对象 -> 驼峰dict
    """
    return DocOut.model_validate(doc).model_dump(by_alias=True)


def list_documents(db: Session, kb_id: int) -> list[dict]:
    """
    文档列表(查询某个知识库下的全部文档, 新上传的排在最前面)
    """
    _get_kb(db, kb_id)

    docs = db.execute(
        select(KnowledgeDoc).where(KnowledgeDoc.kb_id == kb_id).order_by(KnowledgeDoc.id.desc())).scalars().all()

    return [_to_doc_dict(d) for d in docs]


def _ingest_document(db: Session, doc: KnowledgeDoc, kb: KnowledgeBase) -> None:
    """
    入库流水线: 读盘 -> 解析拆分 -> 向量化 -> 批量落库 -> 状态收尾
    设计取舍: 整条流水线同步跑, 每一步的异常都直接变为3(失败)
    不让一次坏文件把上传接口打成500(坏文件是业务常态, 不是系统事故)
    """
    try:
        # 读盘拿文件
        # ./file/ + file_path
        full_text = document_loader.load_text(str(Path(settings.fast_profile) / doc.file_path))
        # 按本库的配置方法进行切分
        chunks = document_loader.split_text(full_text, kb.chunk_size, kb.chunk_overlap)
        # 切完是空的
        if not chunks:
            raise ServiceError("文档没有解析出任何文本内容")

        # 状态推进到2(向量化中)
        doc.status = DOC_STATUS_EMBEDDING
        db.commit()
        # 一口气批量向量化
        vectors = embedding_client.embed_texts(chunks)

        # 给每个块造一个ORM对象
        db.add_all([
            KnowledgeChunk(
                doc_id=doc.id,
                kb_id=doc.kb_id,
                chunk_index=i,
                content=chunk,
                embedding=vector,
            )
            for i, (chunk, vector) in enumerate(zip(chunks, vectors))
        ])

        # 状态推进到2(就绪) + 回写快熟
        doc.status = DOC_STATUS_READY
        doc.chunk_count = len(chunks)
        db.commit()
        logger.info(f"文档入库完成: {doc.file_name} 共{len(chunks)}块")

    except Exception as e:
        # 任何错误状态都跳到3(失败)
        db.rollback()
        doc.status = DOC_STATUS_FAILED
        doc.error_msg = str(e)[:200]
        db.commit()
        logger.warning(f"文档解析失败: {doc.file_name} -> {doc.error_msg}")


def delete_document(db: Session, doc_id: int) -> int:
    """
    删除文档
    """
    doc = db.get(KnowledgeDoc, doc_id)
    if doc is None:
        raise ServiceError("文档不存在")

    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc_id))
    db.delete(doc)
    db.commit()

    _remove_file_quietly(doc.file_path)

    return doc_id


def retrieve(db: Session, kb_id: int, query: str, top_k: int = 4, strategy: str = "vector", hyde: bool = False) -> list[
    dict]:
    """
    相似度检索: 把用户提的问题向量化 -> 与全部块计算余弦距离 -> 找出最像的块
    """
    _get_kb(db, kb_id)

    # 步骤1: 按照策略分发
    if strategy == "graph":
        return graph_search.graph_retrieve(db, kb_id, query, top_k)

    if strategy == "vector":
        # 纯向量路
        rows = _vector_search(db, kb_id, query, top_k)
    elif strategy == "hybrid":
        # 混合路
        rows = _hybrid_rows(db, kb_id, query, top_k, hyde)
    else:
        # 完全体路: 混合检索先捞足20个候选 -> rerank模型精排取前top_k
        # 精排失败自动降级回hybrid榜单(精排是锦上添花, 不能因为它断了问答)
        candidates = _hybrid_rows(db, kb_id, query, CANDIDATE_POOL, hyde)
        try:
            # 精排必须用原问题: 要排的是"块和问题的关系", 不是"块和假设答案的关系"
            ranked = rerank_client.rerank(query, [c["content"] for c in candidates], top_k)
            # 拿着精排下标回捞完整行信息, 分数换成rerank的相关度分
            rows = [{**candidates[idx], "score": round(score, 4)} for idx, score in ranked]
        except Exception as e:
            # 降级兜底: 记日志 + 直接用混合检索的榜单前top_k(用户无感知, 只是少了精排加持)
            logger.warning(f"重排序失败, 已降级为纯混合检索: {e}")
            rows = candidates[:top_k]

    # 步骤2: 整理成前端需要的驼峰命名方式的数据
    return [
        {
            "content": r["content"],
            "docName": r["doc_name"],
            "chunkIndex": r["chunk_index"],
            "score": round(float(r["score"]), 4)
        }
        for r in rows
    ]


def _vector_search(db: Session, kb_id: int, search_text: str, limit: int) -> list[dict]:
    """
    向量检索路: 把文本变成向量 -> 与全部知识块计算余弦距离 -> 找出最像的块
    """
    # 步骤1: 文本变向量
    qvec = embedding_client.embed_query(search_text)

    # 步骤2: 算距离 + 排序 + 取前N个值
    sql = text("""
               select c.id                        as chunk_id,
                      c.content,
                      d.file_name,
                      c.chunk_index,
                      1 - (c.embedding <=> :qvec) as score
               from knowledge_chunk c
                        join knowledge_doc d on d.id = c.doc_id
               where c.kb_id = :kb_id
                 and d.status = :ready
               order by c.embedding <=> :qvec
               limit :limit
               """)

    rows = db.execute(sql, {
        "qvec": embedding_client.vector_to_sql(qvec),
        "kb_id": kb_id,
        "ready": DOC_STATUS_READY,
        "limit": limit
    }).mappings().all()

    # 步骤3: 整理数据
    return [
        {
            "chunk_id": r["chunk_id"],
            "content": r["content"],
            "doc_name": r["file_name"],
            "chunk_index": r["chunk_index"],
            "score": round(float(r["score"]), 4),
        }
        for r in rows
    ]


def _hybrid_rows(db: Session, kb_id: int, query: str, top_k: int, hyde: bool) -> list[dict]:
    """
    混合检索: 向量路 + 关键词路 并行召回
    """
    # 步骤1: 让大模型先编一段假设答案
    vector_text = query
    if hyde:
        hyp = query_rewrite.hyde_expand(query)
        if hyp:
            vector_text = hyp  # 向量路改拿假设答案去比较相似度

    # 步骤2: 在向量路里捞候选
    vector_rows = _vector_search(db, kb_id, vector_text, hybrid_search.KEYWORD_CANDIDATES)

    # 步骤3: 在关键词路里捞候选
    keyword_rows = hybrid_search.keyword_search(db, kb_id, query)

    # 步骤4: RRF融合
    return hybrid_search.rrf_fuse(vector_rows, keyword_rows, top_k)


def build_rag_context(retrieved: list[dict]) -> str:
    """
    增强: 把检索到的块拼接成编号资料文本
    编号的好处: 模型引用时可以说"根据资料1", 前端也可以按照编号渲染引用卡片
    """
    parts = []  # 每块资料装一个口袋
    for i, item in enumerate(retrieved, start=1):
        parts.append(f"【资料{i}】(来自： {item['docName']} 第{item['chunkIndex']}块\n{item['content']})")

    return "\n\n".join(parts)
