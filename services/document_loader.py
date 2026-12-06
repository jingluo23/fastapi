"""
文档加载与切分服务
作用: RAG入库前的两道预处理工序
1.把上传的文件(txt/pdf/md)编程一整段纯文本
2.把长文本切成一块一块的带重叠的小块, 供向量化入库
为什么必须切: 向量模型一次只能"读懂"一小段, 整篇文档如果全部一次性塞进去的话,
语义会被稀释, 检索时哪一段都想又哪一段都不想--切小块才检索的准确
"""
from pathlib import Path

from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from core.exception_handler import ServiceError

# 允许上传的文件后缀白名单: 不认的格式在门口就拒收
ALLOWED_SUFFIXES = {".txt", ".md", ".pdf"}


def load_text(path: str) -> str:
    """
    文档加载: 按后缀名分发, 把文件内容读成一整段纯文本
    """
    suffix = Path(path).suffix.lower()

    # 后缀分支一: .txt, .md
    if suffix in (".txt", ".md"):
        return Path(path).read_text(encoding="utf-8", errors="ignore")

    # 后缀分支一: .pdf
    if suffix == ".pdf":
        try:
            reader = PdfReader(path)
            # 逐页取正文: 把这一页的文字抠出来; 每页之间都补一个换行
            pages = [page.extract_text() or "" for page in reader.pages]
            return "\n".join(pages)
        except Exception as e:
            raise ServiceError(f"PDF解析失败(扫描版PDF无法提取文字): {str(e)[:120]}")

    raise ServiceError(f"不支持的文件: {suffix}(目前只支持text/md/pdf)")


def _build_splitter(chuck_size: int, chunk_overlap: int) -> RecursiveCharacterTextSplitter:
    """
    造切分器: 同一套参数可能反复用, 所以单独拎出来构造
    """
    return RecursiveCharacterTextSplitter(
        # 每块的目标长度: 中文一个汉字算一个字符, 500字约等于模型一次能消化的语义量
        chunk_size=chuck_size,
        # 相邻块的重叠50字: 切香肠的时候"压膜"--关键句切好在刀口上时
        chunk_overlap=chunk_overlap,
        # 分隔符优先级
        separators=["\n\n", "\n", "。", "！", "？", "；", " ", ""],
        # 长度按字符数
        length_function=len
    )


def split_text(text: str, chunk_size: int = 500, chunk_overlap: int = 50) -> list[str]:
    """
    文档切分: 长文本 -> 若干个带重叠的小块
    """
    # 空文档/全是空白
    if not text or not text.strip():
        return []

    # 造切分器 -> 切文本
    docs = _build_splitter(chunk_size, chunk_overlap).create_documents([text])

    return [d.page_content for d in docs]
