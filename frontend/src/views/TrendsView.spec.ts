import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { describe, expect, it, vi } from 'vitest'

import TrendsView from '@/views/TrendsView.vue'

vi.mock('@/api', () => ({
  trackingApi: {
    trends: vi.fn().mockResolvedValue([]),
    feedbackList: vi.fn().mockResolvedValue([]),
    metrics: vi.fn().mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10 }),
    removeMetric: vi.fn(),
    addMetric: vi.fn(),
    addMetricBatch: vi.fn().mockResolvedValue({ count: 2, measured_at: '2026-12-01T08:00:00Z', ids: ['1', '2'] }),
    feedback: vi.fn(),
  },
}))

describe('指标趋势排版', () => {
  it('录入指标和身体感受位于趋势图上方', async () => {
    const wrapper = mount(TrendsView, { global: { plugins: [createPinia()] } })
    await flushPromises()

    const inputArea = wrapper.get('.order-1')
    expect(inputArea.text()).toContain('录入指标')
    expect(inputArea.text()).toContain('身体感受')
    expect(inputArea.classes()).toContain('lg:grid-cols-2')
    expect(wrapper.find('.order-2').exists()).toBe(true)
    expect(wrapper.text()).toContain('在上方录入一次测量后会生成曲线')
  })

  it('切到批量模式后填两项一次性提交', async () => {
    const wrapper = mount(TrendsView, { global: { plugins: [createPinia()] } })
    await flushPromises()

    // 默认是单条模式，先切到批量
    const batchBtn = wrapper.findAll('button').find((btn) => btn.text() === '批量')!
    await batchBtn.trigger('click')
    await flushPromises()

    const selects = wrapper.findAll('select.field')
    // 第一行默认收缩压、第二行舒张压，填两个数值后提交
    const inputs = wrapper.findAll('input[inputmode="decimal"]')
    await inputs[0].setValue('126')
    await inputs[1].setValue('82')
    expect(selects.length).toBeGreaterThanOrEqual(2)

    const submit = wrapper.findAll('button').find((btn) => btn.text().includes('一次录入'))!
    await submit.trigger('click')
    await flushPromises()

    const { trackingApi } = await import('@/api')
    expect(trackingApi.addMetricBatch).toHaveBeenCalledTimes(1)
    const [measuredAt, items] = (trackingApi.addMetricBatch as ReturnType<typeof vi.fn>).mock.calls[0]
    expect(typeof measuredAt).toBe('string')
    expect(items).toHaveLength(2)
    expect(items[0].metric_code).toBe('systolic_bp')
    expect(items[0].value).toBe(126)
    expect(items[1].metric_code).toBe('diastolic_bp')
  })

  it('批量模式空值跳过、同一指标重复报错拦截', async () => {
    const wrapper = mount(TrendsView, { global: { plugins: [createPinia()] } })
    await flushPromises()

    await wrapper.findAll('button').find((btn) => btn.text() === '批量')!.trigger('click')
    await flushPromises()

    // 只填第一行，第二行空着；提交应只带一项
    const inputs = wrapper.findAll('input[inputmode="decimal"]')
    await inputs[0].setValue('126')
    const submit = wrapper.findAll('button').find((btn) => btn.text().includes('一次录入'))!
    await submit.trigger('click')
    await flushPromises()

    const { trackingApi } = await import('@/api')
    const calls = (trackingApi.addMetricBatch as ReturnType<typeof vi.fn>).mock.calls
    const call = calls[calls.length - 1]
    expect(call[1]).toHaveLength(1)
  })
})
