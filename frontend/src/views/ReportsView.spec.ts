import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import ReportsView from '@/views/ReportsView.vue'

const mocks = vi.hoisted(() => ({ list: vi.fn() }))

vi.mock('@/api', () => ({ reportApi: { list: mocks.list } }))
vi.mock('@/utils/report', () => ({
  downloadReportMarkdown: vi.fn(),
  printReport: vi.fn(),
}))

function mountReports() {
  return mount(ReportsView, {
    global: {
      plugins: [createPinia()],
      stubs: { RouterLink: { props: ['to'], template: '<a><slot /></a>' } },
    },
  })
}

const reports = [
  { id: 'r1', report_type: 'assessment', title: '健康评估报告 2026-12-01', created_at: '2026-12-01T08:00:00Z' },
  { id: 'r2', report_type: 'tracking', title: '阶段跟踪报告 2026-11-30', created_at: '2026-11-30T08:00:00Z' },
]

beforeEach(() => {
  mocks.list.mockReset().mockResolvedValue(reports)
})

describe('报告中心', () => {
  it('列出评估报告与周期报告，并标出类型', async () => {
    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('报告中心')
    expect(wrapper.text()).toContain('评估报告')
    expect(wrapper.text()).toContain('周期报告')
    expect(wrapper.text()).toContain('健康评估报告 2026-12-01')
    expect(wrapper.text()).toContain('阶段跟踪报告 2026-11-30')
  })

  it('按类型筛选只留下对应报告', async () => {
    const wrapper = mountReports()
    await flushPromises()

    const trackingFilter = wrapper.findAll('button').find((item) => item.text().startsWith('周期报告'))!
    await trackingFilter.trigger('click')

    expect(wrapper.text()).toContain('阶段跟踪报告 2026-11-30')
    expect(wrapper.text()).not.toContain('健康评估报告 2026-12-01')
  })

  it('没有报告时给去评估的行动入口', async () => {
    mocks.list.mockResolvedValue([])
    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('还没有报告')
    expect(wrapper.text()).toContain('去评估')
  })

  it('读取失败给错误态与重试，不伪装成没有报告', async () => {
    mocks.list.mockRejectedValueOnce(new Error('报告服务超时'))
    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('报告读取失败')
    expect(wrapper.text()).toContain('报告服务超时')

    mocks.list.mockResolvedValue(reports)
    const retry = wrapper.findAll('button').find((item) => item.text() === '重试')!
    await retry.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('健康评估报告 2026-12-01')
  })
})