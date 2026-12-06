"""
混合检索服务
作用: 在向量检索之外补一条"关键词检索路", 两路互补
"""
from sqlalchemy import text
from sqlalchemy.orm import Session

# 关键词路捞多少候选: 和向量路对等, 两路都给足候选
KEYWORD_CANDIDATES = 20

# RRF平滑常数
RRF_K = 60


def keyword_search(db: Session, kb_id: int, query: str, limit: int = KEYWORD_CANDIDATES) -> list[dict]:
    """
    关键词检索路: 拿问题原文与每个知识块计算相似度, 按照像不像来排序前N个
    """
    sql = text("""
               select c.id                      as chunk_id,
                      c.content,
                      d.file_name,
                      c.chunk_index,
                      similarity(c.content, :q) as score
               from knowledge_chunk c
                        join knowledge_doc d on d.id = c.doc_id
               where c.kb_id = :kb_id
                 and d.status = :ready
               order by similarity(c.content, :q) desc limit :limit
               """)

    rows = db.execute(sql, {
        "q": query,  # 问题原文: 关键词路就是"死记硬背", 拿原文对原文
        "kb_id": kb_id,
        "ready": 2,
        "limit": limit
    }).mappings().all()

    # 整理成与向量路同构的行结构: 两路输出长一个样, 后续融合才不用分彼此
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


def rrf_fuse(vector_rows: list[dict], keyword_rows: list[dict], top_k: int) -> list[dict]:
    """
    RRF融合: 把两份榜单合成一份
    核心公式: 某个知识块的融合分 = 它在各路榜单里的 1/(RRF_K + 排名) 之和
        - 只在向量榜第一名: 1/61
        - 只在向量榜第三名: 1/63
        - 两个榜单都在(向量第1+关键词第3): 1/61 + 1/63 --两路都点头的块优先胜出
    为什么不用分数直接加: 向量路的余弦分数和关键词路的trgm分数是两把不同的尺子,
    直接加相当于就是等于拿米尺和体重秤比大小; 排名是无量纲的, 谁的榜单都一样公平
    """

    # 定义一个空的计分块
    board: dict[int, dict] = {}

    # 步骤1: 向量路从1数排名
    for rank, row in enumerate(vector_rows, start=1):
        cid = row["chunk_id"]
        board[cid] = {"row": row, "score": 1.0 / (RRF_K + rank)}

    # 步骤2: 关键词路逐名计分
    for rank, row in enumerate(keyword_rows, start=1):
        cid = row["chunk_id"]
        if cid in board:
            board[cid]["score"] += 1.0 / (RRF_K + rank)
        else:
            board[cid] = {"row": row, "score": 1.0 / (RRF_K + rank)}

    # 步骤3: 计分板按照融合分从高到低排名
    ranked = sorted(board.values(), key=lambda x: x["score"], reverse=True)[:top_k]

    return [
        {
            "chunk_id": item["row"]["chunk_id"],
            "content": item["row"]["content"],
            "doc_name": item["row"]["doc_name"],
            "chunk_index": item["row"]["chunk_index"],
            "score": round(float(item["score"]), 6),
        }
        for item in ranked
    ]
