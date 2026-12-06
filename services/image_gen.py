"""
文生图客户端
作用: 直连百炼 wan2.6-t2i, 一次请求生成图片并返回远端结果
"""
import httpx

from core import logger
from core.config import settings

# 百炼文生图接口: wan2.6 走 multimodal-generation
CREATE_URL = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"

# 课程固定: 一次一张
DEFAULT_N = 1

# 尺寸预设: 1:1 / 3:4 / 4:3 / 9:16 / 16:9
SIZE_PRESETS = ("1280*1280", "1104*1472", "1472*1104", "960*1696", "1696*960")

# 内容审核类错误: 不重试
CONTENT_ERRORS = ("DataInspectionFailed", "IPInfringementSuspect")

# 同步生成超时(秒): 生成一般 10-30 秒, 留足余量
REQUEST_TIMEOUT = 180


class ImageGenError(Exception):
    """
    文生图异常
    message: 给人看的错误信息
    retryable: 是否值得重试(网络/5xx 为 True, 审核类为 False)
    """

    def __init__(self, message: str, retryable: bool = False):
        self.message = message
        self.retryable = retryable


def _api_key() -> str:
    """
    取百炼密钥
    优先 DASHSCOPE_API_KEY, 为空时复用 EMBEDDING_API_KEY
    """
    key = settings.dashscope_api_key or settings.embedding_api_key
    if not key:
        raise ImageGenError("未配置 DASHSCOPE_API_KEY")

    return key


def _error_message(data: dict, fallback: str) -> str:
    """
    从百炼错误响应里提取 code 与 message
    审核类错误统一翻译成一句人话
    """
    output = data.get("output") or {}
    code = data.get("code") or output.get("code")
    message = data.get("message") or output.get("message")
    if code in CONTENT_ERRORS:
        return f"提示词未通过内容审核({code})"

    return message or f"{fallback}({code})"


def generate(prompt: str, size: str, negative_prompt: str = "",
             seed: int | None = None) -> list:
    """
    同步生成图片
    返回 results 列表, 每项至少包含 url
    说明: 当前百炼账号不支持异步调用, 所以这里不加 X-DashScope-Async
    """
    # 尺寸只允许预设值, 避免算出离谱的像素面积
    if size not in SIZE_PRESETS:
        raise ImageGenError("尺寸不在预设范围内")

    # wan2.6 用 input.messages; 2.5 及以下才是 input.prompt
    payload = {
        "model": "wan2.6-t2i",
        "input": {
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": prompt}]}
            ]
        },
        "parameters": {
            "size": size,
            "n": DEFAULT_N,
            "prompt_extend": False,
            "watermark": False,
            "negative_prompt": negative_prompt,
        },
    }

    # 种子可选: 相同种子结果相对稳定
    if seed is not None:
        payload["parameters"]["seed"] = seed

    headers = {
        "Authorization": f"Bearer {_api_key()}",
        "Content-Type": "application/json",
    }

    try:
        resp = httpx.post(CREATE_URL, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
    except httpx.HTTPError as e:
        raise ImageGenError(f"生成请求失败: {type(e).__name__}", retryable=True)

    try:
        data = resp.json()
    except ValueError:
        raise ImageGenError(f"生成请求失败: 响应不是JSON(HTTP {resp.status_code})")

    # HTTP 层失败, 或者 body 里带 code
    if resp.status_code != 200 or data.get("code"):
        raise ImageGenError(_error_message(data, f"生成请求失败(HTTP {resp.status_code})"))

    # 同步返回: output.choices[].message.content[] 里的 image 字段
    choices = (data.get("output") or {}).get("choices") or []
    results = []
    for choice in choices:
        content = (choice.get("message") or {}).get("content") or []
        for item in content:
            if item.get("type") == "image" and item.get("image"):
                results.append({
                    "url": item["image"],
                    "orig_prompt": prompt,
                    "actual_prompt": prompt,
                })

    if not results:
        raise ImageGenError("生成成功但没有图片")

    logger.info(f"文生图生成成功: images={len(results)}")

    return results
