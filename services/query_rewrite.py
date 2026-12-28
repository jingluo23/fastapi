"""
查询改写服务
作用: 在"拿问题去检索"之前, 先把问题打磨的更适合检索
看家本领: 查询改写--多轮对话里中用户爱说"它呢?/那个多少钱?"这种带有指代的短问题
        先结合聊天历史把指代补全成独立完整的问题再去检索
设计取舍: 改写属于"工具性辅助调用", 一次性拿结果即可, 不需要走流式
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import logger
from models import ChatSession, ChatMessage
from services import llm_client

# 给改写看的历史轮数: 太少补不全指代, 太多浪费token又稀释重点, 3轮刚刚好
HISTORY_ROUNDS = 3

# 问题超过这个长度就直接视为"独立完整问题", 不值得再花一次LLM调用
# 教学口径: 会写很长问题的用户, 基本不会只说"它呢?"
MAX_REWRITE_LEN = 200

# 改写提示词: 角色定位 + 三条硬规矩 + 输出格式
# 关键点: 只要问题本身(不要解释/不要前后缀), 首轮已经完整就原样吐回
REWRITE_SYSTEM_PROMPT = (
    "你是检索查询改写器, 负责把多轮对话里有指代的最新问题改写成独立完整的问题"
    "改写规则:"
    "1.结合对话历史, 把'它/这个/那个/上面的'这类指代补全成具体对象"
    "2.最新问题已经独立完整时, 原样输出, 不要画蛇添足"
    "3.保持用户原意, 不添加历史里没有的新信息"
    "只输出改写后的问题本身, 不要任何解释和前后缀"
)

# HYDE提示词: 让模型闭卷写一段答案样子的问题
# 为什么会有效: 向量检索的"文本长相匹配", 问题和答案的长相天生就不一致(一个问一个答)
# 把问题先变成答案的模样, 再去和答案们(知识块)比长相, 命中率自然就上去了
HYDE_SYSTEM_PROMPT = (
    "你是文档写作助手"
    "请针对用户的问题, 凭尝试写一段100字左右的假设性回答"
    "要求: 像正式文档里的一段话, 包含问题设计的关键词和概念, 语气稳定"
    "不要说'根据资料', 不要承诺这是猜测, 直接写成答案的样子"
)


def _recent_history(db: Session, session_id: int, user_id: int) -> list[dict]:
    """
    查询会话最近几条消息
    """
    # 两条件并列验证归属
    session = db.execute(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user_id)).scalar_one_or_none()
    if session is None:
        return []

    # 倒序查询最近的消息
    rows = db.execute(
        select(ChatMessage.role, ChatMessage.content)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.id.desc())
        .limit(HISTORY_ROUNDS * 2)
    ).all()

    return [{"role": r[0], "content": r[1]} for r in reversed(rows)]


def _build_rewrite_input(history: list[dict], content: str) -> str:
    """
    把聊天历史和最新问题拼接成一段给改写器的输入材料
    """
    lines = [f"{m['role']}: {m['content']}" for m in history]

    return (
            "对话历史如下:\n" + "\n".join(lines)
            + f"\n\n最新问题: {content}\n请输出改写后的独立完整问题:"
    )


def rewrite_query(db: Session, session_id: int, user_id: int, content: str) -> str:
    """
    查询改写: 把多轮对话里的"它呢"这类问题补全成独立完整的问题
    """
    # 如果问题足够长, 不需要改写
    if len(content) > MAX_REWRITE_LEN:
        return content

    # 步骤1: 查这个会话最近的几条历史
    history = _recent_history(db, session_id, user_id)

    # 如果是首轮对话, 没有指代可以补, 原样返回
    if not history:
        return content

    # 步骤2: 组装改写请求 -- 历史当参考材料, 最新问题当改写对象
    messages = [
        {"role": "system", "content": REWRITE_SYSTEM_PROMPT},
        {"role": "user", "content": _build_rewrite_input(history, content)},
    ]

    # 步骤3: 调用大模型改写
    try:
        result = llm_client.chat(messages, temperature=0.1, max_tokens=5000, thinking=False)
        rewritten = result["content"].strip()

        # 如果是空结果或者模型嘴瓢输出内容太多(超过了原问题10倍甚至更过): 都当做失败处理
        if not rewritten or len(rewritten) > len(content) * 10 + 100:
            logger.warning(f"查询改写输出异常, 改写结果: '{rewritten[:50]}'")
            return content

        return rewritten.strip('"“”‘\'')
    except Exception as e:
        logger.warning(f"查询改写失败, 降级使用原问题: {e}")
        return content


def hyde_expand(query: str) -> str:
    """
    HyDE假设文档拓展: 让大模型凭借常识编一段答案模样的文字
    用途: 检索时用这段假设答案的向量代替问题向量去找知识块
    """
    if len(query.strip()) < 4:
        return ""

    messages = [
        {"role": "system", "content": HYDE_SYSTEM_PROMPT},
        {"role": "user", "content": query},
    ]

    try:
        result = llm_client.chat(messages, temperature=0.7, max_tokens=5000, thinking=False)
        return result["content"].strip()
    except Exception as e:
        # 失败返回空字符串
        logger.warning(f"Hyde假设文档生成失败, 本轮不启动: {e}")

        return ""
