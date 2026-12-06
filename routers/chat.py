"""
AI对话路由
作用: 对话模块的五个接口 -- 会话增删查 + 消息历史 + 提问
"""
import json

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from starlette.responses import StreamingResponse

from core.deps import get_current_user
from db.session import get_db
from schemas.chat import AskBody
from schemas.common import ajax_success, to_ajax
from services import chat_service, llm_client, mcp_agent, tool_agent

router = APIRouter(prefix="/api/chat", dependencies=[Depends(get_current_user)])


@router.post("", summary="新建会话")
def create_session(db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    return ajax_success(data=chat_service.create_session(db, login_user["userId"]))


@router.get("/list", summary="我的会话列表")
def list_sessions(db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    return ajax_success(data=chat_service.list_sessions(db, login_user["userId"]))


@router.get("/{session_id}/messages", summary="会话消息历史")
def get_messages(session_id: int, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    return ajax_success(data=chat_service.get_messages(db, session_id, login_user["userId"]))


@router.post("/{session_id}/ask", summary="提问(非流式)")
def ask(session_id: int, body: AskBody, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    return ajax_success(
        data=chat_service.ask(db, session_id, login_user["userId"], body.content, temperature=body.temperature,
                              use_tools=body.use_tools))


def _sse(payload: dict) -> str:
    """
    dict -> 一帧SSE文本
    """
    # data前缀 + JSON正文 + 空行(\n\n)收尾" = SSE协议里的规定的一个完整帧
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/{session_id}/stream")
def ask_stream(session_id: int, body: AskBody, db: Session = Depends(get_db),
               login_user: dict = Depends(get_current_user)):
    """
    流式提问: SSE协议
    """
    user_id = login_user["userId"]
    # 开流前: 归属校验+组装上下文(这一步如果抛出了异常, 走统一异常处理返回JSON)
    # 按工具菜单来源三选一: none纯对话 / local本地工具 / mcp远程mcp工具

    references = None  # 引用来源来表, 引用来源单独带走
    rewritten = None  # 改写后的检索问题
    graph_triples = None  # 图谱线索三元组

    if body.kb_id:
        # RAG模式
        ctx, references, rewritten, graph_triples = chat_service.prepare_rag_context(db, session_id, user_id,
                                                                                     body.content, body.kb_id,
                                                                                     use_graph=body.use_graph)
    elif body.tool_mode == "mcp":
        # mcp模式
        ctx = chat_service.prepare_mcp_context(db, session_id, user_id, body.content)
    elif body.tool_mode == "local":
        # 本地工具模式
        ctx = chat_service.prepare_tool_context(db, session_id, user_id, body.content)
    elif body.tool_mode == "none":
        # 纯对话模式
        ctx = chat_service.build_context(db, session_id, user_id)
        ctx["messages"].append({"role": "user", "content": body.content})

    def sse():
        # 内部生成器: 流开启之后, 帧的转发与落盘全部都在这里发生
        sent = []  # 接口层也攒一份已发送的内容: 当客户端断开时, 半截内容从这里拿

        try:
            if body.kb_id:
                # RAG模式: 第一帧先发引用来源(前端渲染引用卡片)
                # 之后走纯对话流
                rag_kwargs = {"thinking": False}
                if body.temperature is not None:
                    rag_kwargs["temperature"] = body.temperature  # 前端带了温度参数才覆盖默认参数

                # 改写帧: 把实际拿去检索的问题先亮给前端看
                # 只在真的发生了改写, 才发
                if rewritten and rewritten != body.content:
                    yield _sse({"rewrite": rewritten})

                # 图谱线索帧: 开了图谱增强并且在图上拿到了对应的结果, 此时先把三元组亮出来
                if graph_triples:
                    yield _sse({"graph": graph_triples})

                # 引用帧
                yield _sse({"references": references})
                for item in llm_client.chat_stream(ctx["messages"], **rag_kwargs):
                    if item["type"] == "delta":
                        sent.append(item["content"])
                        yield _sse({"delta": item["content"]})
                    elif item["type"] == "done":
                        # 正常结束: 完整落盘(带账单), 发送结束帧
                        chat_service.save_round(db, session_id, user_id, body.content, item["content"],
                                                tokens=item["usage"]["total_tokens"])
                        yield _sse({"done": True, "usage": item["usage"]})
                    elif item["type"] == "interrupted":
                        # 服务器断流: 发送错误帧
                        chat_service.save_round(db, session_id, user_id, body.content, item["content"],
                                                interrupted=True)
                        yield _sse({"error": item["error"] + ", 已保留部分回答"})  # 错误帧
            elif body.tool_mode == "mcp":
                # mcp模式: 走同步桥搬运的mcp工具循环流
                tool_kwargs = {"temperature": body.temperature} if body.temperature is not None else {}
                for item in mcp_agent.run_mcp_tool_loop_stream_bridge(ctx["messages"], **tool_kwargs):
                    if item["type"] == "delta":
                        sent.append(item["content"])
                        yield _sse({"delta": item["content"]})  # 增量帧: 打字机吐一段
                    elif item["type"] == "tool":
                        # 工具实况帧: 前端拿它渲染(source=工具来源, mcp引擎才会带, 转发时别弄丢)
                        yield _sse({"tool": {"name": item["name"], "args": item["args"], "result": item["result"],
                                             "source": item.get("source", "")}})
                    elif item["type"] == "done":
                        # 正常结束: 完整落盘(带账单), 发送结束帧
                        chat_service.save_round(db, session_id, user_id, body.content, item["content"],
                                                tokens=item["usage"]["total_tokens"])
                        yield _sse({"done": True, "usage": item["usage"]})
                    elif item["type"] == "error":
                        # 熔断(步数超限): 半截内容照常落库(标记终端), 发送错误帧
                        chat_service.save_round(db, session_id, user_id, body.content, "".join(sent), interrupted=True)
                        yield _sse({"error": item["error"]})
            elif body.tool_mode == "local":
                # 工具模式: 走工具循环流
                tool_kwargs = {"temperature": body.temperature} if body.temperature is not None else {}
                for item in tool_agent.run_tool_loop_stream(ctx["messages"], **tool_kwargs):
                    if item["type"] == "delta":
                        sent.append(item["content"])
                        yield _sse({"delta": item["content"]})  # 增量帧: 打字机吐一段
                    elif item["type"] == "tool":
                        # 工具实况帧: 前端拿它渲染
                        yield _sse({"tool": {"name": item["name"], "args": item["args"], "result": item["result"]}})
                    elif item["type"] == "done":
                        # 正常结束: 完整落盘(带账单), 发送结束帧
                        chat_service.save_round(db, session_id, user_id, body.content, item["content"],
                                                tokens=item["usage"]["total_tokens"])
                        yield _sse({"done": True, "usage": item["usage"]})
                    elif item["type"] == "error":
                        # 熔断(步数超限): 半截内容照常落库(标记终端), 发送错误帧
                        chat_service.save_round(db, session_id, user_id, body.content, "".join(sent), interrupted=True)
                        yield _sse({"error": item["error"]})
            else:
                # 纯对话模式
                # 前端如果带了温度参数就透传给模型(没带的话就走服务层默认)
                stream_kwargs = {"thinking": False}
                if body.temperature is not None:
                    stream_kwargs["temperature"] = body.temperature  # 前端带了温度参数才覆盖默认参数
                    for item in llm_client.chat_stream(ctx["messages"], **stream_kwargs):
                        if item["type"] == "delta":
                            sent.append(item["content"])
                            yield _sse({"delta": item["content"]})
                        elif item["type"] == "done":
                            # 正常结束: 完整落盘(带账单), 发送结束帧
                            chat_service.save_round(db, session_id, user_id, body.content, item["content"],
                                                    tokens=item["usage"]["total_tokens"])
                            yield _sse({"done": True, "usage": item["usage"]})
                        elif item["type"] == "interrupted":
                            # 服务器断流: 发送错误帧
                            chat_service.save_round(db, session_id, user_id, body.content, item["content"],
                                                    interrupted=True)
                            yield _sse({"error": item["error"] + ", 已保留部分回答"})  # 错误帧
        except llm_client.LLMServiceError as e:
            # 流已经打开, 统一JSON回不去了, 用error帧把人话带给前端
            yield _sse({"error": e.message})
        except GeneratorExit:
            # 客户端断开(点击停止按钮或者关闭页面): 尽力而为的将半截内容保存进数据库中并且安静退出
            chat_service.save_round(db, session_id, user_id, body.content, "".join(sent), interrupted=True)
            raise

    return StreamingResponse(sse(), media_type="text/event-stream")


@router.delete("/{session_id}", summary="删除会话")
def delete_session(session_id: int, db: Session = Depends(get_db), login_user: dict = Depends(get_current_user)):
    return to_ajax(chat_service.delete_session(db, session_id, login_user["userId"]))
