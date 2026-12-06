"""
DeepSeek 网页搜索客户端
作用: 封装 DeepSeek 官方的 Search/Fetch 两个接口, 给AI搜索应用提供联网能力
Search: 按关键词搜全网, 返回带评分的结构化结果列表(标题/链接/摘要/日期...)
Fetch:  抓取单个网页, 返回Markdown正文(给模型精读用)
两个接口与模型接口共用同一个Key, 按成功请求次数计费(失败不计费)
"""
import time

import httpx

from core import logger
from core.config import settings


class SearchServiceError(Exception):
    """
    搜索服务异常
    作用: 把接口各种报错翻译成一句人话, 由SSE的error帧或全局异常处理器转给前端
    """

    def __init__(self, message: str):
        # 把人话存到异常对象身上, 后续取它返回给前端
        self.message = message


# 内部专用临时异常: 限速/服务器抖动/断连这类"值得等等再试"的故障
# 只在本文件内部流转, 绝不抛出文件外
class _Retryable(Exception):
    """
    临时性故障标记: 触发指数退避重试
    """
    pass


# 搜索接口地址: 模型服务地址后面拼 /v1/tools/search
SEARCH_URL = settings.deepseek_base_url + "/v1/tools/search"

# 抓取接口地址: 同一家服务, 把尾巴换成 /v1/tools/fetch
FETCH_URL = settings.deepseek_base_url + "/v1/tools/fetch"

# 单次请求超时(秒): 搜索/抓取都要等外部网页响应, 给足10秒
TIMEOUT = 10

# 最多重试次数(加上首次尝试, 一共3次机会)
MAX_RETRIES = 2


def _post(url: str, body: dict) -> dict:
    """
    发POST请求的公共函数(搜索与抓取共用)
    职责: 组装请求头 -> 发请求 -> 按状态码翻译错误 -> 成功就返回JSON
    """
    # 步骤1: 组装请求头: Bearer鉴权(与模型接口同一个Key) + JSON内容类型
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }

    # 记录最后一次失败的异常, 重试耗尽时用它抛出报错
    last_error = None

    # 一共最多请求三次: 首次调用 + 两次重试
    for attempt in range(1 + MAX_RETRIES):
        try:
            # 发请求: httpx.post发完才返回(同步阻塞), timeout到点就放弃
            resp = httpx.post(url, headers=headers, json=body, timeout=TIMEOUT)

            # 步骤2: 按状态码分流
            # 401密钥不对: 重试没有意义, 直接翻译抛出
            if resp.status_code == 401:
                raise SearchServiceError("搜索服务认证失败, 请检查DEEPSEEK_API_KEY配置")

            # 402余额不足: 钱的事重试也没用, 直接翻译抛出
            if resp.status_code == 402:
                raise SearchServiceError("DeepSeek账号余额不足, 请充值后再使用搜索")

            # 429限速/5xx服务器抖动: 临时性故障, 交给重试逻辑
            if resp.status_code == 429 or resp.status_code >= 500:
                raise _Retryable(f"HTTP {resp.status_code}")

            # 其余4xx: 请求本身不合法(参数错误/抓取被拒等), 重试也没用
            if resp.status_code >= 400:
                # 尽力从响应体里挖出服务端给的错误说明, 挖不出来就用状态码
                detail = ""
                try:
                    # OpenAI兼容格式: {"error": {"message": "..."}}
                    detail = resp.json().get("error", {}).get("message", "")
                except Exception:
                    # 响应体不是JSON也不影响报错
                    pass
                raise SearchServiceError(f"搜索请求被拒绝(HTTP {resp.status_code}): {detail or '无详细说明'}")

            # 步骤3: 2xx成功, 解析JSON返回
            return resp.json()

        # 临时性故障: 等待一会儿再重试
        except _Retryable as e:
            # 记录本次失败的异常
            last_error = e
            # 还有重试机会才值得等
            if attempt < MAX_RETRIES:
                # 指数退避: 第一次重试等2秒, 第二次等4秒
                wait = 2 ** (attempt + 1)
                # 日志留痕
                logger.warning(f"搜索接口失败(第{attempt + 1}次尝试), {wait}秒后重试: {e}")
                time.sleep(wait)
            # 重试机会用尽: 翻译成人话抛出
            else:
                raise SearchServiceError(f"搜索服务暂时不可用(已重试{MAX_RETRIES}次): {e}")

        # 网络层异常(断连/DNS解析失败/请求超时): 同样属于临时性故障
        except httpx.RequestError as e:
            # 记录本次失败的异常
            last_error = e
            # 还有重试机会才值得等
            if attempt < MAX_RETRIES:
                # 指数退避: 2秒/4秒
                wait = 2 ** (attempt + 1)
                # 日志留痕
                logger.warning(f"搜索网络异常(第{attempt + 1}次尝试), {wait}秒后重试: {type(e).__name__}")
                time.sleep(wait)
            # 重试机会用尽: 翻译成人话抛出
            else:
                raise SearchServiceError(f"搜索服务网络异常(已重试{MAX_RETRIES}次): {type(e).__name__}")

    # 理论上到不了这里(上面的分支都会return或raise), 保险起见兜个底
    raise SearchServiceError(f"搜索服务调用失败: {type(last_error).__name__}")


def search(query: str, count: int = 10, ori_question: str = "", need_content: bool = False) -> list[dict]:
    """
    网页搜索: 按关键词搜全网, 返回统一整形后的结果列表
    query: 搜索词, 支持官方语法(after:/lang:/site:等, 由调用方拼接)
    count: 返回条数(1~50)
    ori_question: 触发搜索的用户原始问题, 帮搜索引擎理解意图
    need_content: 是否附带网页正文(默认False: 摘要模式省流量, 正文交给Fetch精读环节按需抓)
    """
    # 组装请求体: 只传业务要用的字段
    body = {
        # 搜索词
        "query": query,
        # 返回条数
        "count": count,
        # 用户原始问题: 空串按未提供处理(传None)
        "ori_question": ori_question or None,
        # 摘要模式开关
        "need_content": need_content,
    }
    # 发请求拿JSON
    data = _post(SEARCH_URL, body)

    # 整形成统一结构: 只保留业务字段, 蛇形命名一律转驼峰, 缺失字段兜底
    hits = []
    # 逐条加工原始结果
    for r in data.get("results") or []:
        # 追加一条整形后的结果
        hits.append({
            # 网页标题
            "title": r.get("title") or "(无标题)",
            # 网页链接
            "url": r.get("url") or "",
            # 站点名称(可能为None)
            "siteName": r.get("site_name"),
            # 发布时间(RFC3339字符串, 前端截取前10位当日期显示; 可能None)
            "date": r.get("date"),
            # 排序评分0~3: 综合相关性/权威性/时效性, >=1.5算优质结果
            "score": round(float(r.get("rerank_score") or 0), 2),
            # 短摘要(100~200字): 前端展示用
            "snippet": r.get("snippet") or "",
            # 长摘要(600~800字): 给模型阅读用, Fetch失败时用它兜底
            "summary": r.get("summary") or "",
            # 网页正文: 摘要模式下恒为空串
            "content": r.get("content") or "",
        })

    # 返回整形结果列表
    return hits


def fetch(url: str) -> dict:
    """
    网页抓取: 抓单个网页, 返回Markdown正文(给模型精读)
    注意: 目标站点不可用/被拦截时会抛SearchServiceError, 调用方自行降级
    """
    # 发请求: 请求体只要一个url字段
    data = _post(FETCH_URL, {"url": url})

    # 整形返回: 标题+Markdown正文
    return {
        # 页面标题(缺失时空串)
        "title": data.get("title") or "",
        # Markdown正文
        "content": data.get("content") or "",
    }
