// 智能检索流式组合式函数
// 作用: 封装 POST /api/agentic-rag/run 的 SSE 读取与帧分发
// 帧协议八种: meta知识库清单 / analyze分析 / retrieve检索 / grade评估 / rewrite改写 /
//            delta回答增量 / done完成 / error错误
import {ref} from 'vue'
import {getToken} from "@/utils/auth.js";

export function useAgenticRagStream(onFrame, onDone, onError) {
    // 流执行中标志: 按钮切换与历史回看禁用
    const running = ref(false)
    let controller = null

    // 停止流: 中止请求, 后端会把任务标记为失败并保留半截答案
    const stop = () => {
        if (controller) controller.abort()
    }

    // 发起一次智能检索
    // question: 用户问题; kbIds: 选中的知识库ID列表(空数组表示自动选库)
    const run = async (question, kbIds) => {
        controller = new AbortController()
        running.value = true

        try {
            const resp = await fetch(`/base/api/agentic-rag/run`, {
                method: 'post',
                headers: {
                    "Content-Type": "application/json",
                    'Authorization': 'Bearer ' + getToken()
                },
                body: JSON.stringify({question, kbIds}),
                signal: controller.signal
            })
            const contentType = resp.headers.get('content-type') || ''
            if (!contentType.includes('text/event-stream')) {
                // 开流失败(统一JSON回来了): 取 msg 字段作为错误提示
                const errBody = await resp.json()
                onError && onError(errBody.msg || '请求失败')
                return
            }

            // SSE 读取: 帧缓冲按空行切分, 与 useHarnessStream 同款手法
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
                    if ('meta' in payload) {
                        // 首帧: 可用知识库清单
                        onFrame && onFrame({kind: 'meta', ...payload.meta})
                    } else if ('analyze' in payload) {
                        // 分析帧: 是否检索/选中库/首轮查询
                        onFrame && onFrame({kind: 'analyze', ...payload.analyze})
                    } else if ('retrieve' in payload) {
                        // 检索帧: 本轮查询与证据列表
                        onFrame && onFrame({kind: 'retrieve', ...payload.retrieve})
                    } else if ('grade' in payload) {
                        // 评估帧: 资料是否足够
                        onFrame && onFrame({kind: 'grade', ...payload.grade})
                    } else if ('rewrite' in payload) {
                        // 改写帧: 下一轮查询
                        onFrame && onFrame({kind: 'rewrite', ...payload.rewrite})
                    } else if ('delta' in payload) {
                        // 回答增量帧
                        onFrame && onFrame({kind: 'delta', delta: payload.delta})
                    } else if (payload.done) {
                        // 完成帧: 交总账与任务ID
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