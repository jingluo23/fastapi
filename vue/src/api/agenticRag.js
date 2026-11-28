import request from "@/utils/request";

// 智能检索历史列表: 轨迹与回答随行带出, 点击历史直接重画工作台
export function listTasks() {
    return request({
        url: '/api/agentic-rag/tasks',
        method: 'get'
    })
}