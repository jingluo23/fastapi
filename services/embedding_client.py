"""
向量模型客户端服务
作用: 封装百炼向量模型的调用, 是全项目统一"文字变向量"入口
"""
import json

from langchain_openai import OpenAIEmbeddings
from openai import AuthenticationError, BadRequestError

from core import logger
from core.config import settings
from services.llm_client import LLMServiceError

# 向量维度: 默认输出1024维
EMBEDDING_DIM = 1024

# 批量上限: 百炼的向量模型接口单次最多收10行文本, 超了的话会报错400
BATCH_SIZE = 10

# 向量客户端的"单例": 全局只造一个, 谁要用谁就来拿(省的每次调用都需要重新建立连接)
_client: OpenAIEmbeddings | None = None


def _get_client() -> OpenAIEmbeddings:
    """
    拿向量客户端(懒加载: 第一次调用时才造, 之后直接复用同一个)
    """
    global _client  # 声明动的是模块级的那个全局变量

    if _client is None:
        # 门口先查钥匙: 如果没有配置key的话直接给人话
        if not settings.embedding_api_key:
            raise LLMServiceError("向量模型未配置密钥, 请在.env中填写EMBEDDING_API_KEY(阿里云百炼)")

        # 还没有造, 现场直接造一个
        _client = OpenAIEmbeddings(
            # 用哪个向量模型
            model=settings.embedding_model,
            # 密钥
            api_key=settings.embedding_api_key,
            # openai兼容的接口地址
            base_url=settings.embedding_base_url,
            # 输出维度
            dimensions=EMBEDDING_DIM,
            # openai和阿里云百炼的不兼容(巨坑!)
            check_embedding_ctx_length=False
        )

    return _client


def embed_texts(texts: list[str]) -> list[list[float]]:
    """
    批量向量化: 一组文本进去, 一组向量出来(顺序一一对应)
    用途: 文档入库时切出来的每个块变成向量 / 用户提问的那句话也要变向量
    """
    # 门口拦一道: 如果接收到了空列表直接返回空列表(免得白发一次请求)
    if not texts:
        return []

    # 造一个收集结果的空列表: 所有批次的向量按照顺序填进去
    vectors: list[list[float]] = []

    try:
        for start in range(0, len(texts), BATCH_SIZE):
            # 本批次的文本: start切到start+10(最后一批自动结尾)
            batch = texts[start:start + BATCH_SIZE]
            # 一批进去一批回来, 保持顺序不乱
            vectors.extend(_get_client().embed_documents(batch))
            # 日志留痕
            logger.info(f"向量批次完成: 本批{len(batch)}行, 累计{len(vectors)}个向量")
    except AuthenticationError:
        # 秘钥不对
        raise LLMServiceError("向量模型认证失败, 请检查密钥配置")
    except BadRequestError as e:
        # 模型名写错 / 单行超过8192token / 批次数超限
        raise LLMServiceError(f"向量模型请求被拒: {str(e)[:200]}")

    # 出厂质检: 回来的向量维度必须与EMBEDDING_DIM保持一致
    if vectors and len(vectors[0]) != EMBEDDING_DIM:
        raise LLMServiceError(f"向量维度异常: 期望{EMBEDDING_DIM}维, 实际{len(vectors[0])}维, 请检查EMBEDDING_DIM配置")
    return vectors


def embed_query(query: str) -> list[float]:
    """
    单句向量化: 专门给"检索时的那句提问"使用
    为什么不直接用embed_texts: embed_query在语义上代表查询单(query侧),
    检索侧和入库侧分开两个入口, 以后方便改动
    :param query: 用户的问题
    :return: 一个1024维向量
    """
    try:
        return _get_client().embed_query(query)
    except AuthenticationError:
        # 秘钥不对
        raise LLMServiceError("向量模型认证失败, 请检查密钥配置")
    except BadRequestError as e:
        # 模型名写错 / 单行超过8192token / 批次数超限
        raise LLMServiceError(f"向量模型请求被拒: {str(e)[:200]}")


def vector_to_sql(vec: list[float]) -> str:
    """
    向量 -> SQL里认的文本形态(比如'[1,2,3]')
    """
    return json.dumps(vec)
