import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { describe, expect, it, vi } from 'vitest'

import AdminLayout from '@/layouts/AdminLayout.vue'
import { useAuthStore } from '@/stores/auth'

/**
 * 管理后台外壳的核心约束：侧边栏只放管理菜单。
 * 之前 /admin 挂在 AppLayout 下面，进后台就会看到健康首页、智能助手、待办提醒，
 * 这些是用户端入口，管理员在后台不该看到。这里把这条约束钉死。
 */
const mocks = vi.hoisted(() => ({
  updateNickname: vi.fn(),
  uploadAvatar: vi.fn(),
  avatar: vi.fn(),
}))

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>()
  // 只替换 authApi 里会被浮窗调用的三个方法，其余保持原样
  return { ...actual, authApi: { ...actual.authApi, ...mocks } }
})

const EMPTY = { template: '<div />' }

function buildRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: EMPTY },
      {
        path: '/admin',
        component: EMPTY,
        children: [
          { path: 'overview', component: EMPTY },
          { path: 'analytics', component: EMPTY },
          { path: 'accounts', component: EMPTY },
          { path: 'knowledge', component: EMPTY },
          { path: 'audit', component: EMPTY },
          { path: 'incidents', component: EMPTY },
          { path: 'runtime', component: EMPTY },
        ],
      },
      { path: '/login', component: EMPTY },
    ],
  })
}

async function mountLayout(path = '/admin/overview') {
  const pinia = createPinia()
  const router = buildRouter()
  await router.push(path)
  await router.isReady()
  const wrapper = mount(AdminLayout, {
    global: { plugins: [pinia, router], stubs: { RouterView: true } },
  })
  await flushPromises()
  return { wrapper, router }
}

describe('管理后台外壳', () => {
  it('侧边栏只有管理菜单，没有用户端入口', async () => {
    const { wrapper } = await mountLayout()
    const labels = wrapper.findAll('aside nav a').map((link) => link.text())

    expect(labels).toEqual(['管理员总览', '账号', '知识库', '审计', '安全事件', '模型与 Agent'])
    expect(wrapper.get('[data-testid="app-logo"]').attributes('src')).toBe('/logo.png')

    const text = wrapper.text()
    for (const userEntry of ['健康首页', '智能助手', '健康评估', '健康管理', '指标趋势', '个人中心', '待办提醒']) {
      expect(text).not.toContain(userEntry)
    }
  })

  it('点菜单改路由，当前项高亮', async () => {
    const { wrapper, router } = await mountLayout()

    const accountLink = wrapper.findAll('aside nav a').find((link) => link.text() === '账号')!
    await accountLink.trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/admin/accounts')
    expect(accountLink.classes()).toContain('is-active')
  })

  it('手机端顶栏标题跟随当前页面，桌面端不重复显示"管理后台"', async () => {
    const { wrapper } = await mountLayout('/admin/incidents')
    const header = wrapper.find('header')
    // 手机端顶栏显示页面名，不是固定的"管理后台"
    expect(header.text()).toContain('安全事件')
    // 桌面端隐藏整个 header，由 lg:hidden 控制
    expect(header.classes()).toContain('lg:hidden')
  })

  it('退出登录清会话并回登录页', async () => {
    const { wrapper, router } = await mountLayout()
    const logoutButton = wrapper.find('aside button[aria-label="退出登录"]')
    await logoutButton.trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/login')
  })

  it('底栏三样与用户端一致：头像昵称、主题、退出，不再有返回前台', async () => {
    const { wrapper } = await mountLayout()
    const footer = wrapper.get('aside > div:last-child')

    // 头像昵称、主题切换、退出登录，水平排一行
    expect(footer.find('[data-testid="account-trigger"]').exists()).toBe(true)
    expect(footer.find('button[aria-label="切换深色"]').exists()).toBe(true)
    expect(footer.find('button[aria-label="退出登录"]').exists()).toBe(true)
    expect(footer.find('a[aria-label="返回前台"]').exists()).toBe(false)
    expect(footer.text()).not.toContain('返回前台')
  })
})

/**
 * 账号设置不再是独立页面，改成点左下角头像弹浮窗。
 * 这里钉住三件事：菜单里不再有那一项、头像可点、浮窗里能改昵称与头像。
 */
describe('左下角头像浮窗', () => {
  it('菜单里不再有「账号设置」页面', async () => {
    const { wrapper } = await mountLayout()
    const labels = wrapper.findAll('aside nav a').map((link) => link.text())
    expect(labels).not.toContain('账号设置')
  })

  it('点头像弹出浮窗，再点一次收起', async () => {
    const { wrapper } = await mountLayout()
    expect(wrapper.find('[data-testid="account-pop"]').exists()).toBe(false)

    await wrapper.get('[data-testid="account-trigger"]').trigger('click')
    expect(wrapper.find('[data-testid="account-pop"]').exists()).toBe(true)

    await wrapper.get('[data-testid="account-trigger"]').trigger('click')
    expect(wrapper.find('[data-testid="account-pop"]').exists()).toBe(false)
  })

  it('浮窗里改昵称：写库成功后 store 同步刷新', async () => {
    const admin = {
      id: 'u1',
      username: 'admin',
      email: null,
      role: 'admin',
      status: 'active',
      created_at: '',
      last_login_at: null,
      nickname: null,
      avatar_url: null,
      avatar_updated_at: null,
    }
    mocks.updateNickname.mockResolvedValue({ ...admin, nickname: '新名字' })
    const pinia = createPinia()
    const router = buildRouter()
    await router.push('/admin/overview')
    await router.isReady()
    const wrapper = mount(AdminLayout, {
      global: { plugins: [pinia, router], stubs: { RouterView: true } },
    })
    // 预置登录态：浮窗读的是 store 里的 nickname
    useAuthStore(pinia).setUser({ ...admin, nickname: '旧名字' })
    await flushPromises()

    await wrapper.get('[data-testid="account-trigger"]').trigger('click')
    const input = wrapper.get('[data-testid="account-pop"] input[aria-label="昵称"]')
    await input.setValue('新名字')
    const saveButton = wrapper.findAll('[data-testid="account-pop"] button').find((b) => b.text().includes('保存昵称'))!
    await saveButton.trigger('click')
    await flushPromises()

    expect(mocks.updateNickname).toHaveBeenCalledWith('新名字')
    expect(useAuthStore(pinia).user?.nickname).toBe('新名字')
  })

  it('浮窗提供更换头像入口', async () => {
    const { wrapper } = await mountLayout()
    await wrapper.get('[data-testid="account-trigger"]').trigger('click')

    const pop = wrapper.get('[data-testid="account-pop"]')
    expect(pop.text()).toContain('更换头像')
    expect(pop.find('[data-testid="pop-avatar-file"]').exists()).toBe(true)
  })

  it('按 Esc 关闭浮窗', async () => {
    const { wrapper } = await mountLayout()
    await wrapper.get('[data-testid="account-trigger"]').trigger('click')
    expect(wrapper.find('[data-testid="account-pop"]').exists()).toBe(true)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="account-pop"]').exists()).toBe(false)
  })
})
