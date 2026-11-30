import { mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { describe, expect, it } from 'vitest'

import AppLogo from '@/components/AppLogo.vue'
import { useThemeStore } from '@/stores/theme'

describe('AH 品牌标志', () => {
  it('使用统一 SVG 并按尺寸展示', () => {
    const wrapper = mount(AppLogo, { props: { size: 40 }, global: { plugins: [createPinia()] } })
    const image = wrapper.get('[data-testid="app-logo"]')

    expect(image.attributes('src')).toBe('/logo.svg')
    expect(image.attributes('alt')).toBe('AlwaysHealthy')
    expect(image.attributes('style')).toContain('width: 40px')
    expect(image.attributes('style')).toContain('height: 40px')
  })

  it('深色模式使用反白资源', async () => {
    const pinia = createPinia()
    const theme = useThemeStore(pinia)
    theme.mode = 'dark'
    const wrapper = mount(AppLogo, { global: { plugins: [pinia] } })
    await wrapper.vm.$nextTick()

    expect(wrapper.get('[data-testid="app-logo"]').attributes('src')).toBe('/logo-dark.svg')
  })
})
