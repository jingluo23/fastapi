import request from "@/utils/request"

// 运行元信息: 默认起始地址/视口/轮数/危险词/演示账号是否就绪(不返回真实凭据)
export function getCuMeta() {
    return request({
        url: '/api/cu/meta',
        method: 'get'
    })
}

// 发起任务: 后端建单后立刻返回, 计划与执行由后台线程/轮询推进
export function startCuTask(data) {
    return request({
        url: '/api/cu/tasks',
        method: 'post',
        data
    })
}

// 任务列表: 只回任务头, 最新在前
export function listCuTasks(params) {
    return request({
        url: '/api/cu/tasks',
        method: 'get',
        params
    })
}

// 任务详情: 任务头 + 完整步骤时间线
export function getCuTask(taskId) {
    return request({
        url: `/api/cu/tasks/${taskId}`,
        method: 'get'
    })
}

// 审批危险动作: approved=true批准 / false拒绝
export function approveCuTask(taskId, data) {
    return request({
        url: `/api/cu/tasks/${taskId}/approve`,
        method: 'post',
        data
    })
}

// 续跑: 从 last_url + storage_state 接着跑失败/断线的任务
export function resumeCuTask(taskId) {
    return request({
        url: `/api/cu/tasks/${taskId}/resume`,
        method: 'post'
    })
}

// 截图地址: 数据库存相对 file 根目录的 cu/... 路径, 前端统一拼 /media
export function mediaUrl(path) {
    if (!path) return ''
    return import.meta.env.VITE_APP_BASE_API + '/media/' + path
}
