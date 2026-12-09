import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import ConversationItem from '@/components/ConversationItem.vue'

/**
 * 会话卡片从 ChatView 抽成组件，侧栏与移动端抽屉共用。
 * 三件事必须钉住：选中的会话要看得出来、删除只发一个事件不冒泡成切换、空消息有兜底文案。
 */
function mountItem(overrides: Partial<{ active: boolean; last_message: string | null; title: string }> = {}) {
  const conversation = {
    id: 'c1',
    title: overrides.title ?? '血压一直偏高怎么办',
    status: 'active',
    created_at: '2026-11-01T08:00:00Z',
    updated_at: '2026-11-02T08:00:00Z',
    last_message: 'last_message' in overrides ? overrides.last_message! : '建议先记录一周晨起血压',
  }
  return mount(ConversationItem, { props: { conversation, active: overrides.active ?? false } })
}

describe('会话卡片', () => {
  it('普通态不带 is-selected，选中态带', () => {
    expect(mountItem().classes()).not.toContain('is-selected')
    expect(mountItem({ active: true }).classes()).toContain('is-selected')
  })

  it('点卡片发出 select，点删除只发 remove 且不带上 select', async () => {
    const wrapper = mountItem()
    await wrapper.trigger('click')
    expect(wrapper.emitted('select')?.[0]).toEqual(['c1'])

    await wrapper.get('button[title="删除对话"]').trigger('click')
    expect(wrapper.emitted('remove')?.[0]).toEqual(['c1'])
    // 删除是 stop 过的，不能顺带把会话切过去
    expect(wrapper.emitted('select')).toHaveLength(1)
  })

  it('回车等同点击，键盘也能切会话', async () => {
    const wrapper = mountItem()
    await wrapper.trigger('keydown.enter')
    expect(wrapper.emitted('select')?.[0]).toEqual(['c1'])
  })

  it('没有消息时显示兜底文案，不留一个空白行', () => {
    expect(mountItem({ last_message: null }).text()).toContain('暂无消息')
    expect(mountItem({ last_message: '' }).text()).toContain('暂无消息')
  })

  it('标题直接顶格，不再为首字头像留位置', () => {
    const wrapper = mountItem({ title: '睡眠质量很差怎么调' })
    expect(wrapper.text()).toContain('睡眠质量很差怎么调')
    // 首字头像块已删除，结构里不再有 28px 的独立头像块
    expect(wrapper.find('.conversation-item > span[aria-hidden="true"]').exists()).toBe(false)
  })
})