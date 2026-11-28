import request from "@/utils/request";

// 每个函数对应后端 routers/team.py 的一个接口, 字段名与后端schema约定一致
// (任务执行走useTeamStream的fetch流, 不走这里的axios封装——SSE流axios接不住)

//团队任务历史列表: transcript/result随行带出, 点开历史直接重画协作时间线(后端按id倒序, 最新委托排最前)
export function listTasks() {
    return request({
        url: '/api/team/tasks',
        method: 'get'
    })
}