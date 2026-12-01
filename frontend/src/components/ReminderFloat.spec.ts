import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it } from 'vitest'

import ReminderFloat from '@/components/ReminderFloat.vue'

const EMPTY = { template: '<div />' }

async function mountFloat(unread = 0) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: EMPTY },
      { path: '/reminders', component: EMPTY },
    ],
  })
  await router.push('/')
  await router.isReady()
  const wrapper = mount(ReminderFloat, {
    props: { unread },
    global: { plugins: [router] },
  })
  // happy-dom 不做真实布局，这里给浮窗一个确定的尺寸与起点
  const el = wrapper.get('[data-testid="reminder-float"]').element as HTMLElement
  el.getBoundingClientRect = () => ({ left: 1000, top: 24, width: 44, height: 44 }) as DOMRect
  Object.defineProperty(el, 'offsetWidth', { configurable: true, value: 44 })
  Object.defineProperty(el, 'offsetHeight', { configurable: true, value: 44 })
  await flushPromises()
  return { wrapper, router, el }
}

function pointer(type: string, x: number, y: number) {
  return new MouseEvent(type, { clientX: x, clientY: y, button: 0, bubbles: true })
}

beforeEach(() => {
  localStorage.clear()
})

describe('待办提醒浮窗拖拽', () => {
  it('默认贴右上角，未读数决定圆形还是椭圆', async () => {
    const { wrapper } = await mountFloat(0)
    const float = wrapper.get('[data-testid="reminder-float"]')
    expect(float.classes()).toContain('right-5')
    expect(float.classes()).toContain('top-4')
    expect(float.classes()).toContain('w-11')
    expect(float.attributes('style')).toBeUndefined()
  })

  it('拖动后改存 left/top 并写入 localStorage', async () => {
    const { wrapper, el } = await mountFloat(2)
    el.dispatchEvent(pointer('pointerdown', 1000, 24))
    window.dispatchEvent(pointer('pointermove', 900, 200))
    window.dispatchEvent(pointer('pointerup', 900, 200))
    await flushPromises()

    const style = wrapper.get('[data-testid="reminder-float"]').attributes('style') ?? ''
    expect(style).toContain('left: 900px')
    expect(style).toContain('top: 200px')
    expect(JSON.parse(localStorage.getItem('ah_reminder_float_pos') ?? '{}')).toEqual({ x: 900, y: 200 })
  })

  it('拖动松手后补发的 click 被吞掉，等抑制窗口过去后点击仍能进待办页', async () => {
    const { wrapper, router, el } = await mountFloat(1)
    el.dispatchEvent(pointer('pointerdown', 1000, 24))
    window.dispatchEvent(pointer('pointermove', 850, 260))
    window.dispatchEvent(pointer('pointerup', 850, 260))
    // 浏览器在 pointerup 之后补发的 click：不能当成点击
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/')

    // 抑制窗口过去后，用户真正点一下还是要能进待办页
    await new Promise((resolve) => setTimeout(resolve, 320))
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/reminders')
  })

  it('位移小于阈值不算拖动，仍可点击', async () => {
    const { wrapper, router, el } = await mountFloat(1)
    el.dispatchEvent(pointer('pointerdown', 1000, 24))
    window.dispatchEvent(pointer('pointermove', 1002, 25))
    window.dispatchEvent(pointer('pointerup', 1002, 25))
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()

    expect(wrapper.get('[data-testid="reminder-float"]').attributes('style')).toBeUndefined()
    expect(router.currentRoute.value.path).toBe('/reminders')
  })

  it('重新挂载时读取上次位置，并夹回可视区', async () => {
    localStorage.setItem('ah_reminder_float_pos', JSON.stringify({ x: 100, y: 120 }))
    const first = await mountFloat(0)
    expect(first.wrapper.get('[data-testid="reminder-float"]').attributes('style')).toContain('left: 100px')

    // 存的是大屏坐标，换到小屏后右下角要收进来
    localStorage.setItem('ah_reminder_float_pos', JSON.stringify({ x: 5000, y: 5000 }))
    const second = await mountFloat(0)
    const style = second.wrapper.get('[data-testid="reminder-float"]').attributes('style') ?? ''
    expect(style).not.toContain('left: 5000px')
    expect(style).not.toContain('top: 5000px')
  })

  it('存储内容损坏时退回默认位置', async () => {
    localStorage.setItem('ah_reminder_float_pos', '{bad json')
    const { wrapper } = await mountFloat(0)
    expect(wrapper.get('[data-testid="reminder-float"]').attributes('style')).toBeUndefined()
  })
})
