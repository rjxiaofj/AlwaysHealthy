import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AppLayout from '@/layouts/AppLayout.vue'

const mocks = vi.hoisted(() => ({ reminders: vi.fn(), me: vi.fn(), logout: vi.fn(), avatar: vi.fn() }))

vi.mock('@/api', () => ({
  authApi: { me: mocks.me, logout: mocks.logout, avatar: mocks.avatar },
  reminderApi: { list: mocks.reminders, read: vi.fn() },
}))

const EMPTY = { template: '<div />' }

async function mountLayout(path = '/') {
  const pinia = createPinia()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: EMPTY },
      { path: '/chat', component: EMPTY },
      { path: '/profile', component: EMPTY },
      { path: '/reminders', component: EMPTY },
      { path: '/login', component: EMPTY },
    ],
  })
  await router.push(path)
  await router.isReady()
  const wrapper = mount(AppLayout, { global: { plugins: [pinia, router], stubs: { RouterView: true } } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mocks.reminders.mockReset().mockResolvedValue([])
  mocks.me.mockReset()
  mocks.logout.mockReset().mockResolvedValue(null)
  mocks.avatar.mockReset()
  localStorage.clear()
})

describe('前台状态栏与待办浮窗', () => {
  it('无待办时是圆形图标按钮', async () => {
    const wrapper = await mountLayout()
    const float = wrapper.get('[data-testid="reminder-float"]')

    expect(float.classes()).toContain('w-11')
    expect(float.classes()).toContain('rounded-full')
    expect(float.text()).not.toContain('待办')
    expect(float.attributes('aria-label')).toContain('无未读')
  })

  it('有待办时是带数量的椭圆浮窗', async () => {
    mocks.reminders.mockResolvedValue([
      {
        id: 'r1',
        notification_type: 'task_due',
        title: '今日任务',
        content: '待完成',
        related_object_id: null,
        read_at: null,
        created_at: '2026-11-19T00:00:00Z',
      },
    ])
    const wrapper = await mountLayout()
    const float = wrapper.get('[data-testid="reminder-float"]')

    expect(float.classes()).toContain('px-4')
    expect(float.classes()).not.toContain('w-11')
    expect(float.text()).toContain('待办 1')
  })

  it('头像位于系统颜色按钮左边', async () => {
    const wrapper = await mountLayout()
    const avatarLink = wrapper.get('aside a[aria-label="个人中心头像"]')
    const next = avatarLink.element.nextElementSibling as HTMLButtonElement

    expect(next.getAttribute('aria-label')).toBe('切换深色')
    expect(wrapper.get('[data-testid="app-logo"]').attributes('src')).toBe('/logo.png')
  })

  it('待办浮窗固定在右上角，桌面与手机一致', async () => {
    const chat = await mountLayout('/chat')
    expect(chat.get('[data-testid="reminder-float"]').classes()).toContain('top-4')

    const home = await mountLayout('/')
    const homeFloat = home.get('[data-testid="reminder-float"]')
    // 不再贴底，避免压住聊天输入栏；两种页面都在右上角
    expect(homeFloat.classes()).toContain('top-4')
    expect(homeFloat.classes().some((c) => c.startsWith('bottom-'))).toBe(false)
  })
})
