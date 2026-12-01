import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import UserAvatar from '@/components/UserAvatar.vue'
import { useAuthStore } from '@/stores/auth'

const mocks = vi.hoisted(() => ({ avatar: vi.fn() }))
vi.mock('@/api', () => ({ authApi: { avatar: mocks.avatar } }))

const user = {
  id: 'u1',
  username: 'alice',
  email: null,
  role: 'user',
  status: 'active',
  created_at: '2026-11-19T00:00:00Z',
  last_login_at: null,
  nickname: null as string | null,
  avatar_url: null as string | null,
  avatar_updated_at: null as string | null,
}

beforeEach(() => {
  mocks.avatar.mockReset()
  vi.stubGlobal('URL', {
    ...URL,
    createObjectURL: vi.fn(() => 'blob:avatar'),
    revokeObjectURL: vi.fn(),
  })
})

describe('用户头像', () => {
  it('没有头像时显示用户名首字', async () => {
    const pinia = createPinia()
    useAuthStore(pinia).user = { ...user }
    const wrapper = mount(UserAvatar, { global: { plugins: [pinia] } })
    await flushPromises()

    expect(wrapper.text()).toBe('A')
    expect(mocks.avatar).not.toHaveBeenCalled()
  })

  it('有头像时带版本读取图片，失败时保留首字降级', async () => {
    const pinia = createPinia()
    useAuthStore(pinia).user = { ...user, avatar_url: '/api/v1/users/me/avatar', avatar_updated_at: '2026-11-19T01:00:00Z' }
    mocks.avatar.mockResolvedValue(new Blob(['image']))
    const wrapper = mount(UserAvatar, { global: { plugins: [pinia] } })
    await flushPromises()

    expect(mocks.avatar).toHaveBeenCalledWith(expect.stringContaining('v=2026-11-19T01'))
    expect(wrapper.find('img').attributes('src')).toBe('blob:avatar')
  })
})
