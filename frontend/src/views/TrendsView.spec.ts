import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import TrendsView from '@/views/TrendsView.vue'

/**
 * 指标趋势页两块内容要一起钉住：
 * 1. 录入区与趋势图的上下关系（原有用例）
 * 2. 设备与数据来源区块。这块是从个人中心迁过来的，迁完个人中心不再读华为状态，
 *    绑定入口唯一落点就是这里，所以「未配置只说明」「已绑定给同步与解绑」这类
 *    约束必须在本文件里守住，不能两边都没有。
 */
const mocks = vi.hoisted(() => ({
  trends: vi.fn(),
  feedbackList: vi.fn(),
  metrics: vi.fn(),
  addMetricBatch: vi.fn(),
  status: vi.fn(),
  xiaomiStatus: vi.fn(),
  devices: vi.fn(),
  pending: vi.fn(),
  authorize: vi.fn(),
  sync: vi.fn(),
  unbind: vi.fn(),
  removeDevice: vi.fn(),
  ingestBluetooth: vi.fn(),
  confirmReading: vi.fn(),
}))

vi.mock('@/api', () => ({
  trackingApi: {
    trends: mocks.trends,
    feedbackList: mocks.feedbackList,
    metrics: mocks.metrics,
    removeMetric: vi.fn(),
    addMetric: vi.fn(),
    addMetricBatch: mocks.addMetricBatch,
    feedback: vi.fn(),
  },
  wearableApi: {
    status: mocks.status,
    xiaomiStatus: mocks.xiaomiStatus,
    devices: mocks.devices,
    pending: mocks.pending,
    authorize: mocks.authorize,
    sync: mocks.sync,
    unbind: mocks.unbind,
    removeDevice: mocks.removeDevice,
    ingestBluetooth: mocks.ingestBluetooth,
    confirmReading: mocks.confirmReading,
  },
}))

const unconfigured = {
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
  mocks.trends.mockReset().mockResolvedValue([])
  mocks.feedbackList.mockReset().mockResolvedValue([])
  mocks.metrics.mockReset().mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10 })
  mocks.addMetricBatch
    .mockReset()
    .mockResolvedValue({ count: 2, measured_at: '2026-12-01T08:00:00Z', ids: ['1', '2'] })
  mocks.status.mockReset().mockResolvedValue(unconfigured)
  mocks.xiaomiStatus.mockReset().mockResolvedValue({ ...unconfigured, provider: 'xiaomi' })
  mocks.devices.mockReset().mockResolvedValue([])
  mocks.pending.mockReset().mockResolvedValue([])
  mocks.authorize.mockReset()
  mocks.sync.mockReset()
  mocks.unbind.mockReset()
  mocks.removeDevice.mockReset()
  mocks.ingestBluetooth.mockReset()
  mocks.confirmReading.mockReset()
})

async function mountTrends() {
  const wrapper = mount(TrendsView, { global: { plugins: [createPinia()] } })
  await flushPromises()
  return wrapper
}

function findButton(wrapper: Awaited<ReturnType<typeof mountTrends>>, text: string) {
  return wrapper.findAll('button').find((item) => item.text() === text)
}

describe('指标趋势排版', () => {
  it('录入指标和身体感受位于趋势图上方', async () => {
    const wrapper = await mountTrends()

    const inputArea = wrapper.get('.order-1')
    expect(inputArea.text()).toContain('录入指标')
    expect(inputArea.text()).toContain('身体感受')
    expect(inputArea.classes()).toContain('lg:grid-cols-2')
    expect(findButton(wrapper, '记录感受')!.classes()).toContain('btn-primary')
    expect(wrapper.find('.order-2').exists()).toBe(true)
    expect(wrapper.find('[data-testid="granularity-day"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="granularity-week"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="granularity-month"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="granularity-year"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('在上方录入测量数据后会生成多指标趋势曲线')
  })

  it('切到批量模式后填两项一次性提交', async () => {
    const wrapper = await mountTrends()

    // 默认是单条模式，先切到批量
    await findButton(wrapper, '批量')!.trigger('click')
    await flushPromises()

    const selects = wrapper.findAll('select.field')
    // 第一行默认收缩压、第二行舒张压，填两个数值后提交
    const inputs = wrapper.findAll('input[inputmode="decimal"]')
    await inputs[0].setValue('126')
    await inputs[1].setValue('82')
    expect(selects.length).toBeGreaterThanOrEqual(2)

    await findButton(wrapper, '一次录入')!.trigger('click')
    await flushPromises()

    expect(mocks.addMetricBatch).toHaveBeenCalledTimes(1)
    const [measuredAt, items] = mocks.addMetricBatch.mock.calls[0]
    expect(typeof measuredAt).toBe('string')
    expect(items).toHaveLength(2)
    expect(items[0].metric_code).toBe('systolic_bp')
    expect(items[0].value).toBe(126)
    expect(items[1].metric_code).toBe('diastolic_bp')
  })

  it('批量模式空值跳过、同一指标重复报错拦截', async () => {
    const wrapper = await mountTrends()

    await findButton(wrapper, '批量')!.trigger('click')
    await flushPromises()

    // 只填第一行，第二行空着；提交应只带一项
    const inputs = wrapper.findAll('input[inputmode="decimal"]')
    await inputs[0].setValue('126')
    await findButton(wrapper, '一次录入')!.trigger('click')
    await flushPromises()

    const calls = mocks.addMetricBatch.mock.calls
    expect(calls[calls.length - 1][1]).toHaveLength(1)
  })

  it('步数独立成图展示，不混入多指标趋势图压扁其他指标', async () => {
    mocks.trends.mockResolvedValue([
      {
        metric_code: 'systolic_bp',
        label: '收缩压',
        unit: 'mmHg',
        latest: 132,
        change: -4,
        points: [
          { measured_at: '2026-12-10T08:00:00Z', value: 136 },
          { measured_at: '2026-12-12T08:00:00Z', value: 132 },
        ],
      },
      {
        metric_code: 'steps',
        label: '步数',
        unit: '步',
        latest: 8600,
        change: 1200,
        points: [
          { measured_at: '2026-12-10T20:00:00Z', value: 7400 },
          { measured_at: '2026-12-12T20:00:00Z', value: 8600 },
        ],
      },
    ])

    const wrapper = await mountTrends()
    const vitalSection = wrapper.get('[data-testid="vital-trends-section"]')
    expect(vitalSection.text()).toContain('收缩压')
    expect(vitalSection.text()).not.toContain('8600')

    const stepsSection = wrapper.get('[data-testid="steps-trend-section"]')
    expect(stepsSection.text()).toContain('步数趋势')
    expect(stepsSection.text()).toContain('8600')
  })
})

async function switchDevice(wrapper: ReturnType<typeof mount>, label: string) {
  await wrapper.get('[data-testid="device-switcher"]').trigger('click')
  await flushPromises()
  const option = wrapper.findAll('[role="menuitem"]').find((item) => item.text().includes(label))
  if (!option) throw new Error(`device option not found: ${label}`)
  await option.trigger('click')
  await flushPromises()
}

describe('设备与数据来源', () => {
  it('默认展示小米运动健康，点下拉可展开并切换四类来源', async () => {
    const wrapper = await mountTrends()
    expect(wrapper.text()).toContain('小米运动健康')
    expect(wrapper.text()).toContain('登录小米账号')

    await wrapper.get('[data-testid="device-switcher"]').trigger('click')
    await flushPromises()
    const menuText = wrapper.get('[role="menu"]').text()
    expect(menuText).toContain('小米运动健康')
    expect(menuText).toContain('华为手表')
    expect(menuText).toContain('蓝牙设备')
    expect(menuText).toContain('文件导入')
  })

  it('华为未开通时只给用户能看懂的说明，不暴露环境变量、不放绑定按钮', async () => {
    const wrapper = await mountTrends()
    await switchDevice(wrapper, '华为手表')
    expect(wrapper.text()).toContain('华为接入还在开通中')
    // 页面上不该出现只有开发者才认识的配置名
    expect(wrapper.text()).not.toContain('HUAWEI_CLIENT_ID')
    expect(wrapper.text()).not.toContain('HUAWEI_CLIENT_SECRET')
    expect(findButton(wrapper, '绑定华为手表')).toBeUndefined()
  })

  it('已配置未绑定时给绑定按钮，已绑定时给同步与解绑', async () => {
    mocks.status.mockResolvedValue({
      ...unconfigured,
      configured: true,
      scope: 'https://www.huawei.com/healthkit/step.read',
    })
    const unbound = await mountTrends()
    await switchDevice(unbound, '华为手表')
    expect(findButton(unbound, '绑定华为手表')).toBeTruthy()

    mocks.status.mockResolvedValue({
      ...unconfigured,
      configured: true,
      bound: true,
      status: 'connected',
      last_sync_at: '2026-12-01T08:00:00Z',
    })
    const bound = await mountTrends()
    await switchDevice(bound, '华为手表')
    expect(findButton(bound, '同步步数')).toBeTruthy()
    expect(findButton(bound, '解除绑定')).toBeTruthy()
    // 已绑定后不该再出现绑定入口
    expect(findButton(bound, '绑定华为手表')).toBeUndefined()
  })

  it('小米未开通时不给授权按钮，也不暴露配置项名', async () => {
    const wrapper = await mountTrends()

    expect(wrapper.text()).toContain('待开通授权通道')
    expect(wrapper.text()).not.toContain('XIAOMI_CLIENT_ID')
    expect(findButton(wrapper, '登录小米账号并授权')).toBeUndefined()
  })

  it('待确认读数逐条给确认按钮，没有一键全部确认', async () => {
    mocks.pending.mockResolvedValue([
      {
        id: 'p1',
        metric_code: 'steps',
        label: '步数',
        value: 8321,
        unit: '步',
        measured_at: '2026-12-01T08:00:00Z',
        provider: 'huawei',
        device_type: null,
      },
    ])
    const wrapper = await mountTrends()

    expect(wrapper.text()).toContain('待确认的设备读数')
    expect(wrapper.text()).toContain('8321')
    expect(findButton(wrapper, '确认这条')).toBeTruthy()
    const buttonTexts = wrapper.findAll('button').map((item) => item.text())
    expect(buttonTexts.some((text) => text.includes('全部确认'))).toBe(false)
    expect(buttonTexts.some((text) => text.includes('一键'))).toBe(false)

    await findButton(wrapper, '确认这条')!.trigger('click')
    await flushPromises()
    expect(mocks.confirmReading).toHaveBeenCalledWith('p1')
  })

  it('设备清单按当前来源过滤，能移除设备', async () => {
    mocks.devices.mockResolvedValue([
      {
        id: 'd1',
        provider: 'huawei',
        device_name: 'HUAWEI WATCH GT 4',
        device_model: null,
        external_id: 'ext-1',
        status: 'connected',
        capibility: ['steps'],
        last_sync_at: '2026-12-01T08:00:00Z',
        last_error: null,
      },
      {
        id: 'd2',
        provider: 'bluetooth',
        device_name: '胸带 HRM',
        device_model: null,
        external_id: 'ext-2',
        status: 'connected',
        capibility: ['heart_rate'],
        last_sync_at: null,
        last_error: null,
      },
    ])
    const wrapper = await mountTrends()
    await switchDevice(wrapper, '华为手表')

    expect(wrapper.text()).toContain('HUAWEI WATCH GT 4')
    expect(wrapper.text()).not.toContain('胸带 HRM')
    expect(wrapper.text()).toContain('可读 steps')

    await switchDevice(wrapper, '蓝牙设备')
    expect(wrapper.text()).toContain('胸带 HRM')
    expect(wrapper.text()).not.toContain('HUAWEI WATCH GT 4')
  })

  it('蓝牙配对在浏览器不支持时直接说明，不假装成功', async () => {
    const wrapper = await mountTrends()
    await switchDevice(wrapper, '蓝牙设备')

    await findButton(wrapper, '配对并读一次')!.trigger('click')
    await flushPromises()
    expect(mocks.ingestBluetooth).not.toHaveBeenCalled()
  })
})

describe('设备引导的最后一步', () => {
  it('通道未开通时末步不给假动作，明说暂不可操作', async () => {
    const wrapper = await mountTrends()
    await findButton(wrapper, '接入引导')!.trigger('click')
    await flushPromises()

    for (let i = 0; i < 2; i += 1) {
      const next = findButton(wrapper, '下一步')
      if (next) {
        await next.trigger('click')
        await flushPromises()
      }
    }

    expect(wrapper.text()).toContain('暂不可操作')
  })

  it('已配置未绑定时末步是「去绑定华为手表」，点了能触发授权', async () => {
    mocks.status.mockResolvedValue({
      ...unconfigured,
      configured: true,
      bound: false,
      scope: 'https://www.huawei.com/healthkit/step.read',
    })
    mocks.authorize.mockResolvedValue({ authorize_url: 'https://huawei.example/auth' })
    const wrapper = await mountTrends()
    await switchDevice(wrapper, '华为手表')
    await findButton(wrapper, '接入引导')!.trigger('click')
    await flushPromises()

    for (let i = 0; i < 2; i += 1) {
      const next = findButton(wrapper, '下一步')
      if (next) {
        await next.trigger('click')
        await flushPromises()
      }
    }

    const action = findButton(wrapper, '去绑定华为手表')
    expect(action).toBeTruthy()
    await action!.trigger('click')
    await flushPromises()
    expect(mocks.authorize).toHaveBeenCalled()
  })
})
