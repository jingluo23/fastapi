import request from "@/utils/request";

// 上传音频: FormData 提交, 后端归一化成 16k WAV
export function uploadAudio(file) {
    const form = new FormData()
    form.append('file', file)
    return request({
        url: '/api/audio/upload',
        method: 'post',
        data: form,
        headers: {'Content-Type': 'multipart/form-data'}
    })
}

// 音频资产列表
export function listAssets(params) {
    return request({
        url: '/api/audio/assets',
        method: 'get',
        params
    })
}

// 发起转写: assetId
export function transcribe(data) {
    return request({
        url: '/api/audio/transcribe',
        method: 'post',
        data
    })
}

// 发起合成: text + voiceId
export function synthesize(data) {
    return request({
        url: '/api/audio/synthesize',
        method: 'post',
        data
    })
}

// 语音任务列表
export function listTasks(params) {
    return request({
        url: '/api/audio/tasks',
        method: 'get',
        params
    })
}

// 语音任务详情: 轮询用
export function getTask(taskId) {
    return request({
        url: `/api/audio/tasks/${taskId}`,
        method: 'get'
    })
}

// 媒体地址: 数据库存相对路径, 前端拼 /media
export function mediaUrl(path) {
    if (!path) return ''
    return import.meta.env.VITE_APP_BASE_API + '/media/' + path
}

// 生成会议纪要: taskId
export function generateMinutes(data) {
    return request({
        url: '/api/audio/minutes',
        method: 'post',
        data
    })
}