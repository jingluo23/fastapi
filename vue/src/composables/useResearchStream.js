// DeepResearch 流式组合式函数
// 作用: 封装 POST /api/research/run 的 SSE 读取与帧分发
// 帧协议八种: plan规划 / collect采集 / read精读 / reflect反思 /
//            write开始写作 / delta写作增量 / done完成 / error错误
import {ref} from 'vue'
import {getToken} from "@/utils/auth.js";

export function useResearchStream(onFrame, onDone, onError) {
    // 流执行中标志: 按钮切换与历史回看禁用
    const running = ref(false)
    let controller = null

    // 停止流: 中止请求, 后端会把任务标记为失败
    const stop = () => {
        if (controller) controller.abort()
    }

    // 发起一次研究
    // topic: 研究主题
    const run = async (topic) => {
        controller = new AbortController()
        running.value = true

        try {
            const resp = await fetch(`/base/api/research/run`, {
                method: 'post',
                headers: {
                    "Content-Type": "application/json",
                    'Authorization': 'Bearer ' + getToken()
                },
                body: JSON.stringify({topic}),
                signal: controller.signal
            })
            const contentType = resp.headers.get('content-type') || ''
            if (!contentType.includes('text/event-stream')) {
                // 开流失败(统一JSON回来了): 取 msg 字段作为错误提示
                const errBody = await resp.json()
                onError && onError(errBody.msg || '请求失败')
                return
            }

            // SSE 读取: 帧缓冲按空行切分, 与 useSearchStream 同款手法
            const reader = resp.body.getReader()
            const decoder = new TextDecoder('utf-8')
            let buffer = ''

            while (true) {
                const {done, value} = await reader.read()
                if (done) break
                buffer += decoder.decode(value, {stream: true})
                const frames = buffer.split('\n\n')
                buffer = frames.pop()
                for (const frame of frames) {
                    if (!frame.startsWith('data: ')) continue
                    const payload = JSON.parse(frame.slice(6))
                    if ('plan' in payload) {
                        // 规划帧: 报告标题与章节大纲
                        onFrame && onFrame({kind: 'plan', ...payload.plan})
                    } else if ('collect' in payload) {
                        // 采集帧: 轮次/章节/检索词/候选网页
                        onFrame && onFrame({kind: 'collect', ...payload.collect})
                    } else if ('read' in payload) {
                        // 精读帧: 章节材料的成败与字数
                        onFrame && onFrame({kind: 'read', ...payload.read})
                    } else if ('reflect' in payload) {
                        // 反思帧: 缺口清单与原因
                        onFrame && onFrame({kind: 'reflect', ...payload.reflect})
                    } else if ('write' in payload) {
                        // 开始写作帧: 当前章节
                        onFrame && onFrame({kind: 'write', ...payload.write})
                    } else if ('delta' in payload) {
                        // 写作增量帧: 带章节序号与正文增量
                        onFrame && onFrame({kind: 'delta', ...payload.delta})
                    } else if (payload.done) {
                        // 完成帧: 报告全文/来源/账单/任务ID
                        onDone && onDone(payload)
                    } else if ('error' in payload) {
                        // 错误帧
                        onError && onError(payload.error)
                    }
                }
            }
        } catch (e) {
            // 用户点击停止属于正常操作, 不提示
            if (e.name !== 'AbortError') {
                onError && onError('网络异常: ' + e.message)
            }
        } finally {
            running.value = false
            controller = null
        }
    }

    return {running, run, stop}
}