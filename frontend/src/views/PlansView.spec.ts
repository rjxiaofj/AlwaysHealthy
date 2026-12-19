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
  rename: vi.fn(),
  cancel: vi.fn(),
  reminderList: vi.fn(),
  pause: vi.fn(),
  resume: vi.fn(),
  remove: vi.fn(),
}))

vi.mock('@/api', () => ({
  planApi: {
    list: mocks.list,
    detail: mocks.detail,
    rename: mocks.rename,
    generate: vi.fn(),
    approve: vi.fn(),
    rejectVersion: vi.fn(),
    removeDraftTask: vi.fn(),
    adjustmentFeedback: vi.fn(),
    adjust: vi.fn(),
    shift: vi.fn(),
    cancel: mocks.cancel,
    pause: mocks.pause,
    resume: mocks.resume,
    remove: mocks.remove,
    patchTask: vi.fn(),
    checkin: vi.fn(),
  },
  reminderApi: { list: mocks.reminderList, read: vi.fn(), readAll: vi.fn() },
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
  // list() 拉主列表，list(true) 连已取消与已归档一起拉给历史区用。
  // 桩按入参分流，否则两次调用会拿到同一份，历史区就永远是空的
  mocks.list.mockReset().mockImplementation((includeCancelled?: boolean) =>
    Promise.resolve(includeCancelled ? [planSummary] : [planSummary]),
  )
  mocks.detail.mockReset().mockResolvedValue(planDetail)
  mocks.summary.mockReset().mockResolvedValue(trackingSummary)
  mocks.rename.mockReset()
  mocks.cancel.mockReset().mockResolvedValue(null)
  mocks.pause.mockReset()
  mocks.resume.mockReset()
  mocks.remove.mockReset().mockResolvedValue(null)
  mocks.reminderList.mockReset().mockResolvedValue([])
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
 * 主列表只放还能执行的计划；已取消与已归档的必须收进折叠区。
 * 用户口径是「留一个地方展示」，既不能彻底消失，也不能继续占着主列表。
 */
describe('历史计划折叠区', () => {
  const cancelled = {
    ...planSummary,
    id: 'p9',
    title: '已放弃的三周计划',
    status: 'cancelled',
    current_version_id: null,
  }

  it('已取消的计划不进主列表，只在历史折叠区出现', async () => {
    mocks.list.mockImplementation((includeCancelled?: boolean) =>
      Promise.resolve(includeCancelled ? [planSummary, cancelled] : [planSummary]),
    )
    const { wrapper } = mountPlans()
    await flushPromises()

    const tabs = wrapper.findAll('.plan-tab')
    expect(tabs).toHaveLength(1)
    expect(tabs[0].text()).toContain('两周作息调整')

    const text = wrapper.text()
    expect(text).toContain('历史计划')
    expect(text).toContain('展开（1 份）')
    // 折叠状态下不渲染明细
    expect(text).not.toContain('已放弃的三周计划')
  })

  it('展开历史区后能看到已取消计划，点开照样能载入详情', async () => {
    mocks.list.mockImplementation((includeCancelled?: boolean) =>
      Promise.resolve(includeCancelled ? [planSummary, cancelled] : [planSummary]),
    )
    mocks.detail.mockImplementation((id: string) =>
      Promise.resolve(id === 'p9' ? { ...planDetail, id: 'p9', title: '已放弃的三周计划', status: 'cancelled' } : planDetail),
    )
    const { wrapper } = mountPlans()
    await flushPromises()

    const expand = wrapper.findAll('button').find((item) => item.text().includes('展开'))!
    await expand.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已放弃的三周计划')

    const row = wrapper.findAll('button').find((item) => item.text().includes('已放弃的三周计划'))!
    await row.trigger('click')
    await flushPromises()
    expect(mocks.detail).toHaveBeenCalledWith('p9')
  })
})

/**
 * 改名只动 health_plans.title，不重建版本、不碰任务与打卡。
 * 前端就地替换列表与详情里的标题，不整页重拉，避免选中状态与打卡地图被刷掉。
 */
describe('计划重命名', () => {
  it('行内改名保存后替换列表标题，且不重新拉取详情', async () => {
    mocks.rename.mockResolvedValue({ id: 'p1', title: '两周早睡计划' })
    const { wrapper } = mountPlans()
    await flushPromises()

    const renameButton = wrapper.findAll('button').find((item) => item.text() === '改名')!
    await renameButton.trigger('click')
    await flushPromises()

    const input = wrapper.get('.plan-tab input')
    await input.setValue('两周早睡计划')
    const save = wrapper.findAll('button').find((item) => item.text() === '保存')!
    await save.trigger('click')
    await flushPromises()

    expect(mocks.rename).toHaveBeenCalledWith('p1', '两周早睡计划')
    expect(wrapper.text()).toContain('两周早睡计划')
    expect(mocks.detail).toHaveBeenCalledTimes(1)
  })

  it('名称为空时不发请求', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()

    await wrapper.findAll('button').find((item) => item.text() === '改名')!.trigger('click')
    await flushPromises()
    await wrapper.get('.plan-tab input').setValue('   ')
    await wrapper.findAll('button').find((item) => item.text() === '保存')!.trigger('click')
    await flushPromises()

    expect(mocks.rename).not.toHaveBeenCalled()
  })

  it('改名接口失败时把后端文案说出来', async () => {
    mocks.rename.mockRejectedValue(new Error('计划名称不能超过 128 个字'))
    const { wrapper, pinia } = mountPlans()
    await flushPromises()

    await wrapper.findAll('button').find((item) => item.text() === '改名')!.trigger('click')
    await flushPromises()
    await wrapper.get('.plan-tab input').setValue('一个特别长的名字')
    await wrapper.findAll('button').find((item) => item.text() === '保存')!.trigger('click')
    await flushPromises()

    expect(useToastStore(pinia).items.map((item) => item.text)).toContain('计划名称不能超过 128 个字')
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

  it('任务构成卡已移除，目标与事项清单仍在概览卡底部', async () => {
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

    // 任务构成条形图整张卡按需求删掉了，周期打卡独占整行
    expect(wrapper.text()).not.toContain('任务构成')
    // 但目标、注意事项、依据、事项清单只在这块里出现，不能跟着一起消失
    expect(wrapper.text()).toContain('注意事项、依据资料与事项清单')
    await wrapper.findAll('button').find((b) => b.text().includes('注意事项、依据资料与事项清单'))!.trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('记录晨起血压')
  })
})

/**
 * 计划取消后，挂在它上面的提醒会被服务端一并收掉。
 * 前端要跟着重拉一次本地 store，否则顶部铃铛的数字要等下次进页面才降。
 */
describe('取消计划后刷新提醒', () => {
  it('取消成功后重拉提醒，铃铛立刻归零', async () => {
    mocks.list.mockImplementation((includeCancelled?: boolean) =>
      Promise.resolve(includeCancelled ? [planSummary, { ...planSummary, status: 'cancelled' }] : [planSummary]),
    )
    // 取消后重拉返回空，铃铛归零
    mocks.reminderList.mockResolvedValue([])

    const { wrapper } = mountPlans()
    await flushPromises()

    // 计划页自己不在挂载时拉提醒（那是 AppLayout 的事），所以这里从 0 次起步
    expect(mocks.reminderList).not.toHaveBeenCalled()

    const moreButton = wrapper.findAll('button').find((item) => item.text().includes('更多'))!
    await moreButton.trigger('click')
    const cancelButton = wrapper.findAll('button').find((item) => item.text() === '取消计划')!
    await cancelButton.trigger('click')
    await flushPromises()
    // 弹层里的「确认取消计划」才是真正提交的那个
    const confirm = wrapper.findAll('button').find((item) => item.text() === '确认取消计划')!
    await confirm.trigger('click')
    await flushPromises()

    expect(mocks.cancel).toHaveBeenCalledWith('p1')
    // 修复前 cancelPlan 不碰 reminderStore，这里会是 0 次，顶部铃铛要等下次进页面才降
    expect(mocks.reminderList).toHaveBeenCalledTimes(1)
  })
})

describe('三环配色与已完成任务的操作区', () => {
  const doneTask = {
    id: 't9',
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
    checkin_status: 'completed',
  }

  it('三条环用三个不同颜色，不再靠透明度区分', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()

    const strokes = wrapper.findAll('svg circle').map((c) => c.attributes('stroke'))
    const drawn = strokes.filter((s) => s && !s.includes('bg-secondary'))
    expect(new Set(drawn).size).toBe(3)
  })

  it('已完成的任务只显示「已完成」，不再挂完成/跳过/未完成原因按钮', async () => {
    mocks.detail.mockResolvedValue({ ...planDetail, status: 'active', tasks: [doneTask] })
    const { wrapper } = mountPlans()
    await flushPromises()

    expect(wrapper.text()).toContain('已完成')
    expect(wrapper.text()).not.toContain('跳过')
    expect(wrapper.text()).not.toContain('未完成原因')
    const buttons = wrapper.findAll('button').map((b) => b.text())
    expect(buttons).not.toContain('完成')
  })
})

describe('已完成状态只出现一次', () => {
  it('标题行不再重复「已完成」chip，只留右侧操作区那一处', async () => {
    const done = {
      id: 't5',
      title: '记录晨起血压',
      category: 'monitoring',
      description: null,
      // 用计划首日：当日任务区默认落在今天，越出计划区间这一天就不渲染了
      scheduled_date: '2026-11-01',
      scheduled_time: '07:30',
      frequency: null,
      duration_minutes: 5,
      completion_criteria: '早上起床后测量一次',
      checkin_type: 'boolean',
      reminder_enabled: true,
      status: 'pending',
      checkin_status: 'completed',
    }
    mocks.detail.mockResolvedValue({ ...planDetail, status: 'active', tasks: [done] })
    const { wrapper } = mountPlans()
    await flushPromises()
    // 点日期切到有任务的那一天
    const dayBtn = wrapper.findAll('[data-testid=plan-day]').find((el) => el.attributes('title')?.startsWith('2026-11-01'))
    if (dayBtn) await dayBtn.trigger('click')
    await flushPromises()

    // 只看任务行内部：概览卡里「已完成任务 / N 项」是统计标题，不算重复
    const row = wrapper.findAll('.tile').find((el) => el.text().includes('记录晨起血压'))
    expect(row).toBeTruthy()
    expect(row!.text().split('已完成').length - 1).toBe(1)
  })
})

describe('暂停、删除与三环显示', () => {
  async function openMore(wrapper: ReturnType<typeof mountPlans>['wrapper']) {
    const more = wrapper.findAll('button').find((b) => b.text().includes('更多'))
    await more!.trigger('click')
    await wrapper.vm.$nextTick()
  }

  it('执行中的计划在「更多」里给暂停，暂停中给恢复', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()
    await openMore(wrapper)
    expect(wrapper.text()).toContain('暂停计划')
    expect(wrapper.text()).not.toContain('恢复计划')

    mocks.detail.mockResolvedValue({ ...planDetail, status: 'paused' })
    const paused = mountPlans()
    await flushPromises()
    await openMore(paused.wrapper)
    expect(paused.wrapper.text()).toContain('恢复计划')
    expect(paused.wrapper.text()).not.toContain('暂停计划')
  })

  it('暂停直接调接口，不弹确认框', async () => {
    mocks.pause.mockResolvedValue({ ...planDetail, status: 'paused' })
    const { wrapper } = mountPlans()
    await flushPromises()
    await openMore(wrapper)

    await wrapper.findAll('button').find((b) => b.text() === '暂停计划')!.trigger('click')
    await flushPromises()

    expect(mocks.pause).toHaveBeenCalledWith('p1')
    expect(wrapper.text()).not.toContain('确认暂停')
  })

  it('删除要走二次确认，弹层里写清连带删掉打卡记录', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()
    await openMore(wrapper)

    await wrapper.findAll('button').find((b) => b.text() === '删除计划')!.trigger('click')
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('打卡记录会一起消失')
    expect(wrapper.text()).toContain('确认删除')
    // 只是打开弹层，还不能动接口
    expect(mocks.remove).not.toHaveBeenCalled()
  })

  it('已取消的计划不画三环', async () => {
    mocks.detail.mockResolvedValue({ ...planDetail, status: 'cancelled' })
    mocks.list.mockImplementation((includeCancelled?: boolean) =>
      Promise.resolve(includeCancelled ? [planSummary] : []),
    )
    const { wrapper } = mountPlans()
    await flushPromises()

    expect(wrapper.find('svg[aria-label="周期进度环"]').exists()).toBe(false)
  })

  it('执行中的计划仍然画三环', async () => {
    const { wrapper } = mountPlans()
    await flushPromises()
    expect(wrapper.find('svg[aria-label="周期进度环"]').exists()).toBe(true)
  })
})

/**
 * 补打卡：周期内漏掉的日子要能补，且必须记在那一天。
 * 原来计划一过期就整页变只读，最后一天过了零点再也补不上。
 */
describe('补打卡', () => {
  const today = new Date()
  const pad = (value: number) => String(value).padStart(2, '0')
  const iso = (date: Date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  const tomorrow = new Date(today)
  tomorrow.setDate(today.getDate() + 1)

  function backfillPlan() {
    return {
      ...planDetail,
      status: 'completed',
      start_date: iso(yesterday),
      end_date: iso(today),
      duration_days: 2,
      tasks: [
        {
          id: 'past-task',
          title: '记录晨起血压',
          category: 'monitoring',
          description: null,
          scheduled_date: iso(yesterday),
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
          id: 'today-task',
          title: '晚餐后散步',
          category: 'exercise',
          description: null,
          scheduled_date: iso(today),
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
    }
  }

  it('已结束的计划里，过去未完成的任务能补打并标出「补打」', async () => {
    mocks.detail.mockResolvedValue(backfillPlan())
    mocks.list.mockResolvedValue([planSummary])
    const { wrapper } = mountPlans()
    await flushPromises()

    const cells = wrapper.findAll('[data-testid="plan-day"]')
    await cells[0].trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('补打')
    expect(wrapper.text()).toContain('补记完成')
  })

  it('补打时把任务自己的日期传下去，不能落成今天', async () => {
    mocks.detail.mockResolvedValue(backfillPlan())
    mocks.list.mockResolvedValue([planSummary])
    const { wrapper } = mountPlans()
    await flushPromises()

    const cells = wrapper.findAll('[data-testid="plan-day"]')
    await cells[0].trigger('click')
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text() === '补记完成')!.trigger('click')
    await flushPromises()

    const planApi = await import('@/api')
    expect(planApi.planApi.checkin).toHaveBeenCalledWith('past-task', 'completed', undefined, iso(yesterday))
  })

  it('未来的任务仍然不给打卡按钮', async () => {
    mocks.detail.mockResolvedValue({
      ...backfillPlan(),
      status: 'active',
      start_date: iso(today),
      end_date: iso(tomorrow),
      tasks: [
        {
          ...backfillPlan().tasks[0],
          id: 'future-task',
          scheduled_date: iso(tomorrow),
        },
      ],
    })
    mocks.list.mockResolvedValue([planSummary])
    const { wrapper } = mountPlans()
    await flushPromises()

    const cells = wrapper.findAll('[data-testid="plan-day"]')
    await cells[1].trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('未到日期')
    expect(wrapper.findAll('button').some((b) => b.text() === '完成')).toBe(false)
  })
})

describe('超过一个月的长周期按月翻页视图', () => {
  it('90 天计划在周期打卡区自动切换为按月视图，支持上下月翻页', async () => {
    const longPlan = {
      ...planDetail,
      title: '3个月健康管理计划',
      duration_days: 90,
      start_date: '2026-11-01',
      end_date: '2027-01-29',
      tasks: [
        {
          id: 'tm1',
          title: '11月任务',
          category: 'monitoring',
          description: null,
          scheduled_date: '2026-11-01',
          scheduled_time: '08:00',
          frequency: 'daily',
          duration_minutes: 5,
          completion_criteria: '完成记录',
          checkin_type: 'boolean',
          reminder_enabled: true,
          status: 'pending',
          checkin_status: null,
        },
        {
          id: 'tm2',
          title: '12月任务',
          category: 'exercise',
          description: null,
          scheduled_date: '2026-12-01',
          scheduled_time: '19:00',
          frequency: 'daily',
          duration_minutes: 20,
          completion_criteria: '快走20分钟',
          checkin_type: 'boolean',
          reminder_enabled: true,
          status: 'pending',
          checkin_status: null,
        },
      ],
    }
    mocks.list.mockResolvedValue([{ ...planSummary, title: longPlan.title, duration_days: 90, start_date: longPlan.start_date, end_date: longPlan.end_date }])
    mocks.detail.mockResolvedValue(longPlan)

    const { wrapper } = mountPlans()
    await flushPromises()

    expect(wrapper.find('[data-testid="monthly-view-badge"]').exists()).toBe(true)
    // 今天（2026-12）落在计划区间内，默认定位到当月（2026年12月，共 31 天）
    expect(wrapper.find('[data-testid="month-label"]').text()).toBe('2026年12月')
    const decDays = wrapper.findAll('[data-testid="plan-day"]')
    expect(decDays).toHaveLength(31)
    await decDays[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('12月任务')

    // 翻回上个月（2026年11月，共 30 天）
    await wrapper.find('[data-testid="month-prev"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="month-label"]').text()).toBe('2026年11月')
    expect(wrapper.findAll('[data-testid="plan-day"]')).toHaveLength(30)
    expect((wrapper.find('[data-testid="month-prev"]').element as HTMLButtonElement).disabled).toBe(true)
    expect(wrapper.text()).toContain('11月任务')

    // 翻到下个月再翻到 2027年1月（只含 29 天）
    await wrapper.find('[data-testid="month-next"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="month-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="month-label"]').text()).toBe('2027年1月')
    expect(wrapper.findAll('[data-testid="plan-day"]')).toHaveLength(29)
    expect((wrapper.find('[data-testid="month-next"]').element as HTMLButtonElement).disabled).toBe(true)
  })
})
