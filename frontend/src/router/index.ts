import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

import { tokens } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { PORTAL } from '@/utils/portal'

const loginRoute: RouteRecordRaw = {
  path: '/login',
  name: 'login',
  component: () => import('@/views/LoginView.vue'),
}

const userRoutes: RouteRecordRaw[] = [
  {
    path: '/',
    component: () => import('@/layouts/AppLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      { path: '', name: 'dashboard', component: () => import('@/views/DashboardView.vue') },
      { path: 'chat', name: 'chat', component: () => import('@/views/ChatView.vue') },
      { path: 'assessment', name: 'assessment', component: () => import('@/views/AssessmentView.vue') },
      { path: 'plans', name: 'plans', component: () => import('@/views/PlansView.vue') },
      { path: 'trends', name: 'trends', component: () => import('@/views/TrendsView.vue') },
      { path: 'reports', name: 'reports', component: () => import('@/views/ReportsView.vue') },
      // 报告记录详情要排在 /reports/:id 前面：虽然两者前缀不同，但先注册固定路径更不容易被吃掉
      { path: 'reports/records/:id', name: 'report-record', component: () => import('@/views/ReportRecordView.vue') },
      { path: 'profile', name: 'profile', component: () => import('@/views/ProfileView.vue') },
      { path: 'reminders', name: 'reminders', component: () => import('@/views/RemindersView.vue') },
      { path: 'reports/:id', name: 'report', component: () => import('@/views/ReportDetailView.vue') },
    ],
  },
]

const adminRoutes: RouteRecordRaw[] = [
  {
    // 管理后台走独立外壳 AdminLayout，不挂在 AppLayout 下：
    // 挂进去就会带出用户端侧边栏（健康首页、智能助手、待办提醒），
    // 管理员在后台看到的应该是管理菜单，而不是自己的健康入口。
    path: '/admin',
    component: () => import('@/layouts/AdminLayout.vue'),
    meta: { requiresAuth: true, requiresAdmin: true },
    children: [
      { path: '', redirect: '/admin/overview' },
      { path: 'overview', name: 'admin-overview', component: () => import('@/views/AdminView.vue'), meta: { panel: 'overview' } },
      { path: 'analytics', redirect: '/admin/overview' },
      { path: 'accounts', name: 'admin-accounts', component: () => import('@/views/AdminView.vue'), meta: { panel: 'accounts' } },
      { path: 'knowledge', name: 'admin-knowledge', component: () => import('@/views/AdminView.vue'), meta: { panel: 'knowledge' } },
      { path: 'audit', name: 'admin-audit', component: () => import('@/views/AdminView.vue'), meta: { panel: 'audit' } },
      { path: 'incidents', name: 'admin-incidents', component: () => import('@/views/AdminView.vue'), meta: { panel: 'incidents' } },
      { path: 'runtime', name: 'admin-runtime', component: () => import('@/views/AdminView.vue'), meta: { panel: 'runtime' } },
    ],
  },
]

// 门户形态决定这份构建产物收录哪些路由：
// - admin 门户只放后台与登录页，用户端路由根本不注册，物理上访问不到
// - user / auto 放用户端（auto 额外放后台，单站里管理员从侧边栏进）
const routes: RouteRecordRaw[] = []

if (PORTAL === 'admin') {
  routes.push(loginRoute, ...adminRoutes, { path: '/:pathMatch(.*)*', redirect: '/admin' })
} else {
  routes.push(loginRoute, ...userRoutes)
  if (PORTAL === 'auto') routes.push(...adminRoutes)
  routes.push({ path: '/:pathMatch(.*)*', redirect: '/' })
}

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach(async (to) => {
  if (to.meta.requiresAuth && !tokens.access) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.name === 'login' && tokens.access) {
    return { path: PORTAL === 'admin' ? '/admin' : '/' }
  }
  if (to.meta.requiresAdmin) {
    // 前端守卫只是别让普通用户白跑一趟；真正拦数据是后端 admin_user 依赖。
    // 角色取 /users/me（库里的 role），不取令牌里的 role，改权限能立即生效
    const auth = useAuthStore()
    const user = await auth.ensureUser().catch(() => null)
    if (user?.role !== 'admin') return { path: PORTAL === 'admin' ? '/login' : '/' }
  }
  return true
})

export default router
