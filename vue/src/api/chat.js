import request from "@/utils/request";

//新建会话: 后端建一个空花花, 返回{ id, title, ..... }
export function createSession() {
    return request({
        url: '/api/chat',
        method: 'post'
    })
}

//我的会话列表: 当前登录用户的全部会话, 按最后活跃时间倒序排序
export function listSessions() {
    return request({
        url: '/api/chat/list',
        method: 'get'
    })
}

//会话消息历史: 拿某个会话的全部消息
export function getMessages(sessionId) {
    return request({
        url: '/api/chat/' + sessionId + '/messages',
        method: 'get'
    })
}

//提问(非流式)
export function ask(sessionId, content) {
    return request({
        url: '/api/chat/' + sessionId + '/ask',
        method: 'post',
        data: {content: content} //字段名与后端AskBody约定一致
    })
}

//会话消息历史: 拿某个会话的全部消息
export function deleteSession(sessionId) {
    return request({
        url: '/api/chat/' + sessionId,
        method: 'delete'
    })
}