import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useToastStore } from '@/stores/toast'
import ProfileView from '@/views/ProfileView.vue'

/**
 * 档案页首屏：档案、授权、急救事件、华为状态四路并发读取。
 * 体检资料与历史报告已迁到报告中心，档案页不再请求 files / reports，
 * 这条约束要钉住，否则以后又会有人把上传入口塞回来。
 */
const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  files: vi.fn(),
  emergencyEvents: vi.fn(),
  reports: vi.fn(),
  consents: vi.fn(),
  wearableStatus: vi.fn(),
  wearableAuthorize: vi.fn(),
  wearableSync: vi.fn(),
  wearableUnbind: vi.fn(),
}))

vi.mock('@/api', () => ({
  profileApi: {
    get: mocks.get,
    files: mocks.files,
    emergencyEvents: mocks.emergencyEvents,
    addHistory: vi.fn(),
    patch: vi.fn(),
    deleteHistory: vi.fn(),
  },
  reportApi: { list: mocks.reports },
  consentApi: { list: mocks.consents, set: vi.fn() },
  wearableApi: {
    status: mocks.wearableStatus,
    authorize: mocks.wearableAuthorize,
    sync: mocks.wearableSync,
    unbind: mocks.wearableUnbind,
  },
  authApi: { avatar: vi.fn(), uploadAvatar: vi.fn(), me: vi.fn() },
}))

async function mountProfile(query: Record<string, string> = {}) {
  const pinia = createPinia()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/profile', component: { template: '<div />' } }],
  })
  await router.push({ path: '/profile', query })
  await router.isReady()
  const wrapper = mount(ProfileView, {
    global: { plugins: [pinia, router], stubs: { RouterLink: true } },
  })
  return { wrapper, pinia, router }
}

const emptyProfile = {
  id: 'u1',
  birth_date: null,
  sex: null,
  height_cm: null,
  weight_kg: null,
  waist_cm: null,
  occupation: null,
  lifestyle: {},
  age: null,
  age_years: null,
  profile_version: 3,
  medical_histories: [],
}

const wearableUnconfigured = {
  provider: 'huawei',
  configured: false,
  bound: false,
  status: 'unbound',
  scope: null,
  access_expires_at: null,
  last_sync_at: null,
  last_error: null,
  sync_metric: 'steps',
}

beforeEach(() => {
  mocks.get.mockReset().mockResolvedValue(emptyProfile)
  mocks.files.mockReset().mockResolvedValue([])
  mocks.emergencyEvents.mockReset().mockResolvedValue([])
  mocks.reports.mockReset().mockResolvedValue([])
  mocks.consents.mockReset().mockResolvedValue([])
  mocks.wearableStatus.mockReset().mockResolvedValue(wearableUnconfigured)
  mocks.wearableAuthorize.mockReset()
  mocks.wearableSync.mockReset()
  mocks.wearableUnbind.mockReset()
})

describe('档案页首屏', () => {
  it('档案主数据读失败时弹出后端给的文案', async () => {
    mocks.get.mockRejectedValue(new Error('档案读取 503'))
    const { pinia } = await mountProfile()
    await flushPromises()

    const toasts = useToastStore(pinia).items
    expect(toasts.map((item) => item.text)).toContain('档案读取 503')
    expect(toasts.every((item) => item.tone === 'error')).toBe(true)
  })

  it('急救事件是附加信息，读失败不拖垮整页', async () => {
    mocks.emergencyEvents.mockRejectedValue(new Error('事件接口挂了'))
    const { wrapper, pinia } = await mountProfile()
    await flushPromises()

    expect(useToastStore(pinia).items).toHaveLength(0)
    expect(wrapper.text()).toContain('个人中心')
  })

  it('档案页不再读体检资料与历史报告，两类内容都归报告中心', async () => {
    const { wrapper } = await mountProfile()
    await flushPromises()

    expect(mocks.files).not.toHaveBeenCalled()
    expect(mocks.reports).not.toHaveBeenCalled()
    const titles = wrapper.findAll('h2').map((item) => item.text())
    expect(titles).not.toContain('体检资料')
    expect(titles).not.toContain('历史报告')
  })

  it('页头不显示档案版本号，只留一句快照说明', async () => {
    const { wrapper } = await mountProfile()
    await flushPromises()

    const text = wrapper.text()
    expect(text).not.toContain('档案版本 v')
    expect(text).toContain('历史评估按当时的档案计算')
  })

  it('授权记录不展示政策版本号', async () => {
    mocks.consents.mockResolvedValue([
      {
        id: 'c1',
        consent_type: 'health_data',
        label: '健康数据处理',
        policy_version: 'v1',
        consent_status: 'granted',
        consented_at: '2026-11-01T08:00:00Z',
        revoked_at: null,
      },
    ])
    const { wrapper } = await mountProfile()
    await flushPromises()

    const text = wrapper.text()
    expect(text).not.toContain('政策 v1')
    expect(text).toContain('健康数据处理')
  })

  it('未配置华为凭据时只说明，不放绑定按钮', async () => {
    const { wrapper } = await mountProfile()
    await flushPromises()

    expect(wrapper.text()).toContain('未配置')
    expect(wrapper.text()).toContain('HUAWEI_CLIENT_ID')
    const button = wrapper.findAll('button').find((item) => item.text() === '绑定华为手表')
    expect(button).toBeUndefined()
  })

  it('已配置未绑定时给绑定按钮，已绑定时给同步与解绑', async () => {
    mocks.wearableStatus.mockResolvedValue({
      ...wearableUnconfigured,
      configured: true,
      scope: 'https://www.huawei.com/healthkit/step.read',
    })
    const { wrapper } = await mountProfile()
    await flushPromises()
    expect(wrapper.findAll('button').some((item) => item.text() === '绑定华为手表')).toBe(true)

    mocks.wearableStatus.mockResolvedValue({
      ...wearableUnconfigured,
      configured: true,
      bound: true,
      status: 'connected',
      last_sync_at: '2026-12-01T08:00:00Z',
    })
    const bound = await mountProfile()
    await flushPromises()
    expect(bound.wrapper.findAll('button').some((item) => item.text() === '同步步数')).toBe(true)
    expect(bound.wrapper.findAll('button').some((item) => item.text() === '解除绑定')).toBe(true)
  })

  it('回调带回 connected 时提示一次并清掉查询参数', async () => {
    const { pinia, router } = await mountProfile({ wearable: 'connected' })
    await flushPromises()

    expect(useToastStore(pinia).items.map((item) => item.text)).toContain('华为手表已绑定，可以同步步数了')
    expect(router.currentRoute.value.query.wearable).toBeUndefined()
  })
})
