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
})
