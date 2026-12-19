import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useToastStore } from '@/stores/toast'
import ProfileView from '@/views/ProfileView.vue'

/**
 * 档案页首屏：档案、授权、急救事件三路并发读取。华为手表卡已迁到指标趋势页，
 * 这里不再请求 /wearables/huawei，否则等于把绑定入口又塞回个人中心。
 * 体检资料与历史报告已迁到报告中心，档案页不再请求 files / reports，
 * 这条约束要钉住，否则以后又会有人把上传入口塞回来。
 */
const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  patch: vi.fn(),
  files: vi.fn(),
  emergencyEvents: vi.fn(),
  reports: vi.fn(),
  consents: vi.fn(),
}))

vi.mock('@/api', () => ({
  profileApi: {
    get: mocks.get,
    files: mocks.files,
    emergencyEvents: mocks.emergencyEvents,
    addHistory: vi.fn(),
    patch: mocks.patch,
    deleteHistory: vi.fn(),
  },
  reportApi: { list: mocks.reports },
  consentApi: { list: mocks.consents, set: vi.fn() },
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

beforeEach(() => {
  mocks.get.mockReset().mockResolvedValue(emptyProfile)
  mocks.patch.mockReset().mockResolvedValue(emptyProfile)
  mocks.files.mockReset().mockResolvedValue([])
  mocks.emergencyEvents.mockReset().mockResolvedValue([])
  mocks.reports.mockReset().mockResolvedValue([])
  mocks.consents.mockReset().mockResolvedValue([])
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

  it('回填并保存睡眠心理与饮食行为字段', async () => {
    mocks.get.mockResolvedValue({
      ...emptyProfile,
      lifestyle: {
        sleep_latency_min: 35,
        apnea_suspected: false,
        daytime_sleepiness: 'moderate',
        phq2_score: 2,
        phq9_score: 7,
        stress_level: 'high',
        function_impaired: false,
        salt_intake_high: true,
        sugary_drinks_daily: 1,
        vegetable_servings: 2,
      },
    })
    const { wrapper } = await mountProfile()
    await flushPromises()

    const value = (id: string) => (wrapper.find(`#${id}`).element as HTMLInputElement | HTMLSelectElement).value
    expect(value('sleep-latency')).toBe('35')
    expect(value('apnea')).toBe('false')
    expect(value('daytime-sleepiness')).toBe('moderate')
    expect(value('phq2')).toBe('2')
    expect(value('phq9')).toBe('7')
    expect(value('stress')).toBe('high')
    expect(value('function-impaired')).toBe('false')
    expect(value('salt-high')).toBe('true')
    expect(value('sugary-drinks')).toBe('1')
    expect(value('vegetable-servings')).toBe('2')

    const saveBtn = wrapper.findAll('button').find((btn) => btn.text() === '保存档案')
    expect(saveBtn).toBeTruthy()
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(mocks.patch).toHaveBeenCalledTimes(1)
    const body = mocks.patch.mock.calls[0][0]
    expect(body.lifestyle).toMatchObject({
      sleep_latency_min: 35,
      apnea_suspected: false,
      daytime_sleepiness: 'moderate',
      phq2_score: 2,
      phq9_score: 7,
      stress_level: 'high',
      function_impaired: false,
      salt_intake_high: true,
      sugary_drinks_daily: 1,
      vegetable_servings: 2,
    })
  })

})
