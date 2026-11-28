//AI流式对话组合式函数
// 作用: 封装"发送-收流-停止"三项能力, 聊天页的核心神经
import {ref} from 'vue'
import {getToken} from "@/utils/auth.js";

export function useChatStream(onDelta, onDone, onError, onTool, onReferences, onRewrite, onGraph) {
    //onDelta/onDone/onError/onTool/onReferences/onRewrite/onGraph 对应:
    // 增量文本/账单/人话错误/工具调用实况/引用来源/改写后的问题/图谱线索三元组(阶段09)
    const streaming = ref(false)
    let controller = null

    //停止生成: 正在进行的输出立刻断流
    const stop = () => {
        if (controller) controller.abort()
    }

    //发送问题(流式)
    //第6参useGraph(阶段09): 图谱增强开关, 只在kbId存在(选了知识库)时才有意义
    const send = async (sessionId, content, temperature, toolMode, kbId, useGraph) => {
        controller = new AbortController() //每次发送造一个新的急停按钮(旧的作废)
        streaming.value = true //状态切换成"生成中", 按钮跟着切换


        try {
            //请求体: 按需组装-kbId存在时(有值的时候)才带上
            const body = {content, temperature, toolMode}
            if (kbId) {
                body.kbId = kbId
                //图谱增强只在RAG模式下附带(没选库时开关本身就不可用)
                if (useGraph) body.useGraph = true
            }

            // /base是vite开发代理前缀, 会被转发到本地后端
            const resp = await fetch(`/base/api/chat/${sessionId}/stream`, {
                method: 'post', headers: {
                    "Content-Type": "application/json", 'Authorization': 'Bearer ' + getToken()
                },
                body: JSON.stringify(body),
                signal: controller.signal //急停开关接到请求上
            })
            const contentType = resp.headers.get('content-type') || ''
            if (!contentType.includes('text/event-stream')) {
                //开流失败(统一JSON回来了): 直接取msg字段当人话错误显示
                const errBody = await resp.json();
                onError && onError(errBody.msg || '请求失败')
                return
            }

            //流读取器
            const reader = resp.body.getReader()
            const decoder = new TextDecoder('utf-8');
            let buffer = '' //帧缓冲: 攒不够的一整帧放在这里

            while (true) {
                const {done, value} = await reader.read()
                if (done) break
                buffer += decoder.decode(value, {stream: true})
                const frames = buffer.split('\n\n')
                buffer = frames.pop()
                for (const frame of frames) {
                    if (!frame.startsWith('data: ')) continue
                    const payload = JSON.parse(frame.slice(6))
                    //五帧分发, 与后端契约一一对应
                    if ('delta' in payload) {
                        onDelta && onDelta(payload.delta) //增量帧: 打字机吐一段
                    } else if ('rewrite' in payload) {
                        //改写帧: 后端实际拿去检索的独立完整问题
                        onRewrite && onRewrite(payload.rewrite)
                    } else if ('graph' in payload) {
                        //图谱线索帧(阶段09): 图上摸到的三元组列表(谁--关系-->谁)
                        onGraph && onGraph(payload.graph)
                    } else if ('references' in payload) {
                        //引用来源帧
                        onReferences && onReferences(payload.references)
                    } else if ('tool' in payload) {
                        //工具实况帧: AI正在调用什么工具/参数/结果--页面拿它渲染工具卡片
                        onTool && onTool(payload.tool)
                    } else if (payload.done) {
                        onDone && onDone(payload.usage) //结束帧: 交账单
                    } else if ('error' in payload) {
                        onError && onError(payload.error) //错误帧: 交人话
                    }
                }
            }
        } catch (e) {
            // 用户点击'停止'按钮, 属于操作不属于故障, 直接静默放行
            if (e.name !== 'AbortError') {
                onError && onError('网络异常: ' + e.message)
            }
        } finally {
            //无论成功/失败/被停都收尾: 状态复位, 销毁急停按钮
            streaming.value = false
            controller = null
        }

    }
    return {streaming, send, stop}

}