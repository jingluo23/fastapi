// 多智能体团队流式任务组合式函数
// 作用: 封装"发起任务-收流-停止"三项能力, 多智能体工作台的核心神经
// 与useAgentStream同款骨架(fetch+SSE手解析+AbortController急停), 区别是帧协议六种:
// team团队名单 / route派单 / member工人完工 / delta报告增量 / done结束 / error错误
import {ref} from 'vue'
import {getToken} from "@/utils/auth.js";

export function useTeamStream(onTeam, onRoute, onMember, onDelta, onDone, onError) {
    //六个回调对应后端六种帧, 工作台页面拿它们逐步点亮协作时间线
    const running = ref(false) //任务执行中标志(按钮切换/历史回看禁用)
    let controller = null

    //停止任务: 正在协作的团队流程立刻断流(后端会尽力把半截内容落库)
    const stop = () => {
        if (controller) controller.abort()
    }

    //发起团队任务(流式)
    //task: 任务描述; temperature可选(不传走后端默认0.7, 主要作用于最终报告)
    const run = async (task, temperature) => {
        controller = new AbortController() //每次任务造一个新的急停按钮(旧的作废)
        running.value = true //状态切换成"执行中"

        try {
            //请求体: task必带; 温度显式传了才带上(undefined/null都不带)
            const body = {task}
            if (temperature !== undefined && temperature !== null) body.temperature = temperature

            // /base是vite开发代理前缀, 会被转发到本地后端
            const resp = await fetch(`/base/api/team/run`, {
                method: 'post', headers: {
                    "Content-Type": "application/json", 'Authorization': 'Bearer ' + getToken()
                },
                body: JSON.stringify(body),
                signal: controller.signal //急停开关接到请求上
            })
            const contentType = resp.headers.get('content-type') || ''
            if (!contentType.includes('text/event-stream')) {
                //开流失败(统一JSON回来了, 如任务内容校验不过): 直接取msg字段当人话错误显示
                const errBody = await resp.json();
                onError && onError(errBody.msg || '请求失败')
                return
            }

            //流读取器: 与useAgentStream同款"帧缓冲-切帧"手法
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
                    //六帧分发, 与后端routers/team.py的帧口径一一对应
                    if ('team' in payload) {
                        //团队帧(第一帧): {workers[]}成员名单, 页面拿它画成员条
                        onTeam && onTeam(payload.team)
                    } else if ('route' in payload) {
                        //派单帧: {roundNo, next, instruction}调度员点将, 页面画一张派单卡
                        onRoute && onRoute(payload.route)
                    } else if ('member' in payload) {
                        //member完工帧: {roundNo, worker, content, trace[], elapsedMs}工人交作业
                        onMember && onMember(payload.member)
                    } else if ('delta' in payload) {
                        //报告增量帧: 撰写员的打字机吐一段
                        onDelta && onDelta(payload.delta)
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
    return {running, run, stop}

}