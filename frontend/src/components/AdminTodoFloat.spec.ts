import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AdminTodoFloat from '@/components/AdminTodoFloat.vue'

/**
 * 待办浮窗常驻在后台每个页面，所以它必须满足两条：
 * 默认只占一个按钮不挡图；点开才拉数据，读失败只在面板里说，不弹全屏 toast。
 */
const mocks = vi.hoisted(() => ({ todo: vi.fn() }))

vi.mock('@/api', () => ({ adminApi: { todo: mocks.todo } }))

function mountFloat() {
  const pinia = createPinia()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/admin/incidents', component: { template: '<div />' } },
      { path: '/admin/runtime', component: { template: '<div />' } },
      { path: '/admin/audit', component: { template: '<div />' } },
    ],
  })
  const wrapper = mount(AdminTodoFloat, { global: { plugins: [pinia, router] } })
  return { wrapper, router }
}

const emptyTodo = {
  total: 0,
  incidents: { total: 0, items: [] },
  failed_runs: { total: 0, items: [] },
  config_risks: [],
}

beforeEach(() => {
  mocks.todo.mockReset().mockResolvedValue(emptyTodo)
})

describe('管理端待办浮窗', () => {
  it('默认只显示一个按钮，不展开面板', async () => {
    const { wrapper } = mountFloat()
    await flushPromises()

    const root = wrapper.get('[data-testid="admin-todo-float"]')
    expect(root.findAll('button')).toHaveLength(1)
    expect(wrapper.text()).toContain('待办')
  })

  it('首屏就取一次数量，按钮上直接显示待办总数', async () => {
    mocks.todo.mockResolvedValue({
      ...emptyTodo,
      total: 3,
      incidents: { total: 2, items: [] },
      failed_runs: { total: 1, items: [] },
    })
    const { wrapper } = mountFloat()
    await flushPromises()

    expect(mocks.todo).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="admin-todo-float"]').text()).toContain('3')
  })

  it('点按钮展开面板，列出三块待办', async () => {
    mocks.todo.mockResolvedValue({
      total: 2,
      incidents: {
        total: 1,
        items: [{ id: 'i1', title: '登录连续失败', detail: '账号 demo 连续失败 5 次', severity: 'high', occurred_at: null }],
      },
      failed_runs: { total: 1, items: [{ id: 'r1', title: '咨询运行失败', detail: '模型超时', occurred_at: null }] },
      config_risks: [{ key: 'llm_api_key', label: '模型密钥未配置', detail: '当前使用环境变量默认值', to: '/admin/runtime' }],
    })
    const { wrapper } = mountFloat()
    await flushPromises()

    await wrapper.get('[data-testid="admin-todo-float"] button').trigger('click')
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('未处置安全事件')
    expect(text).toContain('登录连续失败')
    expect(text).toContain('近 24 小时失败运行')
    expect(text).toContain('模型超时')
    expect(text).toContain('配置风险')
    expect(text).toContain('模型密钥未配置')
  })

  it('待办为空时展开只说没有事项，不渲染空分组标题', async () => {
    const { wrapper } = mountFloat()
    await flushPromises()

    await wrapper.get('[data-testid="admin-todo-float"] button').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('目前没有需要处理的事项')
    expect(wrapper.text()).not.toContain('未处置安全事件')
  })

  it('读取失败只在面板里提示，不抛错也不重试', async () => {
    mocks.todo.mockRejectedValue(new Error('待办接口 500'))
    const { wrapper } = mountFloat()
    await flushPromises()

    // 首屏失败不展开，按钮上不显示数字
    expect(wrapper.get('[data-testid="admin-todo-float"]').text()).toContain('0')

    await wrapper.get('[data-testid="admin-todo-float"] button').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('待办读取失败，稍后再试')
  })

  it('点条目跳到对应管理页并收起面板', async () => {
    mocks.todo.mockResolvedValue({
      total: 1,
      incidents: {
        total: 1,
        items: [{ id: 'i1', title: '登录连续失败', detail: '账号 demo 连续失败 5 次', severity: 'high', occurred_at: null }],
      },
      failed_runs: { total: 0, items: [] },
      config_risks: [],
    })
    const { wrapper, router } = mountFloat()
    await flushPromises()

    await wrapper.get('[data-testid="admin-todo-float"] button').trigger('click')
    await flushPromises()

    const item = wrapper.findAll('button').find((button) => button.text().includes('登录连续失败'))!
    await item.trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/admin/incidents')
    expect(wrapper.text()).not.toContain('未处置安全事件')
  })
})
