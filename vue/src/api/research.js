import request from "@/utils/request";

// 研究报告历史列表: 大纲/轨迹/报告全文随行带出, 点击历史直接重画研究台
export function listTasks() {
    return request({
        url: '/api/research/tasks',
        method: 'get'
    })
}