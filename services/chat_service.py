"""
AI对话存储服务
作用: session和message双表的增删查--会话的组织、隔离和自动命名
"""
from sqlalchemy import select, update, func, delete
from sqlalchemy.orm import Session

from core.exception_handler import ServiceError
from models import ChatSession, ChatMessage
from schemas.chat import ChatSessionOut, ChatMessageOut
from services import query_rewrite, rag_service, graph_search, llm_client, tool_agent

# 会话的默认标题(首条用户消息到来时会被自动命名替换)
DEFAULT_TITLE = "新会话"

# system提示词: 每轮对话都指定下发
CHAT_SYSTEM_PROMPT = (
    "你是鲸落的AI助手"
    "涉及当前时间、数学计算、天气查询时， 必须优先调用对应工具， 严禁凭记忆编造"
    "工具返回失败时如实告知用户, 不要假装查询成功.回答准确、简洁"
)

# system提示词(MCP版): 每轮对话都指定下发
MCP_SYSTEM_PROMPT = (
    "你是鲸落的AI助手"
    "当前配备的工具由MCP工具服务器远程供给(时间/算数/天气), 与本地工具用法完全一样"
    "涉及当前时间、数学计算、天气查询时， 必须优先调用对应工具， 严禁凭记忆编造"
    "工具返回失败时如实告知用户, 不要假装查询成功.回答准确、简洁"
)

# 滑动窗口: 保留最近N轮(一轮 = 一问一答); 更早的对话不再发给模型
MAX_ROUNDS = 10


def _estimate_tokens(messages: list[dict]) -> int:
    """
    粗略估计一组消息的token数
    """
    # 把每条消息content的字符数加总
    return sum(len(m["content"]) for m in messages)


def _auto_title(content: str) -> str:
    """
    会话自动命名: 首条用户消息去空白后截20个字
    """
    text = content.strip().replace("\n", " ")  # 去首尾空白; 换行换成空格, 标题不拆行

    return text[:20] if text else DEFAULT_TITLE  # 截前20个字; 整条都是空白的话就回退默认标题


def _get_owned_session(db: Session, session_id: int, user_id: int) -> ChatSession:
    """
    查会话并且校验归属--隔离的守门员: 不是你的会话不能看
    (统一走这里, 每个入口都漏不掉校验)
    """
    session = db.execute(
        # 两个条件逗号并列 = "且": id对得上 且 是这个用户的, 缺一不可
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == user_id
        )
    ).scalar_one_or_none()  # 查到1条返回对象, 0条就返回None
    if session is None:
        raise ServiceError("会话不存在或无权访问")

    return session


def _to_session_dict(s: ChatSession) -> dict:
    """
    ORM对象 -> 驼峰dict
    """
    return ChatSessionOut.model_validate(s).model_dump(by_alias=True)


def _to_message_dict(m: ChatMessage) -> dict:
    """
    ORM对象 -> dict(role/content保持LLM口径)
    """
    return ChatMessageOut.model_validate(m).model_dump()


def create_session(db: Session, user_id: int) -> dict:
    """
    新建会话(标题先用默认, 首条消息之后自动命名)
    """
    session = ChatSession(title=DEFAULT_TITLE, user_id=user_id)
    db.add(session)  # 放进会话中, 排队待写入
    db.commit()  # 写入数据库中
    db.refresh(session)  # 回读一遍: 让数据库填好的id/时间戳回到对象身上

    return _to_session_dict(session)


def list_sessions(db: Session, user_id: int) -> list[dict]:
    """
    查用户的会话列表(按照最后活跃时间倒序排序 - 最后聊的排最前面)
    """
    # where只认user_id
    sessions = db.execute(select(ChatSession).where(ChatSession.user_id == user_id).order_by(
        ChatSession.update_at.desc())).scalars().all()

    # ORM对象逐个转换成前端要的dict
    return [_to_session_dict(s) for s in sessions]


def get_messages(db: Session, session_id: int, user_id: int) -> list[dict]:
    """
    查会话的全部消息(按id正序排序)
    """
    session = _get_owned_session(db, session_id, user_id)  # 不是你的会话进不来
    # 按id正序排序 = 对话时间线; id自增, 天然带时间顺序
    messages = db.execute(
        select(ChatMessage).where(ChatMessage.session_id == session.id).order_by(ChatMessage.id)).scalars().all()

    return [_to_message_dict(m) for m in messages]


def rename_session_if_default(db: Session, session_id: int, user_id: int, first_content: str) -> bool:
    """
    会话自动命名: 还顶着默认标题时, 用户的首条消息重命名(只触发一次)
    """
    session = _get_owned_session(db, session_id, user_id)
    if session.title != DEFAULT_TITLE:
        return False  # 已经改过名字了, 不再改动了

    session.title = _auto_title(first_content)  # 用用户的首条消息重新生成新标题
    db.commit()

    return True


def touch_session(db: Session, session_id: int, user_id: int) -> None:
    """
    刷新会话最后的活跃时间
    """
    _get_owned_session(db, session_id, user_id)  # 照例先验证归属
    db.execute(
        update(ChatSession).where(ChatSession.id == session_id).values(update_at=func.now())
    )

    db.commit()


def build_context(db: Session, session_id: int, user_id: int, max_rounds: int = MAX_ROUNDS) -> dict:
    """
    把数据库里的历史重建成发给模型的messages
    """
    # 步骤1: 加载全量历史(id正序=时间线; get_messages自带一个归属校验)
    history = get_messages(db, session_id, user_id)

    # 步骤2: 角色校验 -- 库是自家写的, 但是, 万一有人手动往库里塞脏数据, 门口拦下
    for m in history:
        if m["role"] not in ("user", "assistant"):
            raise ServiceError(f"历史消息角色异常: {m["role"]}")

    # 步骤3: 按"完整轮"配对(一条用户消息加上一条AI回复消息才算一轮)
    # 如果截不好会把AI回复消息的历史喂给模型, 对话就像被拦腰斩断
    rounds = []
    pending_user = None
    for m in history:
        if m["role"] == "user":
            pending_user = m  # 收到一条提问, 先攥在手里等待配对
        elif m["role"] == "assistant" and pending_user is not None:
            rounds.append([pending_user, m])  # 问答凑齐了, 落袋为一轮
            pending_user = None  # 清空, 准备下一轮配对

    # 步骤4: 滑动窗口裁剪
    kept = rounds[-max_rounds:]
    trimmed = len(kept) < len(rounds)

    # 步骤5: system置顶 + 展平成messages
    messages = [{"role": "system", "content": CHAT_SYSTEM_PROMPT}]  # system永远第一条
    for pair in kept:
        messages.append({"role": pair[0]["role"], "content": pair[0]["content"]})
        messages.append({"role": pair[1]["role"], "content": pair[1]["content"]})

    return {
        "messages": messages,
        "stats": {
            "rounds": len(kept),
            "est_tokens": _estimate_tokens(messages),
            "trimmed": trimmed
        }
    }


def save_round(db: Session, session_id: int, user_id: int, question: str, answer: str, tokens: int | None = None,
               interrupted: bool = False) -> None:
    """
    一轮对话落盘: 用户消息 + AI的回复消息原子写入, 并且做自动命名/活跃时间收尾
    """
    _get_owned_session(db, session_id, user_id)

    db.add_all([
        # 问: 原样入库(不计token)
        ChatMessage(session_id=session_id, role="user", content=question),
        # 答: 带着账单入库
        ChatMessage(
            session_id=session_id,
            role="assistant",
            content=answer,
            tokens=tokens,
            interrupted=1 if interrupted else 0
        ),
    ])

    db.commit()  # 两条消息一次提交

    # 收尾: 首条消息自动命名 + 刷新活跃时间(中断的轮次也算活跃过)
    rename_session_if_default(db, session_id, user_id, question)
    touch_session(db, session_id, user_id)


def prepare_tool_context(db: Session, session_id: int, user_id: int, content: str) -> dict:
    """
    工具模式的上下文组件
    1.system换成工具版(叮嘱模型必须点菜查真实数据)
    2.只给流式接口用
    """
    ctx = build_context(db, session_id, user_id)

    ctx["messages"][0] = {"role": "system", "content": CHAT_SYSTEM_PROMPT}
    ctx["messages"].append({"role": "user", "content": content})  # 新问题照旧排到最后

    return ctx


def prepare_mcp_context(db: Session, session_id: int, user_id: int, content: str) -> dict:
    """
    MCP版的上下文组件
    """
    ctx = build_context(db, session_id, user_id)

    ctx["messages"][0] = {"role": "system", "content": MCP_SYSTEM_PROMPT}
    ctx["messages"].append({"role": "user", "content": content})  # 新问题照旧排到最后

    return ctx


def prepare_rag_context(db: Session, session_id: int, user_id: int, content: str, kb_id: int,
                        use_graph: bool = False) -> tuple[dict, list[dict], str | None, list[dict]]:
    """
    RAG版的上下文组件: 会话历史 + 知识库检索注入
    """
    # 步骤1: 查询改写
    rewritten = query_rewrite.rewrite_query(db, session_id, user_id, content)

    # 步骤2: 检索: 拿着改写后的问题去指定知识库最像的4块
    retrieved = rag_service.retrieve(db, kb_id, rewritten, top_k=4)
    # 如果一块都没有(空库/全是失败文档): 拦下, 别让模型对着空气说话
    if not retrieved:
        raise ServiceError("知识库中暂无可检索的内容, 请先上传文档")

    # 步骤3: 图谱检索
    graph_triples: list[dict] = []
    if use_graph:
        graph_triples = graph_search.graph_retrieve(db, kb_id, rewritten, top_k=4)["triples"]

    # 步骤4: 重建会话历史, 使用rag版的提示词
    ctx = build_context(db, session_id, user_id)
    ctx["messages"][0] = {"role": "system", "content": rag_service.RAG_SYSTEM_PROMPT}

    # 步骤5: 将资料拼进新问题里(图谱线索在前, 向量资料居中, 问题始终要放到结尾)
    parts = []
    if graph_triples:
        parts.append(
            f"【知识图谱线索】(实体间的已知关系)\n{graph_search.build_graph_context({'triples': graph_triples})}")
    parts.append(f"参考资料如下:\n\n{rag_service.build_rag_context(retrieved)}")
    parts.append(f"我的问题: {content}")
    ctx["messages"].append({"role": "user", "content": "\n\n".join(parts)})

    # 步骤6: 引用来源做预览截断
    references = [
        {
            "docName": r["docName"],  # 来自哪个文档
            "chunkIndex": r["chunkIndex"],  # 第几块
            "score": r["score"],  # 相似度分数
            "preview": (r["content"][:rag_service.PREVIEW_CHARS] + "...")
            if len(r["content"]) > rag_service.PREVIEW_CHARS else r["content"],
        }
        for r in retrieved
    ]

    return ctx, references, rewritten, graph_triples


def ask(db: Session, session_id: int, user_id: int, content: str, temperature: float | None = None,
        use_tools: bool = False, kb_id: int | None = None, use_graph: bool = False) -> dict:
    """
    对话内核: 一轮完整对话(组装上下文 -> 调用模型 -> 双写消息 -> 收尾)
    """
    # 步骤1: 组装上下文 + 拼上新问题
    # 拼接好之后messages长这样: [system, 历史回答..., 本轮新问题]

    references = []  # 引用来源: 只有RAG模式才有数据, 其他模型永远都是空列表
    if kb_id:
        # rag模式: 检索知识库注入资料
        ctx, references, _, _ = prepare_rag_context(db, session_id, user_id, content, kb_id,
                                                    use_graph=use_graph)
    else:
        ctx = build_context(db, session_id, user_id)
        # 工具模式: 把0号位的提示词换成工具版的叮嘱
        if use_tools:
            ctx["messages"][0] = {"role": "system", "content": CHAT_SYSTEM_PROMPT}
        ctx["messages"].append({"role": "user", "content": content})  # 新问题永远要排在最后

    # 步骤2: 调用模型(三条路三选一)
    tool_trace = []  # 工具证据链: 工具模式才有货, 纯对话永远是空列表
    if kb_id:
        # RAG路: 走纯对话模型
        kwargs = {"thinking": False}
        if temperature is not None:
            kwargs["temperature"] = temperature  # 前端带了温度参数才覆盖默认参数
        result = llm_client.chat(ctx["messages"], **kwargs)
        answer, usage, elapsed = result["content"], result["usage"], result["elapsed_ms"]
    elif use_tools:
        # 工具路: 交给循环引擎
        tool_kwargs = {}
        if temperature is not None:
            tool_kwargs["temperature"] = temperature  # 前端带了温度参数才覆盖默认参数
        r = tool_agent.run_tool_loop(ctx["messages"], **tool_kwargs)
        answer, usage, elapsed = r["content"], r["usage"], r["elapsed_ms"]
        tool_trace = r["trace"]
    else:
        # 纯对话路
        kwargs = {"thinking": False}
        if temperature is not None:
            kwargs["temperature"] = temperature  # 前端带了温度参数才覆盖默认参数
        result = llm_client.chat(ctx["messages"], **kwargs)
        answer, usage, elapsed = result["content"], result["usage"], result["elapsed_ms"]

    # 步骤3: 落盘(用户消息+AI的回复消息同事务原子写入;大模型调用失败则零写入)
    # 工具中间过程(点菜单/ToolMessage)不落库--历史重建仍然只有user/assistant
    save_round(db, session_id, user_id, content, answer, tokens=usage["total_tokens"])

    return {
        "reply": answer,  # 模型的回答正文
        "usage": usage,  # token账单(进/出/合计/思考)
        "context": ctx["stats"],  # 上下文统计
        "elapsedMs": elapsed,  # 耗时; 服务层蛇形命名在这里转换成前端习惯的驼峰命名
        "toolTrace": tool_trace,  # 工具证据链(哪一轮调用了什么工具、结果如何;纯对话为空)
        "references": references,  # 引用来源(RAG模式返回命中的知识块, 其他模式为空)
    }


def delete_session(db: Session, session_id: int, user_id: int) -> int:
    """
    删除会话(级联删除全部消息, 同一事务内完成)
    """
    session = _get_owned_session(db, session_id, user_id)

    # 先删该会话的全部消息
    db.execute(delete(ChatMessage).where(ChatMessage.session_id == session_id))
    # 再删整个会话容器
    db.delete(session)
    db.commit()  # 一个事务里提交, 要么全部删完, 要么什么都不发生

    return session.id
