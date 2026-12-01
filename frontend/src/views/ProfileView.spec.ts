import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useToastStore } from '@/stores/toast'
import ProfileView from '@/views/ProfileView.vue'

/**
 * 档案页首屏：多路并发读取，任一路挂掉都得说清楚，不能只剩一片空状态。
 * 华为状态是附加信息，读失败只影响那张卡。
 */
const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  files: vi.fn(),
  emergencyEvents: vi.fn(),
  reports: vi.fn(),
  consents: vi.fn(),
  extracted: vi.fn(),
  applyExtracted: vi.fn(),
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
    upload: vi.fn(),
    extracted: mocks.extracted,
    applyExtracted: mocks.applyExtracted,
    patch: vi.fn(),
    deleteFile: vi.fn(),
    reparseFile: vi.fn(),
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
  age_source: null,
  histories: [],
  conditions: [],
  created_at: '',
  updated_at: '',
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
  mocks.extracted.mockReset()
  mocks.applyExtracted.mockReset()
  mocks.wearableStatus.mockReset().mockResolvedValue(wearableUnconfigured)
  mocks.wearableAuthorize.mockReset()
  mocks.wearableSync.mockReset()
  mocks.wearableUnbind.mockReset()
})

describe('档案页首屏', () => {
  it('全部读取成功时正常渲染，不弹提示', async () => {
    const { wrapper, pinia } = await mountProfile()
    await flushPromises()

    expect(wrapper.text()).toContain('个人中心')
    expect(useToastStore(pinia).items).toHaveLength(0)
  })

  it('档案主数据读失败时弹出后端给的文案', async () => {
    mocks.get.mockRejectedValue(new Error('档案读取 503'))
    const { pinia } = await mountProfile()
    await flushPromises()

    const toasts = useToastStore(pinia).items
    expect(toasts.map((item) => item.text)).toContain('档案读取 503')
    expect(toasts.every((item) => item.tone === 'error')).toBe(true)
  })

  it('报告列表读失败也要提示，不能静默变成空列表', async () => {
    mocks.reports.mockRejectedValue(new Error('报告服务超时'))
    const { pinia } = await mountProfile()
    await flushPromises()

    expect(useToastStore(pinia).items.map((item) => item.text)).toContain('报告服务超时')
  })

  it('急救事件是附加信息，读失败不拖垮整页', async () => {
    mocks.emergencyEvents.mockRejectedValue(new Error('事件接口挂了'))
    const { wrapper, pinia } = await mountProfile()
    await flushPromises()

    expect(useToastStore(pinia).items).toHaveLength(0)
    expect(wrapper.text()).toContain('个人中心')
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

  it('识别结果可分别勾选指标与档案字段，确认后一起写入', async () => {
    mocks.files.mockResolvedValue([
      { id: 'f1', original_filename: 'report.pdf', mime_type: 'application/pdf', file_size: 1024, parse_status: 'parsed', created_at: '' },
    ])
    mocks.extracted.mockResolvedValue({
      id: 'f1',
      parse_status: 'parsed',
      parse_message: '识别出 1 项指标、1 项档案字段',
      fields: [{ metric_code: 'systolic_bp', label: '收缩压', unit: 'mmHg', value: 148, raw: '收缩压 148' }],
      profile_fields: [{ field_key: 'height_cm', label: '身高', unit: 'cm', value: '176', raw: '身高 176' }],
    })
    mocks.applyExtracted.mockResolvedValue({ applied: 1, skipped: 0, profile_applied: 1 })

    const { wrapper } = await mountProfile()
    await flushPromises()

    const openBtn = wrapper.findAll('button').find((item) => item.text() === '识别结果')
    await openBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('指标记录')
    expect(wrapper.text()).toContain('档案字段')
    expect(wrapper.text()).toContain('身高')

    const applyBtn = wrapper.findAll('button').find((item) => item.text() === '写入 2 项')
    expect(applyBtn).toBeTruthy()
    await applyBtn!.trigger('click')
    await flushPromises()

    expect(mocks.applyExtracted).toHaveBeenCalledWith('f1', ['systolic_bp'], ['height_cm'])
  })
})