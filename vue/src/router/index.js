import {createRouter, createWebHistory} from 'vue-router'
//导入布局组件
import Layout from '@/views/layout'

//路由配置
export const constantRouters = [
    {
        path: '/:pathMatch(.*)*',
        component: () => import('@/views/404.vue'),
        hidden: true
    },
    {
        path: "/login",
        component: () => import('@/views/login.vue'),
        hidden: true
    },
    {
        path: "/register",
        component: () => import('@/views/register.vue'),
        hidden: true
    },
    {
        path: '/',
        component: Layout,
        //重定向到路由 index
        redirect: 'index',
        children: [
            {
                path: 'index',
                component: () => import('@/views/system/index'),
                name: 'Index',
                meta: {title: '首页', icon: '首页'}
            }
        ]
    },
    {
        path: '/profile',
        component: Layout,
        hidden: true,
        children: [
            {
                path: 'index',
                component: () => import('@/views/system/user/profile'),
                name: 'Profile',
                meta: {title: '个人中心'}
            }
        ]
    },
    {
        path: '/user',
        component: () => import('@/views/userPage/index.vue'),
        redirect: '/user/home',
        hidden: true,
        children: [
            {
                path: 'home',
                component: () => import('@/views/userPage/home.vue'),
                hidden: true
            },
            {
                path: 'self',
                component: () => import('@/views/system/user/profile'),
                hidden: true
            },
        ]
    }
]

//创建路由器实例
const router = createRouter({
    history: createWebHistory(),
    routes: constantRouters,
    scrollBehavior(to, from, savedPosition) {
        //滚动行为配置: 控制路由切换时的页面滚动位置
        if (savedPosition) {
            //如果有保存的位置, 恢复到之前的位置
            return savedPosition
        }
        //否则滚动到顶部
        return {top: 0}
    }
})

export default router
