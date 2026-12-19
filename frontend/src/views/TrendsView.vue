<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { trackingApi, wearableApi } from '@/api'
import type { FeedbackRecord, MetricRow, PendingReading, Trend, WearableDevice, WearableStatus } from '@/api/types'
import type { Bluetooth as BluetoothApi } from '@/types/bluetooth'
import AppIcon from '@/components/AppIcon.vue'
import DeviceGuidePopover from '@/components/DeviceGuidePopover.vue'
import EmptyState from '@/components/EmptyState.vue'
import MultiTrendChart from '@/components/MultiTrendChart.vue'
import { useToastStore } from '@/stores/toast'
import { localDateTimeInput } from '@/utils/datetime'

const toast = useToastStore()

const metrics = [
  { code: 'systolic_bp', label: '收缩压', unit: 'mmHg' },
  { code: 'diastolic_bp', label: '舒张压', unit: 'mmHg' },
  { code: 'weight_kg', label: '体重', unit: 'kg' },
  { code: 'sleep_hours', label: '睡眠时长', unit: 'h' },
  { code: 'fasting_glucose', label: '空腹血糖', unit: 'mmol/L' },
  { code: 'waist_cm', label: '腰围', unit: 'cm' },
  { code: 'heart_rate', label: '静息心率', unit: 'bpm' },
  { code: 'steps', label: '步数', unit: '步' },
]

const trends = ref<Trend[]>([])
const days = ref(30)
const busy = ref(false)
const metricError = ref('')
const feedbackError = ref('')
type ChartGranularity = 'day' | 'week' | 'month' | 'year'
const chartGranularity = ref<ChartGranularity>('day')
const SERIES_COLORS = ['#3b82f6', '#ef4444', '#10b981', '#f59e0b', '#8b5cf6', '#ec4899', '#06b6d4', '#84cc16']

const form = ref({
  metric_code: 'systolic_bp',
  value: '',
  measured_at: localDateTimeInput(),
  fasting: true,
})

// 批量录入：同一测量时间下一次性填多条指标。逐条录血压/血糖/体重太磨人，
// 体检或晨起量完一组数值时尤其明显，所以给一个多行表单。
type BatchRow = { metric_code: string; value: string }
const entryMode = ref<'single' | 'batch'>('single')
const batchTime = ref(localDateTimeInput())
const batchBusy = ref(false)
const batchRows = ref<BatchRow[]>([
  { metric_code: 'systolic_bp', value: '' },
  { metric_code: 'diastolic_bp', value: '' },
])

const usedBatchCodes = computed(() => new Set(batchRows.value.map((row) => row.metric_code)))

function unitOf(code: string): string {
  return metrics.find((item) => item.code === code)?.unit || ''
}

// 新行默认选第一个还没用上的指标，全用过了就回到第一个，交给用户改
function addBatchRow() {
  const next = metrics.find((item) => !usedBatchCodes.value.has(item.code)) || metrics[0]
  batchRows.value.push({ metric_code: next.code, value: '' })
}

function removeBatchRow(index: number) {
  if (batchRows.value.length <= 1) return
  batchRows.value.splice(index, 1)
}

async function submitBatch() {
  const measuredAt = new Date(batchTime.value)
  if (!batchTime.value || Number.isNaN(measuredAt.getTime())) {
    toast.error('选择测量时间')
    return
  }
  const seen = new Set<string>()
  const items: { metric_code: string; value: number }[] = []
  for (const row of batchRows.value) {
    if (!row.value.trim()) continue
    const value = Number(row.value)
    if (Number.isNaN(value)) {
      toast.error(`${metrics.find((m) => m.code === row.metric_code)?.label || row.metric_code} 不是有效数值`)
      return
    }
    if (seen.has(row.metric_code)) {
      toast.error(`${metrics.find((m) => m.code === row.metric_code)?.label || row.metric_code} 填了两次`)
      return
    }
    seen.add(row.metric_code)
    items.push({ metric_code: row.metric_code, value })
  }
  if (!items.length) {
    toast.error('至少填一项指标')
    return
  }
  batchBusy.value = true
  try {
    const result = await trackingApi.addMetricBatch(measuredAt.toISOString(), items)
    toast.success(`已录入 ${result.count} 项指标`)
    batchRows.value = [
      { metric_code: 'systolic_bp', value: '' },
      { metric_code: 'diastolic_bp', value: '' },
    ]
    await reloadAll()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '批量录入失败')
  } finally {
    batchBusy.value = false
  }
}

const currentUnit = computed(() => metrics.find((item) => item.code === form.value.metric_code)?.unit || '')

function bucketDate(iso: string, mode: ChartGranularity): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10)
  const y = date.getFullYear()
  const m = date.getMonth()
  const d = date.getDate()
  if (mode === 'year') {
    return `${y}-01-01`
  }
  if (mode === 'month') {
    return `${y}-${String(m + 1).padStart(2, '0')}-01`
  }
  if (mode === 'week') {
    const local = new Date(y, m, d)
    const offset = (local.getDay() + 6) % 7
    local.setDate(local.getDate() - offset)
    return `${local.getFullYear()}-${String(local.getMonth() + 1).padStart(2, '0')}-${String(local.getDate()).padStart(2, '0')}`
  }
  return `${y}-${String(m + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`
}

function aggregatePoints(points: Trend['points'], mode: ChartGranularity) {
  const groups = new Map<string, { sum: number; count: number }>()
  for (const pt of points) {
    const val = Number(pt.value)
    if (!Number.isFinite(val)) continue
    const key = bucketDate(pt.measured_at, mode)
    const entry = groups.get(key) || { sum: 0, count: 0 }
    entry.sum += val
    entry.count += 1
    groups.set(key, entry)
  }
  return Array.from(groups.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, { sum, count }]) => ({
      measured_at: `${key}T08:00:00Z`,
      value: Number((sum / count).toFixed(2)),
    }))
}

const activeTrends = computed(() => trends.value.filter((item) => item.points.length > 0))
// 步数数值量级（数千至上万）与血压、体重、血糖等体征差距过大，单独拉出成图，避免压扁其他指标曲线
const vitalTrends = computed(() => activeTrends.value.filter((item) => item.metric_code !== 'steps'))
const stepsTrend = computed(() => activeTrends.value.find((item) => item.metric_code === 'steps') || null)

const multiSeries = computed(() =>
  vitalTrends.value.map((item) => ({
    key: item.metric_code,
    label: item.label,
    unit: item.unit,
    points: aggregatePoints(item.points, chartGranularity.value),
  })),
)

const stepsSeries = computed(() => {
  const item = stepsTrend.value
  if (!item) return []
  return [
    {
      key: item.metric_code,
      label: item.label,
      unit: item.unit,
      points: aggregatePoints(item.points, chartGranularity.value),
    },
  ]
})

async function setGranularity(mode: ChartGranularity) {
  chartGranularity.value = mode
  if (mode === 'year' && days.value < 365) {
    days.value = 365
    await reloadAll()
  } else if (mode === 'month' && days.value < 90) {
    days.value = 90
    await reloadAll()
  } else if (mode === 'week' && days.value < 30) {
    days.value = 30
    await reloadAll()
  }
}

const feedback = ref({
  mood_status: '',
  fatigue_level: '',
  physical_feeling: '',
  execution_difficulty: '',
})
const feedbackBusy = ref(false)
const feedbacks = ref<FeedbackRecord[]>([])

const metricRows = ref<MetricRow[]>([])
const metricTotal = ref(0)
const metricPage = ref(1)
const metricBusy = ref('')
const metricLoading = ref(false)
const metricPageSize = 10

const sourceLabels: Record<string, string> = {
  manual: '手动录入',
  document: '体检资料',
  wearable: '设备读数',
}

const moodLabels: Record<string, string> = { good: '平稳', fair: '一般', low: '低落' }
const fatigueLabels: Record<string, string> = { low: '轻', medium: '中', high: '重' }

function feedbackSummary(item: FeedbackRecord) {
  const parts = []
  if (item.mood_status) parts.push(`情绪${moodLabels[item.mood_status] || item.mood_status}`)
  if (item.fatigue_level) parts.push(`疲劳${fatigueLabels[item.fatigue_level] || item.fatigue_level}`)
  if (item.physical_feeling) parts.push(item.physical_feeling)
  if (item.execution_difficulty) parts.push(`执行困难：${item.execution_difficulty}`)
  return parts.join('，')
}

function resetFeedback() {
  feedback.value = { mood_status: '', fatigue_level: '', physical_feeling: '', execution_difficulty: '' }
}

async function submitFeedback() {
  feedbackError.value = ''
  const payload: Record<string, unknown> = {}
  if (feedback.value.mood_status) payload.mood_status = feedback.value.mood_status
  if (feedback.value.fatigue_level) payload.fatigue_level = feedback.value.fatigue_level
  if (feedback.value.physical_feeling.trim()) payload.physical_feeling = feedback.value.physical_feeling.trim()
  if (feedback.value.execution_difficulty.trim()) {
    payload.execution_difficulty = feedback.value.execution_difficulty.trim()
  }
  if (!Object.keys(payload).length) {
    feedbackError.value = '请至少填写或选择一项身体感受后再提交'
    toast.error('至少记录一项')
    return
  }
  feedbackBusy.value = true
  try {
    await trackingApi.feedback(payload)
    toast.success('已记录，感受不会自动当作指标变化')
    resetFeedback()
    feedbacks.value = await trackingApi.feedbackList(days.value)
  } catch (error) {
    const msg = error instanceof Error ? error.message : '记录失败'
    feedbackError.value = msg
    toast.error(msg)
  } finally {
    feedbackBusy.value = false
  }
}

async function loadMetrics(page = metricPage.value) {
  metricLoading.value = true
  try {
    const data = await trackingApi.metrics(page, metricPageSize, [], days.value)
    metricRows.value = data.items
    metricTotal.value = data.total
    metricPage.value = data.page
  } catch (error) {
    // 明细读失败只提示，不把上面的趋势图清空
    toast.error(error instanceof Error ? error.message : '读取测量明细失败')
  } finally {
    metricLoading.value = false
  }
}

async function removeMetric(row: MetricRow) {
  if (!window.confirm(`删除 ${new Date(row.measured_at).toLocaleString('zh-CN')} 的${row.label}记录？`)) return
  metricBusy.value = row.id
  try {
    await trackingApi.removeMetric(row.id)
    toast.success('记录已删除')
    // 删掉当前页最后一条时回退一页，避免停在空白页
    const nextPage = metricRows.value.length === 1 && metricPage.value > 1 ? metricPage.value - 1 : metricPage.value
    await load()
    await loadMetrics(nextPage)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    metricBusy.value = ''
  }
}

async function load() {
  const codes = metrics.map((item) => item.code)
  try {
    const [trendList, feedbackList] = await Promise.all([
      trackingApi.trends(codes, days.value),
      trackingApi.feedbackList(days.value).catch(() => []),
    ])
    trends.value = trendList
    feedbacks.value = feedbackList
  } catch (error) {
    // 曲线读不出来时要说明白，不能只留一块「还没有指标记录」的空状态
    toast.error(error instanceof Error ? error.message : '读取指标失败')
    return
  }
}

async function reloadAll() {
  await load()
  await loadMetrics(1)
}

async function submit() {
  metricError.value = ''
  const value = Number(form.value.value)
  if (!value || Number.isNaN(value)) {
    metricError.value = '请填写有效数值'
    toast.error('填写有效数值')
    return
  }
  // 时间框被清空时 new Date('') 是 Invalid Date，直接 toISOString 会抛 RangeError，
  // 用户会在提示里看到「Invalid time value」这种英文
  const measuredAt = new Date(form.value.measured_at)
  if (!form.value.measured_at || Number.isNaN(measuredAt.getTime())) {
    metricError.value = '请选择有效的测量时间'
    toast.error('选择测量时间')
    return
  }
  busy.value = true
  try {
    await trackingApi.addMetric(form.value.metric_code, value, measuredAt.toISOString(), {
      fasting: form.value.metric_code === 'fasting_glucose' ? form.value.fasting : undefined,
    })
    toast.success('已记录')
    form.value.value = ''
    await reloadAll()
  } catch (error) {
    const rawMsg = error instanceof Error ? error.message : '记录失败'
    const msg = rawMsg.includes('请求参数不符合要求')
      ? '数值超出合理范围，请核对后重新输入'
      : rawMsg
    metricError.value = msg
    toast.error(msg)
  } finally {
    busy.value = false
  }
}

// ---------- 设备与数据来源 ----------
// 设备绑定原在个人中心，用户口径是「指标趋势这里才是录入和看数的地方」，
// 所以整块迁到这里。四类来源并列，每类只暴露它自己真能做的动作。

const providerTabs = [
  { key: 'xiaomi', label: '小米运动健康', hint: '登录小米账号授权后同步运动健康数据' },
  { key: 'huawei', label: '华为手表', hint: 'Health Kit 授权，只读基础步数' },
  { key: 'bluetooth', label: '蓝牙设备', hint: '浏览器直连标准 GATT 服务' },
  { key: 'file', label: '文件导入', hint: '体检报告在报告中心上传后确认写入' },
] as const
type ProviderKey = (typeof providerTabs)[number]['key']

const provider = ref<ProviderKey>('xiaomi')
const providerMenuOpen = ref(false)
const providerWrap = ref<HTMLElement | null>(null)
const guideOpen = ref(false)
const activeProviderTab = computed(() => providerTabs.find((item) => item.key === provider.value) || providerTabs[0])

function selectProvider(key: ProviderKey) {
  provider.value = key
  providerMenuOpen.value = false
}

function onDevicePointerDown(event: PointerEvent) {
  if (!providerMenuOpen.value) return
  const target = event.target as Node | null
  if (providerWrap.value && target && !providerWrap.value.contains(target)) {
    providerMenuOpen.value = false
  }
}

function onDeviceKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && providerMenuOpen.value) {
    providerMenuOpen.value = false
  }
}
const huawei = ref<WearableStatus | null>(null)
const xiaomi = ref<WearableStatus | null>(null)
const devices = ref<WearableDevice[]>([])
const pendingReadings = ref<PendingReading[]>([])
const deviceBusy = ref('')
// 蓝牙配对过程中的一句话状态。配不上时这里说的是浏览器给的拒绝原因，
// 比一个转不停的按钮有用
const bluetoothState = ref('')

const providerDevices = computed(() => devices.value.filter((item) => item.provider === provider.value))
const providerLabel: Record<string, string> = {
  huawei: '华为',
  xiaomi: '小米',
  bluetooth: '蓝牙',
  file: '文件',
}
const deviceStatusLabels: Record<string, string> = {
  pending_auth: '待授权',
  connected: '已连接',
  paused: '已暂停',
  unbound: '已解绑',
  error: '异常',
}

function deviceTime(value: string | null): string {
  if (!value) return '未同步'
  return new Date(value).toLocaleString('zh-CN')
}

async function loadDevices() {
  // 四路各自兜底：任何一路读失败只影响它那块，不能把趋势图一起拖成空白
  const [huaweiStatus, xiaomiStatus, deviceList, pendingList] = await Promise.all([
    wearableApi.status().catch(() => null),
    wearableApi.xiaomiStatus().catch(() => null),
    wearableApi.devices().catch(() => []),
    wearableApi.pending(days.value).catch(() => []),
  ])
  huawei.value = huaweiStatus
  xiaomi.value = xiaomiStatus
  devices.value = deviceList
  pendingReadings.value = pendingList
}

/**
 * 引导浮层最后一步该显示什么动作。
 * 只按当前真实状态给：能绑就给「绑定」，已绑给「同步步数」，
 * 通道没开通就没有动作，浮层里直接说「暂不可操作」，不让用户对着灰按钮猜。
 */
const guideActionLabel = computed(() => {
  if (provider.value === 'huawei') {
    if (!huawei.value?.configured) return ''
    return huawei.value.bound ? '同步步数' : '去绑定华为手表'
  }
  if (provider.value === 'xiaomi') {
    return xiaomi.value?.configured ? '去授权小米账号' : ''
  }
  return ''
})

function runGuideAction() {
  guideOpen.value = false
  if (provider.value === 'huawei') {
    if (!huawei.value?.configured) return
    void (huawei.value.bound ? syncHuawei() : connectHuawei())
    return
  }
  if (provider.value === 'xiaomi' && xiaomi.value?.configured) {
    void connectXiaomi()
  }
}

async function connectHuawei() {
  if (!huawei.value?.configured) {
    toast.error('华为接入还在开通中，暂时不能绑定')
    return
  }
  deviceBusy.value = 'huawei-auth'
  try {
    const data = await wearableApi.authorize()
    // 授权在华为自己的页面完成，回跳由后端回调接收，再跳回本页
    window.location.href = data.url
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '华为授权发起失败')
    deviceBusy.value = ''
  }
}

async function syncHuawei() {
  deviceBusy.value = 'huawei-sync'
  try {
    const result = await wearableApi.sync()
    toast.success(`已同步 ${result.days} 天步数，新增 ${result.written} 条，更新 ${result.updated} 条`)
    await Promise.all([loadDevices(), reloadAll()])
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '同步失败')
  } finally {
    deviceBusy.value = ''
  }
}

async function unbindHuawei() {
  if (!window.confirm('解除绑定后不再读取华为步数，已同步的记录保留。继续？')) return
  deviceBusy.value = 'huawei-unbind'
  try {
    await wearableApi.unbind()
    toast.success('已解除华为手表绑定')
    await loadDevices()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '解绑失败')
  } finally {
    deviceBusy.value = ''
  }
}

async function connectXiaomi() {
  deviceBusy.value = 'xiaomi-auth'
  try {
    const data = await wearableApi.xiaomiAuthorize()
    window.location.href = data.url
  } catch (error) {
    // 后端在通道未实现时会明确回一句，照原样给用户看，不要编一个「网络错误」
    toast.error(error instanceof Error ? error.message : '小米通道暂未接入')
  } finally {
    deviceBusy.value = ''
  }
}

async function removeDevice(item: WearableDevice) {
  if (!window.confirm(`移除设备「${item.device_name}」？已同步的读数不会被删除。`)) return
  deviceBusy.value = item.id
  try {
    await wearableApi.removeDevice(item.id)
    toast.success('设备已移除')
    await loadDevices()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '移除失败')
  } finally {
    deviceBusy.value = ''
  }
}

// 心率测量的标准 GATT 服务与特征值
const HEART_RATE_SERVICE = 'heart_rate'
const HEART_RATE_CHARACTERISTIC = 'heart_rate_measurement'

async function pairBluetooth() {
  const bluetooth = (navigator as Navigator & { bluetooth?: BluetoothApi }).bluetooth
  if (!bluetooth) {
    toast.error('当前浏览器不支持 Web Bluetooth，请用 Chrome 或 Edge，并确保页面是 https 或 localhost')
    return
  }
  deviceBusy.value = 'bluetooth'
  bluetoothState.value = '正在选择设备'
  try {
    const device = await bluetooth.requestDevice({
      filters: [{ services: [HEART_RATE_SERVICE] }],
      optionalServices: [HEART_RATE_SERVICE],
    })
    bluetoothState.value = `正在连接 ${device.name || '设备'}`
    const server = await device.gatt?.connect()
    if (!server) throw new Error('设备没有提供 GATT 服务')
    const service = await server.getPrimaryService(HEART_RATE_SERVICE)
    const characteristic = await service.getCharacteristic(HEART_RATE_CHARACTERISTIC)
    bluetoothState.value = '正在读取心率'
    const value = await characteristic.readValue()
    // 心率测量值：flags 在第一个字节，bit0 置位时值占两个字节（uint16 小端）
    const flags = value.getUint8(0)
    const heartRate = flags & 0x01 ? value.getUint16(1, true) : value.getUint8(1)
    await wearableApi.ingestBluetooth({
      external_id: device.id,
      device_name: device.name || '蓝牙心率设备',
      metric_code: 'heart_rate',
      value: heartRate,
      unit: 'bpm',
      measured_at: new Date().toISOString(),
    })
    toast.success(`已记录心率 ${heartRate} bpm，等待你在下面确认`)
    bluetoothState.value = ''
    await Promise.all([loadDevices(), reloadAll()])
  } catch (error) {
    // 用户在浏览器选择框里点取消抛的是 NotFoundError，不该报成失败
    const name = error instanceof DOMException ? error.name : ''
    bluetoothState.value = ''
    if (name === 'NotFoundError') return
    toast.error(error instanceof Error ? error.message : '蓝牙读取失败')
  } finally {
    deviceBusy.value = ''
  }
}

async function confirmReading(item: PendingReading) {
  deviceBusy.value = item.id
  try {
    await wearableApi.confirmReading(item.id)
    toast.success(`${item.label} ${item.value} ${item.unit} 已确认`)
    await Promise.all([loadDevices(), reloadAll()])
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '确认失败')
  } finally {
    deviceBusy.value = ''
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', onDevicePointerDown)
  document.addEventListener('keydown', onDeviceKeydown)
  reloadAll()
  loadDevices()
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDevicePointerDown)
  document.removeEventListener('keydown', onDeviceKeydown)
})
</script>

<template>
  <div class="flex flex-col gap-4">
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <h1 class="page-title">指标趋势</h1>
          <p class="page-subtitle">只做描述性统计，单次变化不能说明病情变化</p>
        </div>
        <div class="flex items-end gap-2">
          <div>
            <label class="label" for="days">观察范围</label>
            <select id="days" v-model.number="days" class="field w-[110px]" @change="reloadAll">
              <option :value="7">7 天</option>
              <option :value="30">30 天</option>
              <option :value="90">90 天</option>
              <option :value="365">1 年</option>
            </select>
          </div>
        </div>
      </div>
    </section>

    <!-- 录入是主操作，放在图表上方；桌面端双卡片，移动端自然堆叠 -->
    <div class="flex flex-col gap-4">
      <section class="glass card-pad order-2" data-testid="vital-trends-section">
        <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 class="card-title !mb-0">多指标趋势图</h2>
            <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              体征与代谢指标同图展示（步数已单独成图）；悬停曲线可查看同期各项数值
            </p>
          </div>
          <div class="segment !w-auto shrink-0" role="tablist" aria-label="趋势图时间维度">
            <button
              class="segment-item !px-3"
              :class="{ 'is-active': chartGranularity === 'day' }"
              type="button"
              data-testid="granularity-day"
              @click="setGranularity('day')"
            >
              日视图
            </button>
            <button
              class="segment-item !px-3"
              :class="{ 'is-active': chartGranularity === 'week' }"
              type="button"
              data-testid="granularity-week"
              @click="setGranularity('week')"
            >
              周视图
            </button>
            <button
              class="segment-item !px-3"
              :class="{ 'is-active': chartGranularity === 'month' }"
              type="button"
              data-testid="granularity-month"
              @click="setGranularity('month')"
            >
              月视图
            </button>
            <button
              class="segment-item !px-3"
              :class="{ 'is-active': chartGranularity === 'year' }"
              type="button"
              data-testid="granularity-year"
              @click="setGranularity('year')"
            >
              年视图
            </button>
          </div>
        </div>

        <div v-if="multiSeries.length">
          <MultiTrendChart :series="multiSeries" />
        </div>
        <EmptyState v-else title="还没有可展示的指标记录" description="在上方录入测量数据后会生成多指标趋势曲线" />

        <div v-if="vitalTrends.length" class="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
          <div
            v-for="(item, idx) in vitalTrends"
            :key="item.metric_code"
            class="rounded-[12px] border px-3 py-2.5"
            :style="{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }"
          >
            <div class="flex items-center gap-1.5">
              <span class="inline-block h-2 w-2 rounded-full" :style="{ background: SERIES_COLORS[idx % SERIES_COLORS.length] }" />
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ item.label }}</span>
            </div>
            <p class="mt-1 text-[15px] font-semibold tabular-nums">
              {{ item.latest ?? '-' }}
              <span class="text-[11px] font-normal" :style="{ color: 'var(--color-text-tertiary)' }">{{ item.unit }}</span>
            </p>
            <p
              class="mt-0.5 text-[11px] tabular-nums"
              :style="{ color: item.change && item.change > 0 ? 'var(--color-danger)' : item.change && item.change < 0 ? 'var(--color-success)' : 'var(--color-text-tertiary)' }"
            >
              {{ item.change === null ? '样本不足' : `变化 ${item.change > 0 ? '+' : ''}${item.change}` }}
            </p>
          </div>
        </div>
      </section>

      <!-- 步数趋势独立展示：与上方时间维度（日/周/月/年）联动，独立纵轴避免压缩其他指标曲线 -->
      <section v-if="stepsTrend" class="glass card-pad order-3" data-testid="steps-trend-section">
        <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 class="card-title !mb-0">步数趋势</h2>
            <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              日常活动步数单独成图，随上方日/周/月/年视图同步切换
            </p>
          </div>
          <div class="flex items-baseline gap-3">
            <span class="text-[15px] font-semibold tabular-nums">
              {{ stepsTrend.latest ?? '-' }}
              <span class="text-[11px] font-normal" :style="{ color: 'var(--color-text-tertiary)' }">{{ stepsTrend.unit }}</span>
            </span>
            <span
              class="text-[11px] tabular-nums"
              :style="{ color: stepsTrend.change && stepsTrend.change > 0 ? 'var(--color-success)' : stepsTrend.change && stepsTrend.change < 0 ? 'var(--color-danger)' : 'var(--color-text-tertiary)' }"
            >
              {{ stepsTrend.change === null ? '样本不足' : `变化 ${stepsTrend.change > 0 ? '+' : ''}${stepsTrend.change}` }}
            </span>
          </div>
        </div>
        <MultiTrendChart :series="stepsSeries" />
      </section>

      <div class="order-1 grid items-stretch gap-4 lg:grid-cols-2">
        <section class="glass card-pad">
          <div class="mb-3 flex items-center justify-between gap-2">
            <h2 class="card-title !mb-0">录入指标</h2>
            <!-- 单条 / 批量切换：晨起一次测好几项时，逐条提交太慢 -->
            <div class="segment !w-auto shrink-0">
              <button
                class="segment-item !px-3"
                :class="{ 'is-active': entryMode === 'single' }"
                type="button"
                @click="entryMode = 'single'"
              >
                单条
              </button>
              <button
                class="segment-item !px-3"
                :class="{ 'is-active': entryMode === 'batch' }"
                type="button"
                @click="entryMode = 'batch'"
              >
                批量
              </button>
            </div>
          </div>

          <div v-if="entryMode === 'single'" class="flex flex-col gap-3">
            <div>
              <label class="label" for="metric">指标</label>
              <select id="metric" v-model="form.metric_code" class="field">
                <option v-for="item in metrics" :key="item.code" :value="item.code">{{ item.label }}（{{ item.unit }}）</option>
              </select>
            </div>
            <div>
              <label class="label" for="value">数值 {{ currentUnit }}</label>
              <input id="value" v-model="form.value" class="field" inputmode="decimal" placeholder="例如 126" />
            </div>
            <div>
              <label class="label" for="time">测量时间</label>
              <input id="time" v-model="form.measured_at" class="field" type="datetime-local" />
            </div>
            <label v-if="form.metric_code === 'fasting_glucose'" class="flex items-center gap-2 text-[12px]">
              <input v-model="form.fasting" type="checkbox" />
              空腹八小时以上
            </label>
            <button class="btn btn-primary" :disabled="busy" @click="submit">{{ busy ? '保存中' : '记录' }}</button>
            <p v-if="metricError" role="alert" class="text-[12px]" :style="{ color: 'var(--color-danger)' }" data-testid="metric-error">
              {{ metricError }}
            </p>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              血压建议静坐五分钟后测量，体重建议晨起空腹同一台秤。单位与测量条件会一起保存。
            </p>
          </div>

          <div v-else class="flex flex-col gap-3">
            <div>
              <label class="label" for="batch-time">测量时间（整批共用）</label>
              <input id="batch-time" v-model="batchTime" class="field" type="datetime-local" />
            </div>
            <div class="flex flex-col gap-2">
              <div
                v-for="(row, index) in batchRows"
                :key="index"
                class="flex items-center gap-2"
              >
                <select v-model="row.metric_code" class="field min-w-0 flex-1">
                  <option v-for="item in metrics" :key="item.code" :value="item.code">{{ item.label }}</option>
                </select>
                <input
                  v-model="row.value"
                  class="field w-[110px] shrink-0"
                  inputmode="decimal"
                  :placeholder="unitOf(row.metric_code) || '数值'"
                />
                <button
                  class="btn btn-ghost !px-3 shrink-0"
                  type="button"
                  :disabled="batchRows.length <= 1"
                  aria-label="删除这项"
                  @click="removeBatchRow(index)"
                >
                  删除
                </button>
              </div>
            </div>
            <div class="flex gap-2">
              <button class="btn btn-ghost flex-1" type="button" @click="addBatchRow">再来一项</button>
              <button class="btn btn-primary flex-1" :disabled="batchBusy" @click="submitBatch">
                {{ batchBusy ? '保存中' : '一次录入' }}
              </button>
            </div>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              同一时间测的多项指标一起提交，空着的行会被跳过。数值超出合理范围时整批不会写入。
            </p>
          </div>
        </section>

        <section class="glass card-pad">
          <h2 class="card-title">身体感受</h2>
          <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            记录主观感受，不参与风险分级
          </p>
          <div class="mt-3 flex flex-col gap-3">
            <div>
              <label class="label" for="mood">情绪状态</label>
              <select id="mood" v-model="feedback.mood_status" class="field">
                <option value="">未填写</option>
                <option value="good">平稳</option>
                <option value="fair">一般</option>
                <option value="low">低落</option>
              </select>
            </div>
            <div>
              <label class="label" for="fatigue">疲劳程度</label>
              <select id="fatigue" v-model="feedback.fatigue_level" class="field">
                <option value="">未填写</option>
                <option value="low">轻</option>
                <option value="medium">中</option>
                <option value="high">重</option>
              </select>
            </div>
            <div>
              <label class="label" for="feeling">身体感受</label>
              <textarea
                id="feeling"
                v-model="feedback.physical_feeling"
                class="field h-16 resize-none"
                placeholder="例如 下午容易犯困，走两层楼有点喘"
              />
            </div>
            <div>
              <label class="label" for="difficulty">执行困难</label>
              <input id="difficulty" v-model="feedback.execution_difficulty" class="field" placeholder="例如 加班太晚没时间运动" />
            </div>
            <button class="btn btn-primary" :disabled="feedbackBusy" @click="submitFeedback">
              {{ feedbackBusy ? '保存中' : '记录感受' }}
            </button>
            <p v-if="feedbackError" role="alert" class="text-[12px]" :style="{ color: 'var(--color-danger)' }" data-testid="feedback-error">
              {{ feedbackError }}
            </p>
          </div>
        </section>
      </div>
    </div>

    <section class="glass card-pad">
      <div class="card-head">
        <div class="min-w-0">
          <h2 class="card-title">设备与数据来源</h2>
          <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            设备读数先记为待确认，只进趋势图；你逐条确认后才会参与评估
          </p>
        </div>
      </div>

      <!-- 单设备下拉切换栏：默认展示当前设备，点下拉即可在小米/华为/蓝牙/文件之间切换 -->
      <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
        <div ref="providerWrap" class="relative">
          <button
            class="device-select-trigger"
            type="button"
            data-testid="device-switcher"
            :aria-expanded="providerMenuOpen"
            @click="providerMenuOpen = !providerMenuOpen"
          >
            <span class="flex min-w-0 flex-col text-left">
              <span class="text-[13px] font-medium">{{ activeProviderTab.label }}</span>
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ activeProviderTab.hint }}</span>
            </span>
            <AppIcon
              name="chevron-right"
              :size="16"
              class="shrink-0 transition-transform duration-150"
              :class="providerMenuOpen ? '-rotate-90' : 'rotate-90'"
            />
          </button>

          <div v-if="providerMenuOpen" class="device-select-menu glass-strong" role="menu" aria-label="切换设备来源">
            <button
              v-for="tab in providerTabs"
              :key="tab.key"
              class="device-select-option"
              :class="{ 'is-active': provider === tab.key }"
              type="button"
              role="menuitem"
              @click="selectProvider(tab.key)"
            >
              <span class="min-w-0 flex-1 text-left">
                <span class="block text-[12px] font-medium">{{ tab.label }}</span>
                <span class="block text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ tab.hint }}</span>
              </span>
              <AppIcon v-if="provider === tab.key" name="check" :size="14" class="shrink-0" />
            </button>
          </div>
        </div>

        <div class="relative">
          <button class="btn btn-ghost !px-3 !py-1.5 text-[11px]" type="button" @click="guideOpen = !guideOpen">
            接入引导
            <AppIcon name="chevron-right" :size="15" class="rotate-90" />
          </button>
          <DeviceGuidePopover
            v-if="guideOpen"
            :provider="provider"
            :action-label="guideActionLabel"
            @close="guideOpen = false"
            @action="runGuideAction"
          />
        </div>
      </div>

      <!-- 小米运动健康：分步登录授权引导，未配置凭据时不伪造绑定按钮与数据 -->
      <div v-if="provider === 'xiaomi'" class="mt-3 rounded-[14px] border p-3.5" :style="{ borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <p class="text-[13px] font-medium">小米运动健康接入</p>
          <span class="chip" :class="xiaomi?.bound ? 'chip-active' : 'chip-muted'">
            {{ xiaomi?.bound ? '已授权' : xiaomi?.configured ? '可登录授权' : '待开通授权通道' }}
          </span>
        </div>

        <ol class="mt-3 grid gap-2 sm:grid-cols-3">
          <li class="xiaomi-step">
            <span class="xiaomi-step-no">1</span>
            <div>
              <p class="text-[12px] font-medium">登录小米账号</p>
              <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">跳转小米官方授权页完成账号登录</p>
            </div>
          </li>
          <li class="xiaomi-step">
            <span class="xiaomi-step-no">2</span>
            <div>
              <p class="text-[12px] font-medium">同意数据授权</p>
              <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">确认授权同步步数、心率等健康指标</p>
            </div>
          </li>
          <li class="xiaomi-step">
            <span class="xiaomi-step-no">3</span>
            <div>
              <p class="text-[12px] font-medium">回跳确认入账</p>
              <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">读数自动回到下方待确认列表，逐条确认后进评估</p>
            </div>
          </li>
        </ol>

        <div class="mt-3 flex flex-wrap items-center justify-between gap-2 border-t pt-3" :style="{ borderColor: 'var(--color-border)' }">
          <p v-if="xiaomi?.configured" class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
            {{ xiaomi.bound ? `最近同步 ${deviceTime(xiaomi.last_sync_at)}` : '点击右侧按钮即可跳转小米账号登录并授权数据读取。' }}
          </p>
          <p v-else class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            小米开放平台通道尚未配置企业凭据，配置生效后这里将直接开放「登录小米账号并授权」入口。
          </p>
          <button
            v-if="xiaomi?.configured"
            class="btn btn-primary !px-3.5 !py-1.5 text-[12px]"
            type="button"
            :disabled="deviceBusy === 'xiaomi-auth'"
            @click="connectXiaomi"
          >
            {{ deviceBusy === 'xiaomi-auth' ? '正在跳转' : '登录小米账号并授权' }}
          </button>
        </div>
      </div>

      <!-- 华为：Health Kit 授权，只读步数 -->
      <div v-else-if="provider === 'huawei'" class="mt-3">
        <p v-if="!huawei" class="text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
          读取华为绑定状态失败，可刷新页面重试。
        </p>
        <template v-else>
          <p class="text-[12px] leading-relaxed" :style="{ color: 'var(--color-text-secondary)' }">
            通过华为 Health Kit 读取你授权的基础步数。心率、睡眠属于高阶数据，需要企业资质，当前不读取也不展示。
          </p>
          <p v-if="!huawei.configured" class="mt-2 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
            华为接入还在开通中，暂时不能绑定。开通后这里会出现「绑定华为手表」按钮，
            点一下跳到华为账号授权页，扫码或登录同意授权，回到这页就能同步步数。
          </p>
          <p v-else-if="huawei.bound" class="mt-2 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
            最近同步 {{ deviceTime(huawei.last_sync_at) }} · 授权到期 {{ deviceTime(huawei.access_expires_at) }}
          </p>
          <p v-else class="mt-2 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
            尚未绑定。点绑定后跳到华为账号授权页，授权完成回到这里同步步数。
          </p>
          <p v-if="huawei.last_error" class="mt-2 text-[11px]" :style="{ color: 'var(--color-danger)' }">
            {{ huawei.last_error }}
          </p>
          <div class="mt-3 flex flex-wrap gap-2">
            <button
              v-if="huawei.configured && !huawei.bound"
              class="btn btn-primary"
              type="button"
              :disabled="deviceBusy === 'huawei-auth'"
              @click="connectHuawei"
            >
              {{ deviceBusy === 'huawei-auth' ? '正在跳转' : '绑定华为手表' }}
            </button>
            <button
              v-if="huawei.configured && huawei.bound"
              class="btn btn-primary"
              type="button"
              :disabled="deviceBusy === 'huawei-sync'"
              @click="syncHuawei"
            >
              {{ deviceBusy === 'huawei-sync' ? '同步中' : '同步步数' }}
            </button>
            <button
              v-if="huawei.bound"
              class="btn btn-ghost"
              type="button"
              :disabled="deviceBusy === 'huawei-unbind'"
              @click="unbindHuawei"
            >
              {{ deviceBusy === 'huawei-unbind' ? '解绑中' : '解除绑定' }}
            </button>
          </div>
        </template>
      </div>

      <!-- 蓝牙：浏览器直连，读数回传后一律 pending -->
      <div v-else-if="provider === 'bluetooth'" class="mt-3">
        <p class="text-[12px] leading-relaxed" :style="{ color: 'var(--color-text-secondary)' }">
          用浏览器的 Web Bluetooth 直连设备，不需要手机厂商的数据授权。当前接的是标准心率服务，读到一次读数就回传一次。
        </p>
        <p class="mt-2 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
          要求 Chrome 或 Edge，页面是 https 或 localhost。配对不在后端完成，后端只做去重落库。
        </p>
        <p v-if="bluetoothState" class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">{{ bluetoothState }}</p>
        <div class="mt-3">
          <button class="btn btn-primary" type="button" :disabled="deviceBusy === 'bluetooth'" @click="pairBluetooth">
            {{ deviceBusy === 'bluetooth' ? '正在读取' : '配对并读一次' }}
          </button>
        </div>
      </div>

      <!-- 文件导入：不在这里重做上传，指回个人中心 -->
      <div v-else class="mt-3">
        <p class="text-[12px] leading-relaxed" :style="{ color: 'var(--color-text-secondary)' }">
          体检报告与化验单在个人中心上传，解析后逐项确认写入。这里显示的是已经落成设备台账的文件来源。
        </p>
      </div>

      <!-- 设备清单：四类来源共用一张表 -->
      <div v-if="providerDevices.length" class="mt-4">
        <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          {{ providerLabel[provider] || provider }}下的设备
        </p>
        <ul class="mt-2 flex flex-col gap-2">
          <li v-for="item in providerDevices" :key="item.id" class="tile flex flex-wrap items-center justify-between gap-2">
            <div class="min-w-0">
              <p class="text-[13px] font-medium">
                {{ item.device_name }}
                <span class="chip chip-muted ml-1">{{ deviceStatusLabels[item.status] || item.status }}</span>
              </p>
              <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ item.capibility?.length ? `可读 ${item.capibility.join('、')}` : '未声明能力' }} ·
                最近同步 {{ deviceTime(item.last_sync_at) }}
              </p>
              <p v-if="item.last_error" class="mt-1 text-[11px]" :style="{ color: 'var(--color-danger)' }">{{ item.last_error }}</p>
            </div>
            <button
              class="btn btn-ghost !px-3 !py-1 text-[11px]"
              type="button"
              :disabled="deviceBusy === item.id"
              @click="removeDevice(item)"
            >
              {{ deviceBusy === item.id ? '移除中' : '移除设备' }}
            </button>
          </li>
        </ul>
      </div>

      <!-- 待确认读数：逐日确认，不提供批量默认确认 -->
      <div v-if="pendingReadings.length" class="mt-4">
        <div class="flex items-center justify-between">
          <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            待确认的设备读数（近 {{ days }} 天，{{ pendingReadings.length }} 条）
          </p>
        </div>
        <ul class="mt-2 flex flex-col gap-2">
          <li v-for="item in pendingReadings" :key="item.id" class="tile flex flex-wrap items-center justify-between gap-2">
            <div class="min-w-0">
              <p class="text-[13px] font-medium">
                {{ item.label }} {{ item.value }} <span class="text-[11px] font-normal">{{ item.unit }}</span>
              </p>
              <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ new Date(item.measured_at).toLocaleString('zh-CN') }}
                <template v-if="item.provider"> · 来源 {{ providerLabel[item.provider] || item.provider }}</template>
              </p>
            </div>
            <button
              class="btn btn-primary !px-3 !py-1 text-[11px]"
              type="button"
              :disabled="deviceBusy === item.id"
              @click="confirmReading(item)"
            >
              {{ deviceBusy === item.id ? '确认中' : '确认这条' }}
            </button>
          </li>
        </ul>
        <p class="mt-2 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
          确认是逐条操作的，没有一键全部确认。设备读错一次就会错进评估，所以不提供批量放行。
        </p>
      </div>
      <p v-else-if="provider === 'huawei' && huawei?.bound" class="mt-3 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        没有待确认的读数。同步后新写入的步数会出现在这里。
      </p>
    </section>

    <section class="glass card-pad">
      <div class="flex items-center justify-between">
        <h2 class="card-title">近 {{ days }} 天的身体感受</h2>
        <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ feedbacks.length }} 条</span>
      </div>
      <EmptyState
        v-if="!feedbacks.length"
        title="还没有记录"
        description="在上面的表单里写下主观感受，之后可以在这里回看"
      />
      <ul v-else class="mt-3 flex flex-col gap-2">
        <li
          v-for="item in feedbacks"
          :key="item.id"
          class="tile"
        >
          <p class="text-[12px]">{{ feedbackSummary(item) }}</p>
          <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            {{ new Date(item.recorded_at).toLocaleString('zh-CN') }}
          </p>
        </li>
      </ul>
      <p class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        感受只作描述，不换算成指标，也不参与风险分级
      </p>
    </section>

    <section class="glass card-pad">
      <div class="card-head">
        <h2 class="card-title">测量明细</h2>
        <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">共 {{ metricTotal }} 条</span>
      </div>
      <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        这里能看到每条原始记录与来源。录错的值可以删掉，删除只影响之后的评估取值，已生成的报告与评估快照不改写。
      </p>
      <div v-if="metricLoading" class="mt-3 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</div>
      <EmptyState
        v-else-if="!metricRows.length"
        title="这段时间没有测量记录"
        description="用上面的表单录入一次，或上传体检资料后确认写入"
      />
      <ul v-else class="mt-3 flex flex-col gap-2">
        <li v-for="row in metricRows" :key="row.id" class="tile flex flex-wrap items-center justify-between gap-3">
          <div class="min-w-0">
            <p class="text-[13px] font-medium">
              {{ row.label }} {{ row.value }} <span class="text-[11px] font-normal">{{ row.unit }}</span>
            </p>
            <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ new Date(row.measured_at).toLocaleString('zh-CN') }} · {{ sourceLabels[row.source_type] || row.source_type }}
            </p>
          </div>
          <button
            class="btn btn-ghost !px-3 !py-1 text-[11px]"
            :disabled="metricBusy === row.id"
            @click="removeMetric(row)"
          >
            {{ metricBusy === row.id ? '删除中' : '删除' }}
          </button>
        </li>
      </ul>
      <div v-if="metricTotal > metricPageSize" class="mt-3 flex items-center justify-between gap-2">
        <button class="btn btn-ghost !px-3 !py-1 text-[11px]" :disabled="metricPage <= 1 || metricLoading" @click="loadMetrics(metricPage - 1)">
          上一页
        </button>
        <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          第 {{ metricPage }} / {{ Math.ceil(metricTotal / metricPageSize) }} 页
        </span>
        <button
          class="btn btn-ghost !px-3 !py-1 text-[11px]"
          :disabled="metricPage >= Math.ceil(metricTotal / metricPageSize) || metricLoading"
          @click="loadMetrics(metricPage + 1)"
        >
          下一页
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.device-select-trigger {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  min-width: 240px;
  padding: 8px 12px;
  border-radius: 14px;
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
  transition: border-color 140ms ease, background-color 140ms ease;
}

.device-select-trigger:hover {
  border-color: color-mix(in srgb, var(--color-primary) 35%, var(--color-border));
}

.device-select-menu {
  position: absolute;
  left: 0;
  top: calc(100% + 6px);
  z-index: 40;
  width: 280px;
  max-width: calc(100vw - 3rem);
  padding: 6px;
  border-radius: 14px;
  border: 1px solid var(--color-border);
  box-shadow: 0 12px 28px var(--color-shadow);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.device-select-option {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  border-radius: 10px;
  transition: background-color 120ms ease;
}

.device-select-option:hover {
  background: var(--color-bg-secondary);
}

.device-select-option.is-active {
  background: color-mix(in srgb, var(--color-primary) 10%, transparent);
  color: var(--color-text-primary);
}

.xiaomi-step {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px;
  border-radius: 12px;
  background: var(--color-card-surface);
  border: 1px solid var(--color-border);
}

.xiaomi-step-no {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  flex-shrink: 0;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: color-mix(in srgb, var(--color-primary) 12%, transparent);
  color: var(--color-primary);
}
</style>
