import request from "@/utils/request";

// 每个函数对应后端 routers/agent.py 的一个接口, 字段名与后端schema约定一致
// (任务执行走useAgentStream的fetch流, 不走这里的axios封装——SSE流axios接不住)

//任务历史列表: plan/result随行带出, 点开历史直接重画时间线(后端按id倒序, 最新委托排最前)
export function listTasks() {
    return request({
        url: '/api/agent/tasks',
        method: 'get'
    })
}