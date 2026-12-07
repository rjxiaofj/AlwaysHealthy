import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useToastStore } from '@/stores/toast'
import PlansView from '@/views/PlansView.vue'

/**
 * 计划页首屏：list -> detail -> summary 串行读取。
 * 前两级挂掉必须把后端文案说出来；第三级只是打卡概览，读不到该静默降级。
 * 之前 load 只有 finally 没有 catch，失败会变成没人处理的 rejection + 一片空状态。
 */
const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  detail: vi.fn(),
  summary: vi.fn(),
}))

vi.mock('@/api', () => ({
  planApi: {
    list: mocks.list,
    detail: mocks.detail,
    generate: vi.fn(),
    approve: vi.fn(),
    rejectVersion: vi.fn(),
    removeDraftTask: vi.fn(),
    adjustmentFeedback: vi.fn(),
    adjust: vi.fn(),
    shift: vi.fn(),
    cancel: vi.fn(),
    patchTask: vi.fn(),
    checkin: vi.fn(),
  },
  trackingApi: { summary: mocks.summary, reassessment: vi.fn() },
  assessmentApi: { create: vi.fn() },
  reportApi: { createTracking: vi.fn() },
}))

function mountPlans() {
  const pinia = createPinia()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { template: '<div />' } }],
  })
  const wrapper = mount(PlansView, { global: { plugins: [pinia, router] } })
  return { wrapper, pinia, router }
}

const planSummary = {
  id: 'p1',
  title: '两周作息调整',
  duration_days: 14,
  start_date: '2026-11-01',
  end_date: '2026-11-15',
  status: 'active',
  created_at: '',
  current_version_id: 'v1',
}

const planDetail = {
  ...planSummary,
  assessment_id: null,
  goal: '',
  cautions: [],
  basis: [],
  dimensions: [],
  adjustment: null,
  pending_version: null,
  tasks: [],
  versions: [],
}

const trackingSummary = {
  period_start: '2026-11-01',
  period_end: '2026-11-15',
  completion_rate: 0,
  task_total: 0,
  task_completed: 0,
  metrics: [],
  notes: [],
}

beforeEach(() => {
  mocks.list.mockReset().mockResolvedValue([planSummary])
  mocks.detail.mockReset().mockResolvedValue(planDetail)
  mocks.summary.mockReset().mockResolvedValue(trackingSummary)
})

describe('计划页首屏', () => {
  it('三路都成功时渲染计划标题，且不弹提示', async () => {
    const { wrapper, pinia } = mountPlans()
    await flushPromises()

    expect(wrapper.text()).toContain('健康管理')
    expect(wrapper.text()).toContain('两周作息调整')
    expect(mocks.detail).toHaveBeenCalledWith('p1')
    expect(useToastStore(pinia).items).toHaveLength(0)
  })

  it('计划列表读失败时弹出后端给的文案', async () => {
    mocks.list.mockRejectedValue(new Error('计划服务 503'))
    const { pinia } = mountPlans()
    await flushPromises()

    const toasts = useToastStore(pinia).items
    expect(toasts.map((item) => item.text)).toContain('计划服务 503')
    expect(toasts.every((item) => item.tone === 'error')).toBe(true)
    expect(mocks.detail).not.toHaveBeenCalled()
  })

  it('详情读失败时也要提示，不能静默当成「没有计划」', async () => {
    mocks.detail.mockRejectedValue(new Error('详情接口超时'))
    const { pinia } = mountPlans()
    await flushPromises()

    expect(useToastStore(pinia).items.map((item) => item.text)).toContain('详情接口超时')
  })

  it('打卡总结是附加信息，读失败不弹提示也不影响计划详情', async () => {
    mocks.summary.mockRejectedValue(new Error('统计服务挂了'))
    const { wrapper, pinia } = mountPlans()
    await flushPromises()

    expect(useToastStore(pinia).items).toHaveLength(0)
    expect(wrapper.text()).toContain('两周作息调整')
  })

  it('一个计划都没有时走空状态，不去请求详情', async () => {
    mocks.list.mockResolvedValue([])
    const { wrapper, pinia } = mountPlans()
    await flushPromises()

    expect(wrapper.text()).toContain('还没有计划')
    expect(mocks.detail).not.toHaveBeenCalled()
    expect(useToastStore(pinia).items).toHaveLength(0)
  })
})

/**
 * 健康管理页的核心是「一眼看出这个周期做到哪」：
 * 计划切换条 + 三层进度环 + 四个数字 + 7 列打卡地图 + 当日任务时间轴。
 * 旧页面的左栏 plan-rail 与版本记录列表已删除，这里反向钉住，避免改回去。
 */
describe('健康管理可视化结构', () => {
  it('顶部是计划切换条，不再是左侧固定窄栏', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()

    expect(wrapper.find('.plan-rail').exists()).toBe(false)
    const tabs = wrapper.findAll('.plan-tab')
    expect(tabs).toHaveLength(1)
    expect(tabs[0].text()).toContain('两周作息调整')
  })

  it('三层进度环按周期、任务、全勤分别画弧，图例带百分比', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()

    const ring = wrapper.get('svg[aria-label="周期进度环"]')
    // 三条底轨 + 三条进度弧
    expect(ring.findAll('circle')).toHaveLength(6)
    const text = wrapper.text()
    expect(text).toContain('周期进度')
    expect(text).toContain('任务完成率')
    expect(text).toContain('全勤天数')
  })

  it('四个关键数字都在首屏，不藏在弹层里', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()

    const text = wrapper.text()
    for (const label of ['周期第几天', '剩余天数', '已完成任务', '今日完成']) {
      expect(text).toContain(label)
    }
  })

  it('周期打卡按 7 列铺满整个计划周期', async () => {
    mocks.detail.mockResolvedValue({
      ...planDetail,
      start_date: '2026-11-01',
      end_date: '2026-11-14',
      duration_days: 14,
      tasks: [
        {
          id: 't1',
          title: '记录晨起血压',
          category: 'monitoring',
          description: null,
          scheduled_date: '2026-11-01',
          scheduled_time: '07:30',
          frequency: null,
          duration_minutes: 5,
          completion_criteria: '早上起床后测量一次',
          checkin_type: 'boolean',
          reminder_enabled: true,
          status: 'pending',
          checkin_status: 'completed',
        },
      ],
    })
    const { wrapper } = mountPlans()
    await flushPromises()

    const cells = wrapper.findAll('[data-testid="plan-day"]')
    expect(cells).toHaveLength(14)
    // 首格是 1 号，带着完成进度
    expect(cells[0].text()).toContain('1')
    expect(cells[0].text()).toContain('1/1')
  })

  it('点打卡地图上的日期会切换下方任务列表', async () => {
    mocks.detail.mockResolvedValue({
      ...planDetail,
      tasks: [
        {
          id: 't1',
          title: '记录晨起血压',
          category: 'monitoring',
          description: null,
          scheduled_date: '2026-11-02',
          scheduled_time: '07:30',
          frequency: null,
          duration_minutes: 5,
          completion_criteria: '早上起床后测量一次',
          checkin_type: 'boolean',
          reminder_enabled: true,
          status: 'pending',
          checkin_status: null,
        },
        {
          id: 't2',
          title: '晚餐后散步',
          category: 'exercise',
          description: null,
          scheduled_date: '2026-11-03',
          scheduled_time: '19:00',
          frequency: null,
          duration_minutes: 20,
          completion_criteria: '连续走 20 分钟',
          checkin_type: 'boolean',
          reminder_enabled: true,
          status: 'pending',
          checkin_status: null,
        },
      ],
    })
    const { wrapper } = mountPlans()
    await flushPromises()

    const cells = wrapper.findAll('[data-testid="plan-day"]')
    await cells[2].trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('2026-11-03 周二')
    expect(wrapper.text()).toContain('晚餐后散步')
  })

  it('版本记录列表已删除，待确认版本改成顶部提示条', async () => {
    mocks.detail.mockResolvedValue({
      ...planDetail,
      versions: [
        { id: 'v1', version_no: 1, status: 'cancelled', change_reason: '用户要求修改', created_at: '2026-11-01T08:00:00Z', content: {} },
      ],
      pending_version: {
        id: 'v2',
        version_no: 2,
        change_reason: '任务太多，每天两项',
        tasks: [{ id: 'pt1', title: '早睡', scheduled_date: '2026-11-02', scheduled_time: '23:00', duration_minutes: null }],
      },
    })
    const { wrapper } = mountPlans()
    await flushPromises()

    const text = wrapper.text()
    expect(text).not.toContain('版本记录')
    expect(text).not.toContain('已作废')
    expect(text).toContain('待确认 v2')
    expect(text).toContain('任务太多，每天两项')
  })

  it('低频操作收进「更多」菜单，默认不显示调整与改期表单', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()

    const text = wrapper.text()
    expect(text).not.toContain('调整原因')
    expect(text).not.toContain('新的开始日期')

    const moreButton = wrapper.findAll('button').find((button) => button.text().includes('更多'))!
    await moreButton.trigger('click')
    expect(wrapper.text()).toContain('生成调整版本')
  })

  it('新建计划走弹层，表单不在首屏常驻', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()

    const createButton = wrapper.findAll('button').find((button) => button.text() === '新建计划')!
    await createButton.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('周期天数')
    expect(wrapper.text()).toContain('阶段目标')
  })

  it('任务构成以条形展示分类占比，不再堆一排 chip', async () => {
    mocks.detail.mockResolvedValue({
      ...planDetail,
      tasks: [
        {
          id: 't1',
          title: '记录晨起血压',
          category: 'monitoring',
          description: null,
          scheduled_date: '2026-11-02',
          scheduled_time: '07:30',
          frequency: null,
          duration_minutes: 5,
          completion_criteria: '早上起床后测量一次',
          checkin_type: 'boolean',
          reminder_enabled: true,
          status: 'pending',
          checkin_status: null,
        },
      ],
    })
    const { wrapper } = mountPlans()
    await flushPromises()

    expect(wrapper.text()).toContain('任务构成')
    expect(wrapper.text()).toContain('监测')
  })
})
