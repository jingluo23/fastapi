import request from "@/utils/request";

// 上传图片: FormData 提交, 后端按文件内容校验格式
export function uploadImage(file) {
    const form = new FormData()
    form.append('file', file)
    return request({
        url: '/api/image/upload',
        method: 'post',
        data: form,
        headers: {'Content-Type': 'multipart/form-data'}
    })
}

// 图片资产列表: 支持 pageNum/pageSize/assetType
export function listAssets(params) {
    return request({
        url: '/api/image/assets',
        method: 'get',
        params
    })
}

// 看图问答: assetId + question + detail
export function understandImage(data) {
    return request({
        url: '/api/image/understand',
        method: 'post',
        data
    })
}

// 发起文生图: 返回 pending 任务
export function generateImage(data) {
    return request({
        url: '/api/image/generate',
        method: 'post',
        data
    })
}

// 生成任务列表
export function listTasks(params) {
    return request({
        url: '/api/image/tasks',
        method: 'get',
        params
    })
}

// 生成任务详情: 轮询用
export function getTask(taskId) {
    return request({
        url: `/api/image/tasks/${taskId}`,
        method: 'get'
    })
}

// 媒体地址: 数据库存相对路径, 前端拼 /media
export function mediaUrl(path) {
    if (!path) return ''
    return import.meta.env.VITE_APP_BASE_API + '/media/' + path
}