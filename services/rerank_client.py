"""
重排序模型客户端
作用: 封装阿里云百炼重排序模型的调用, 使"两阶段检索"里的精细排名阶段
两阶段的检索的分工其实就像招聘一样:
    第一阶段召回(混合检索): 简历海选, 快速但是粗暴
    第二阶段精排(rerank): 面试官逐个深度了解, 慢但是准确
"""
import httpx

from core.config import settings
from services.llm_client import LLMServiceError

# DashScope原生接口的rerank完整地址: 域名来自配置, 路径是百炼固定规范
RERANK_URL = settings.rerank_base_url + "/api/v1/services/rerank/text-rerank/text-rerank"

# 超时时间(秒): rerank模型一般1~3秒出结果, 10秒是保命线
RERANK_TIMEOUT = 10

# 单次最多排多少文档: 接口上限, 超了分批(本项目候选固定20, 一次装得下)
MAX_DOCS = 100


def rerank(query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
    """
    重排序: 给"问题 + 一堆候选文档", 返回按照相关度重新排好的前top_n条
    """
    # 如果空候选或者只要1个以内, 就没什么可以排的, 因此直接原顺序返回
    if not documents:
        return []

    if len(documents) == 1 or top_n <= 1:
        return [(0, 1.0)]

    # 步骤1: 组装请求体(DashScope的rerank规范格式)
    payload = {
        "model": settings.rerank_model,  # 用哪个重排序模型
        "input": {
            "query": query,  # 要排关系的那个问题
            "documents": documents,  # 候选文档列表(按下标一一对应)
        },
        "parameters": {
            "return_documents": False,  # 不要回传文档原文(省流量, 我们自己有)
            "top_n": min(top_n, len(documents)),  # 只留前N名(要几个不能比候选总数还多)
        }
    }

    # 步骤2: 发请求
    api_key = settings.rerank_api_key or settings.embedding_api_key
    try:
        resp = httpx.post(
            RERANK_URL,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}"},  # Bearer令牌, 与openai同款风格
            timeout=RERANK_TIMEOUT,
        )
    except httpx.TimeoutException:
        # 超时: 翻译成人话抛出(上层catch住走降级, 不让整条问答链路翻车)
        raise LLMServiceError(f"重排序请求超时({RERANK_TIMEOUT}秒)")
    except httpx.RequestError as e:
        # 断网/DNS解析失败等传输层故障
        raise LLMServiceError(f"重排序网络异常: {str(e)[:120]}")

    # 步骤3: 检查响应码(百炼的规范: 401密钥不对/400参数被拒, 都在body里带message)
    if resp.status_code == 401:
        raise LLMServiceError("重排序认证失败, 请检查百炼密钥配置")

    if resp.status_code != 200:
        # 其余非200统一按"请求被拒"处理, 把平台回的人话截一段带出来
        raise LLMServiceError(f"重排序请求被拒({resp.status_code}): {resp.text[:200]}")

    # 步骤4: 解析结果
    # 成功响应的结构: {"output": {"results": [{"index": 3, "relevance_score": 0.97}, ...]}}
    # index: 对着documents列表的下标; relevance_score: 0~1的相关度, 越大越相关
    results = resp.json().get("output", {}).get("results", [])
    if not results:
        # 平台没给结果(理论少见): 抛错让上层降级, 别悄悄返回错的排序
        raise LLMServiceError("重排序返回结果为空")

    # 出厂整理: (下标, 分数) 的列表, 平台已按分数从高到低排好
    return [(item["index"], float(item.get("relevance_score", 0.0))) for item in results]
