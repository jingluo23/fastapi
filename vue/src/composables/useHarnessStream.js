// Harness智能体运行时流式任务组合式函数
// 作用: 封装"首发/审批/续跑"三条流式通道, 智能体运行时工作台的核心神经
// 与useTeamStream同款骨架(fetch+SSE手解析+AbortController急停), 区别有三:
// 1.三个方法对应三个接口: run首发开档 / approve审批复活 / resume断点续跑
// 2.帧协议九种: harness工具清单 / agent轮次 / tool工具实况 / approval审批单 /
//   approvalDone审批回执 / delta回答增量 / waiting等签字 / done交账 / error出错
// 3.waiting不是失败: 图停在审批闸门等用户点"批准/拒绝", 检查点已存档
import {ref} from 'vue'
import {getToken} from "@/utils/auth.js";

export function useHarnessStream(onFrame, onDone, onError) {
    //onFrame统一收前六种过程帧(回调里自己按kind分发, 页面代码更聚拢)
    const running = ref(false) //流执行中标志(按钮切换/历史回看禁用)
    let controller = null

    //停止流: 正在跑的任务立刻断流(后端不落failed, 状态保留可"继续执行")
    const stop = () => {
        if (controller) controller.abort()
    }

    //三条通道共用的"发请求-收流-切帧"引擎
    //url: 接口地址; body: 请求体
    const _stream = async (url, body) => {
        controller = new AbortController() //每次开流造一个新的急停按钮(旧的作废)
        running.value = true //状态切换成"执行中"

        try {
            const resp = await fetch(url, {
                method: 'post', headers: {
                    "Content-Type": "application/json", 'Authorization': 'Bearer ' + getToken()
                },
                body: JSON.stringify(body),
                signal: controller.signal //急停开关接到请求上
            })
            const contentType = resp.headers.get('content-type') || ''
            if (!contentType.includes('text/event-stream')) {
                //开流失败(统一JSON回来了, 如任务不存在/状态不对): 直接取msg字段当人话错误显示
                const errBody = await resp.json();
                onError && onError(errBody.msg || '请求失败')
                return
            }
                        //流读取器: 与useTeamStream同款"帧缓冲-切帧"手法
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
                                        //九帧分发, 与后端routers/harness.py的帧口径一一对应
                    if ('harness' in payload) {
                        //工具清单帧(第一帧): {tools[]}带敏感标记, 页面拿它画工具条
                        onFrame && onFrame({kind: 'harness', ...payload.harness})
                    } else if ('agent' in payload) {
                        //轮次帧: {roundNo}新一轮思考, 页面画一张思考卡
                        onFrame && onFrame({kind: 'agent', ...payload.agent})
                    } else if ('tool' in payload) {
                        //工具实况帧: {roundNo, name, args, result, sensitive}一道菜出锅
                        onFrame && onFrame({kind: 'tool', ...payload.tool})
                    } else if ('approval' in payload) {
                        //审批单帧: {roundNo, toolCalls[]}图停在闸门前, 页面亮审批卡
                        onFrame && onFrame({kind: 'approval', ...payload.approval})
                    } else if ('approvalDone' in payload) {
                        //审批回执帧: {roundNo, approved, reason}人的决定已生效
                        onFrame && onFrame({kind: 'approvalDone', ...payload.approvalDone})
                    } else if ('delta' in payload) {
                        //回答增量帧: 打字机吐一段
                        onFrame && onFrame({kind: 'delta', delta: payload.delta})
                    } else if (payload.waiting) {
                        //等签字帧: 流到此为止, 任务停在审批闸门(不算失败)
                        //taskId必带: 审批时要凭它调approve接口(此刻还没收到done帧)
                        onFrame && onFrame({kind: 'waiting', taskId: payload.taskId,
                                            usage: payload.usage, elapsedMs: payload.elapsedMs})
                    } else if (payload.done) {
                        //结束帧: {usage, taskId, elapsedMs}交总账
                        onDone && onDone(payload)
                    } else if ('error' in payload) {
                        //错误帧: 交人话
                        onError && onError(payload.error)
                    }
                }
            }
        } catch (e) {
            //用户点击'停止'按钮, 属于操作不属于故障, 直接静默放行
            if (e.name !== 'AbortError') {
                onError && onError('网络异常: ' + e.message)
            }
        } finally {
            //无论成功/失败/被停都收尾: 状态复位, 销毁急停按钮
            running.value = false
            controller = null
        }
    }
        //首发开档: 新任务交给运行时
    const run = (task) => _stream(`/base/api/harness/run`, {task})

    //审批: 批准/拒绝后图从闸门复活接着跑
    const approve = (taskId, approved, reason) => _stream(`/base/api/harness/approve`, {taskId, approved, reason: reason || ''})

    //断点续跑: 凭存档卡号翻检查点(停在闸门的重新弹审批卡, 停在半路的接着跑)
    const resume = (taskId) => _stream(`/base/api/harness/resume`, {taskId})

    return {running, run, approve, resume, stop}
}