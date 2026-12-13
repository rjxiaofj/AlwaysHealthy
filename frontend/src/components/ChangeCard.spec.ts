import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import ChangeCard, { type ChangeCardMeta } from '@/components/ChangeCard.vue'

const push = vi.fn()

vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))

function mountCard(meta: ChangeCardMeta) {
  return mount(ChangeCard, { props: { meta, time: '12/14 12:00' } })
}

describe('ChangeCard', () => {
  it('计划卡显示版本、周期、任务数与改动计数', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 2,
      to_version: 3,
      duration_days: 7,
      task_count: 21,
      counts: { changed: 3, added: 1, removed: 2 },
      total: 6,
      status: 'pending',
      items: [],
    })

    const text = wrapper.text()
    expect(text).toContain('计划已修改')
    expect(text).toContain('v2 → v3')
    expect(text).toContain('7 天')
    expect(text).toContain('21 项任务')
    expect(text).toContain('待确认')
    // 三个统计块各显示自己的数字
    expect(text).toContain('改动')
    expect(text).toContain('新增')
    expect(text).toContain('删除')
  })

  it('首次生成不显示「计划已修改」', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'created',
      plan_id: 'p1',
      to_version: 1,
      duration_days: 14,
      task_count: 42,
      counts: { changed: 0, added: 42, removed: 0 },
      total: 42,
      items: [],
    })
    expect(wrapper.text()).toContain('计划已生成')
    expect(wrapper.text()).not.toContain('计划已修改')
  })

  it('改动明细按「旧 → 新」展示，新增与删除分别标出', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      counts: { changed: 1, added: 1, removed: 1 },
      total: 3,
      items: [
        { date: '2026-12-14', slot: '午餐', before: '清炒虾仁', after: '辣子鸡丁' },
        { date: '2026-12-15', slot: '运动', after: '快走 30 分钟' },
        { date: '2026-12-16', slot: '睡眠', before: '22:30 上床' },
      ],
    })

    const text = wrapper.text()
    expect(text).toContain('12/14')
    expect(text).toContain('清炒虾仁')
    expect(text).toContain('辣子鸡丁')
    expect(text).toContain('新增')
    expect(text).toContain('快走 30 分钟')
    expect(text).toContain('移除')
    expect(text).toContain('22:30 上床')
  })

  it('超过展示上限时提示还有多少处', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      counts: { changed: 12, added: 0, removed: 0 },
      total: 12,
      detail_total: 12,
      items: Array.from({ length: 3 }, (_, i) => ({
        date: '2026-12-14',
        slot: '午餐',
        before: `旧菜${i}`,
        after: `新菜${i}`,
      })),
    })
    expect(wrapper.text()).toContain('还有 9 处改动')
  })

  it('没有明细时只画标题与计数，不渲染空列表', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      counts: { changed: 0, added: 0, removed: 0 },
      total: 0,
      items: [],
    })
    expect(wrapper.find('.change-card-items').exists()).toBe(false)
    expect(wrapper.text()).toContain('计划已更新')
  })

  it('档案更正卡显示字段名、单位与前后值', () => {
    const wrapper = mountCard({
      kind: 'answer_revision',
      status: 'done',
      total: 2,
      items: [
        { field: 'weight_kg', label: '体重', before: 88, after: 92, unit: 'kg' },
        { field: 'height_cm', label: '身高', before: 175, after: 178, unit: 'cm' },
      ],
    })

    const text = wrapper.text()
    expect(text).toContain('档案已更正')
    expect(text).toContain('体重')
    expect(text).toContain('88 kg')
    expect(text).toContain('92 kg')
    expect(text).toContain('身高')
    expect(text).toContain('175 cm')
  })

  it('没有旧值时显示「未记录」，不显示成空白或 0', () => {
    const wrapper = mountCard({
      kind: 'answer_revision',
      status: 'done',
      total: 1,
      items: [{ field: 'waist_cm', label: '腰围', before: null, after: 92, unit: 'cm' }],
    })
    expect(wrapper.text()).toContain('未记录')
    expect(wrapper.text()).toContain('92 cm')
  })

  it('已生效与已放弃的状态文案不同', () => {
    const base: ChangeCardMeta = {
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      counts: { changed: 1, added: 0, removed: 0 },
      total: 1,
      items: [],
    }
    expect(mountCard({ ...base, status: 'approved' }).text()).toContain('已生效')
    expect(mountCard({ ...base, status: 'rejected' }).text()).toContain('已放弃')
  })

  it('点「查看这一版计划」跳到计划页', async () => {
    push.mockReset()
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'plan-9',
      from_version: 1,
      to_version: 2,
      counts: { changed: 1, added: 0, removed: 0 },
      total: 1,
      items: [],
    })
    await wrapper.find('.change-card-link').trigger('click')
    await flushPromises()
    expect(push).toHaveBeenCalledWith({ path: '/plans', query: { plan: 'plan-9' } })
  })
})

describe('ChangeCard 三餐汇总', () => {
  it('三餐换菜汇总成一句，不逐条占据明细', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      counts: { changed: 15, added: 0, removed: 0 },
      total: 15,
      detail_total: 2,
      meal_summary: { changed: 13, added: 0, removed: 0 },
      items: [
        { date: '2026-12-14', slot: '监测', before: '测血压', after: '测血压并记录' },
        { date: '2026-12-15', slot: '运动', before: '散步', after: '快走' },
      ],
    })

    const text = wrapper.text()
    expect(text).toContain('三餐：13 餐换了菜')
    // 明细总共 2 条、全展示了，不该再报「还有 13 处」——那 13 处是三餐，已经单独说了
    expect(text).not.toContain('还有')
  })

  it('没有三餐变化时不显示汇总行', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      counts: { changed: 1, added: 0, removed: 0 },
      total: 1,
      meal_summary: { changed: 0, added: 0, removed: 0 },
      items: [{ date: '2026-12-14', slot: '监测', before: 'A', after: 'B' }],
    })
    expect(wrapper.text()).not.toContain('三餐：')
  })

  it('被新版顶掉的卡片显示「已替换」', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      counts: { changed: 1, added: 0, removed: 0 },
      total: 1,
      status: 'superseded',
      items: [],
    })
    expect(wrapper.text()).toContain('已替换')
  })
})

describe('ChangeCard 首次生成', () => {
  it('首次生成不列任务明细，只给构成说明', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'created',
      plan_id: 'p1',
      to_version: 1,
      duration_days: 7,
      task_count: 39,
      counts: { changed: 0, added: 39, removed: 0 },
      total: 39,
      meal_summary: { changed: 0, added: 21, removed: 0 },
      items: Array.from({ length: 8 }, (_, i) => ({
        date: '2026-12-13',
        slot: '监测',
        after: `任务${i}`,
      })),
    })

    // 全是新增，逐条列出来等于把任务清单抄一遍
    expect(wrapper.find('.change-card-items').exists()).toBe(false)
    expect(wrapper.find('.change-card-stats').exists()).toBe(false)
    expect(wrapper.text()).toContain('计划已生成')
    expect(wrapper.text()).toContain('39 项任务')
  })
})

describe('ChangeCard 首次生成的构成说明', () => {
  it('说明多少项监测任务与多少项三餐，不出现「还有 N 处改动」', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'created',
      plan_id: 'p1',
      to_version: 1,
      duration_days: 7,
      task_count: 39,
      counts: { changed: 0, added: 39, removed: 0 },
      total: 39,
      meal_summary: { changed: 0, added: 21, removed: 0 },
      items: [],
    })

    const text = wrapper.text()
    expect(text).toContain('包含 18 项监测与习惯任务、21 项三餐')
    expect(text).not.toContain('还有 39 处改动')
  })
})

describe('ChangeCard 合并展示', () => {
  it('合并后的多天条目显示「等 N 天」', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      counts: { changed: 0, added: 0, removed: 4 },
      total: 4,
      detail_total: 1,
      items: [
        {
          date: '2026-12-13',
          dates: ['2026-12-13', '2026-12-15', '2026-12-17', '2026-12-19'],
          day_count: 4,
          slot: '监测',
          before: '晨起称重',
        },
      ],
    })

    const text = wrapper.text()
    expect(text).toContain('12/13 等 4 天')
    expect(text).toContain('晨起称重')
    // 合并成一行，不再报「还有 3 处」
    expect(text).not.toContain('还有')
  })
})

describe('ChangeCard 三餐不影响结构调整计数', () => {
  it('只有三餐变化时标题是「三餐已调整」，统计块不显示', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      structural: 0,
      counts: { changed: 0, added: 0, removed: 0 },
      total: 16,
      detail_total: 0,
      meal_summary: { changed: 16, added: 0, removed: 0 },
      items: [],
    })

    const text = wrapper.text()
    expect(text).toContain('三餐已调整')
    expect(text).not.toContain('计划已修改')
    expect(wrapper.find('.change-card-stats').exists()).toBe(false)
    expect(text).toContain('三餐：16 餐换了菜')
  })

  it('有结构调整时统计块只报调整数，不含三餐', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'revised',
      plan_id: 'p1',
      from_version: 1,
      to_version: 2,
      structural: 4,
      counts: { changed: 0, added: 0, removed: 4 },
      total: 20,
      detail_total: 1,
      meal_summary: { changed: 16, added: 0, removed: 0 },
      items: [{ date: '2026-12-13', dates: ['2026-12-13', '2026-12-15'], day_count: 2, slot: '监测', before: '晨起称重' }],
    })

    const text = wrapper.text()
    expect(text).toContain('计划已修改')
    // 只保留非零项：删除 4，不摆「改动 0 / 新增 0」两个空格子
    const stats = wrapper.findAll('.change-card-stat-value').map((n) => n.text())
    expect(stats).toEqual(['4'])
    expect(text).toContain('删除')
    expect(text).toContain('三餐：16 餐换了菜')
  })
})

describe('ChangeCard 不要左侧竖条', () => {
  it('卡片本身不带 position:relative 的伪元素竖条', () => {
    const wrapper = mountCard({
      kind: 'plan_change',
      action: 'created',
      plan_id: 'p1',
      to_version: 1,
      task_count: 3,
      counts: { changed: 0, added: 3, removed: 0 },
      total: 3,
      items: [],
    })
    const card = wrapper.find('.change-card')
    const style = getComputedStyle(card.element)
    // 竖条靠 ::before 画的，去掉后不再需要定位上下文
    expect(style.position).not.toBe('relative')
  })
})
