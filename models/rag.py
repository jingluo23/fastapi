"""
RAG知识库模型 knowledge_base / knowledge_doc / knowledge_chunk
三张表的分工像图书馆:
  knowledge_base = 书架(一个知识库, 带切分参数)
  knowledge_doc  = 书(一个上传的文件, 带入库状态)
  knowledge_chunk= 书里的一页(切出来的小块, 向量住在这里)
"""
from datetime import datetime

# pgvector官方的SQLAlchemy类型: Vector(1024)在PG里就是VECTOR(1024)列
# ORM写入时直接传Python列表, 它负责翻译成pgvector认的格式
from pgvector.sqlalchemy import Vector
# SmallInteger: PG里的smallint, 2字节足够装状态码
from sqlalchemy import BigInteger, DateTime, Integer, SmallInteger, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base

# embedding列的维度: 与embedding_client.EMBEDDING_DIM保持一致(1024维)
# 换向量模型改维度时, 这两处+建表SQL要一起动(基础篇教学口径: 维度全局固定)
EMBEDDING_DIM = 1024


class KnowledgeBase(Base):
    """
    知识库表 knowledge_base(RAG的"书架")
    """
    __tablename__ = "knowledge_base"

    # 知识库ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="知识库ID(自增主键)")
    # 知识库名称(全库唯一: 唯一约束兜底, 重名直接被数据库拒收)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, comment="知识库名称")
    # 知识库描述(给管理员看的备注, 空串默认由应用层给)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="", comment="知识库描述")
    # 切块长度(字符): 本库文档切分时的目标块大小
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False, server_default="500", comment="切块长度(字符)")
    # 相邻块重叠(字符): 防止关键句被刀口切断
    chunk_overlap: Mapped[int] = mapped_column(Integer, nullable=False, server_default="50", comment="相邻块重叠(字符)")
    # 创建时间(数据库默认当前时间)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
    # 更新时间(默认当前时间, 行更新时自动刷新)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), onupdate=func.current_timestamp(), comment="更新时间"
    )


class KnowledgeDoc(Base):
    """
    知识文档表 knowledge_doc(RAG的"一本书")
    状态机: 0解析中 -> 1向量化中 -> 2就绪 / 3失败(任何一步翻车直接跳3)
    """
    __tablename__ = "knowledge_doc"

    # 文档ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="文档ID(自增主键)")
    # 所属知识库ID(逻辑外键 -> knowledge_base.id)
    kb_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True, comment="所属知识库ID")
    # 原始文件名(用户上传时的名字, 展示用)
    file_name: Mapped[str] = mapped_column(String(128), nullable=False, comment="原始文件名")
    # 文件类型(txt/md/pdf, 入库时按它分发解析器)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False, comment="文件类型(txt/md/pdf)")
    # 落盘相对路径(真实存储名带uuid前缀, 防重名互相覆盖)
    file_path: Mapped[str] = mapped_column(String(255), nullable=False, comment="落盘相对路径")
    # 入库状态: 0解析中 1向量化中 2就绪 3失败(前端按它亮不同颜色的标签)
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0",
                                        comment="状态(0解析中 1向量化中 2就绪 3失败)")
    # 切分块数(向量化完成时回写, 就绪后文档列表展示)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", comment="切分块数")
    # 失败原因(status=3时写入人话, 方便排障)
    error_msg: Mapped[str | None] = mapped_column(Text, nullable=True, comment="失败原因")
    # 创建时间(数据库默认当前时间)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
    # 更新时间(状态每次跳转都会刷新)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), onupdate=func.current_timestamp(), comment="更新时间"
    )


class KnowledgeChunk(Base):
    """
    知识块表 knowledge_chunk(RAG的"一页纸", 向量载体)
    检索时的主角: 拿问题的向量与embedding列算余弦距离, 捞出最像的几块
    """
    __tablename__ = "knowledge_chunk"

    # 块ID(自增主键)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="块ID(自增主键)")
    # 来源文档ID(逻辑外键 -> knowledge_doc.id; 删文档时按它级联清理)
    doc_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="来源文档ID(删文档级联清理)")
    # 所属知识库ID(冗余字段: 按库检索时免一次join, 用空间换时间)
    kb_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="所属知识库ID(冗余: 按库检索免join)")
    # 块序号(文档内从0递增, 引用来源里显示"第N块")
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, comment="块序号(文档内从0递增)")
    # 块原文(切分产物, 检索命中后拼进提示词的就是它)
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="块原文")
    # 文本向量(pgvector的VECTOR类型, 1024维; ORM写入直接传Python列表)
    embedding: Mapped[list] = mapped_column(Vector(EMBEDDING_DIM), nullable=False,
                                            comment="文本向量(pgvector, 1024维)")
    # 创建时间(数据库默认当前时间)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.current_timestamp(), comment="创建时间"
    )
