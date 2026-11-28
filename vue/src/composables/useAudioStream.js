//语音流式朗读组合式函数
// 作用: 连后端 WebSocket, 边收 PCM 边用 Web Audio 播放
import {ref} from 'vue'
import {getToken} from '@/utils/auth.js'

export function useAudioStream() {
    // 是否正在朗读
    const speaking = ref(false)
    let ws = null
    let ctx = null
    // 下一段音频的播放时刻
    let nextTime = 0
    // 半字节缓冲: PCM 是 16 位, 奇数长度要留到下一帧
    let leftover = new Uint8Array(0)

    // 把一块 PCM 转成 AudioBuffer 并排队播放
    const playPcm = (arrayBuffer) => {
        if (!ctx) return
        let bytes = new Uint8Array(arrayBuffer)
        // 拼上上一帧留下的半个采样
        if (leftover.length) {
            const merged = new Uint8Array(leftover.length + bytes.length)
            merged.set(leftover, 0)
            merged.set(bytes, leftover.length)
            bytes = merged
        }
        // 只取偶数长度, 奇数尾巴留到下一帧
        const usable = bytes.length - (bytes.length % 2)
        leftover = bytes.slice(usable)
        if (!usable) return
        // 16 位小端 -> Float32
        const pcm = new Int16Array(bytes.buffer, bytes.byteOffset, usable / 2)
        const float = new Float32Array(pcm.length)
        for (let i = 0; i < pcm.length; i++) {
            float[i] = pcm[i] / 32768
        }
        // DeepSeek 的 PCM 是 24kHz 单声道
        const buffer = ctx.createBuffer(1, float.length, 24000)
        buffer.copyToChannel(float, 0)
        const source = ctx.createBufferSource()
        source.buffer = buffer
        source.connect(ctx.destination)
        // 按顺序排队, 避免块与块之间重叠
        const start = Math.max(ctx.currentTime, nextTime)
        source.start(start)
        nextTime = start + buffer.duration
    }

    // 停止: 关连接、关音频上下文
    const stop = () => {
        if (ws) {
            try {
                ws.close()
            } catch (e) {
            }
            ws = null
        }
        if (ctx) {
            try {
                ctx.close()
            } catch (e) {
            }
            ctx = null
        }
        speaking.value = false
        nextTime = 0
        leftover = new Uint8Array(0)
    }

    // 开始朗读
    const start = async (text, voiceId = 'stella') => {
        stop()
        // 浏览器要求用户手势后才能起 AudioContext
        ctx = new (window.AudioContext || window.webkitAudioContext)()
        await ctx.resume()
        // 拼 WebSocket 地址: 开发环境走 /base 代理
        const base = import.meta.env.VITE_APP_BASE_API || ''
        let wsBase
        if (base.startsWith('http')) {
            wsBase = base.replace(/^http/, 'ws')
        } else {
            wsBase = (location.protocol === 'https:' ? 'wss:' : 'ws:') + '//' + location.host + base
        }
        const url = `${wsBase}/api/audio/tts/stream?token=${encodeURIComponent(getToken())}&voiceId=${voiceId}`
        ws = new WebSocket(url)
        ws.binaryType = 'arraybuffer'
        speaking.value = true
        ws.onopen = () => {
            ws.send(JSON.stringify({text}))
        }
        ws.onmessage = (event) => {
            if (typeof event.data === 'string') {
                const data = JSON.parse(event.data)
                if (data.event === 'error') {
                    console.error(data.message)
                    stop()
                } else if (data.event === 'finish') {
                    speaking.value = false
                }
                return
            }
            playPcm(event.data)
        }
        ws.onerror = () => {
            speaking.value = false
        }
        ws.onclose = () => {
            speaking.value = false
        }
    }

    return {speaking, start, stop}
}