import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import RemindersView from '@/views/RemindersView.vue'

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  read: vi.fn(),
  readAll: vi.fn(),
}))

vi.mock('@/api', () => ({
  reminderApi: { list: mocks.list, read: mocks.read, readAll: mocks.readAll },
}))

async function mountReminders() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/plans', component: { template: '<div />' } },
      { path: '/reminders', component: { template: '<div />' } },
    ],
  })
  await router.push('/reminders')
  await router.isReady()
  return mount(RemindersView, { global: { plugins: [createPinia(), router] } })
}

const reminders = [
  {
    id: 'r1',
    notification_type: 'task_due',
    title: '今日任务待完成',
    content: '测血压',
    related_object_id: 't1',
    read_at: null,
    created_at: '2026-12-01T08:00:00Z',
  },
  {
    id: 'r2',
    notification_type: 'plan_end',
    title: '计划即将结束',
    content: '是否重新评估由你决定',
    related_object_id: 'p1',
    read_at: null,
    created_at: '2026-12-01T08:00:00Z',
  },
]

beforeEach(() => {
  // 每个用例都给新对象：readAll 会直接改 store 里那批行的 read_at，
  // 复用同一个数组会让下一个用例的「未读」列表变成空
  mocks.list.mockReset().mockResolvedValue(reminders.map((item) => ({ ...item })))
  mocks.read.mockReset().mockResolvedValue(null)
  mocks.readAll.mockReset().mockResolvedValue({ updated: 2 })
})

describe('提醒中心', () => {
  it('全部已读后未读数归零，并调用一次性接口', async () => {
    const wrapper = await mountReminders()
    await flushPromises()
    expect(wrapper.text()).toContain('未读 2')

    const button = wrapper.findAll('button').find((item) => item.text() === '全部已读')!
    await button.trigger('click')
    await flushPromises()

    expect(mocks.readAll).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('未读 0')
  })

  it('每条提醒都有去处理入口，计划级提醒带计划编号', async () => {
    const wrapper = await mountReminders()
    await flushPromises()

    const links = wrapper.findAll('a').filter((item) => item.text() === '去处理')
    expect(links).toHaveLength(2)
    const hrefs = links.map((item) => item.attributes('href') || '')
    expect(hrefs.some((href) => href.includes('plan=p1'))).toBe(true)
  })
})
describe('提醒条目的操作', () => {
  it('不再提供「标为已读」按钮，只留「去处理」', async () => {
    const wrapper = await mountReminders()
    await flushPromises()

    const texts = wrapper.findAll('button').map((item) => item.text())
    expect(texts).not.toContain('标为已读')
    expect(wrapper.text()).not.toContain('标为已读')
  })

  it('点「去处理」顺手标已读，不用用户再点一次', async () => {
    const wrapper = await mountReminders()
    await flushPromises()

    const link = wrapper.findAll('a').find((item) => item.text() === '去处理')!
    await link.trigger('click')
    await flushPromises()

    expect(mocks.read).toHaveBeenCalled()
  })
})
