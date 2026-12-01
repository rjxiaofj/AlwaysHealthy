<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { trackingApi } from '@/api'
import type { FeedbackRecord, MetricRow, Trend } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import MultiTrendChart from '@/components/MultiTrendChart.vue'
import TrendChart from '@/components/TrendChart.vue'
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
const active = ref('systolic_bp')
const days = ref(30)
const busy = ref(false)
const compareMode = ref(false)
const compared = ref<string[]>([])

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

const selected = computed(() => trends.value.find((item) => item.metric_code === active.value) || trends.value[0])
const currentUnit = computed(() => metrics.find((item) => item.code === form.value.metric_code)?.unit || '')
const comparedSeries = computed(() =>
  compared.value
    .map((code) => trends.value.find((item) => item.metric_code === code))
    .filter((item): item is Trend => Boolean(item)),
)

function toggleCompare(code: string) {
  const index = compared.value.indexOf(code)
  if (index >= 0) compared.value.splice(index, 1)
  else compared.value.push(code)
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
  const payload: Record<string, unknown> = {}
  if (feedback.value.mood_status) payload.mood_status = feedback.value.mood_status
  if (feedback.value.fatigue_level) payload.fatigue_level = feedback.value.fatigue_level
  if (feedback.value.physical_feeling.trim()) payload.physical_feeling = feedback.value.physical_feeling.trim()
  if (feedback.value.execution_difficulty.trim()) {
    payload.execution_difficulty = feedback.value.execution_difficulty.trim()
  }
  if (!Object.keys(payload).length) {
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
    toast.error(error instanceof Error ? error.message : '记录失败')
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
  if (!trends.value.find((item) => item.metric_code === active.value) && trends.value.length) {
    active.value = trends.value[0].metric_code
  }
}

async function reloadAll() {
  await load()
  await loadMetrics(1)
}

async function submit() {
  const value = Number(form.value.value)
  if (!value || Number.isNaN(value)) {
    toast.error('填写有效数值')
    return
  }
  // 时间框被清空时 new Date('') 是 Invalid Date，直接 toISOString 会抛 RangeError，
  // 用户会在提示里看到「Invalid time value」这种英文
  const measuredAt = new Date(form.value.measured_at)
  if (!form.value.measured_at || Number.isNaN(measuredAt.getTime())) {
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
    toast.error(error instanceof Error ? error.message : '记录失败')
  } finally {
    busy.value = false
  }
}

onMounted(reloadAll)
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
            </select>
          </div>
        </div>
      </div>
    </section>

    <!-- 录入是主操作，放在图表上方；桌面端双卡片，移动端自然堆叠 -->
    <div class="flex flex-col gap-4">
      <section class="glass card-pad order-2">
        <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap gap-2">
            <button
              v-for="item in trends"
              :key="item.metric_code"
              class="chip chip-btn"
              :class="{
                'is-selected': compareMode ? compared.includes(item.metric_code) : selected?.metric_code === item.metric_code,
              }"
              :aria-pressed="compareMode ? compared.includes(item.metric_code) : selected?.metric_code === item.metric_code"
              @click="compareMode ? toggleCompare(item.metric_code) : (active = item.metric_code)"
            >
              {{ item.label }}
            </button>
          </div>
          <button class="chip chip-btn" :class="{ 'is-selected': compareMode }" :aria-pressed="compareMode" @click="compareMode = !compareMode">
            {{ compareMode ? '对比中' : '对比' }}
          </button>
        </div>

        <div v-if="compareMode">
          <MultiTrendChart
            v-if="comparedSeries.length > 1"
            :series="comparedSeries.map((item) => ({ key: item.metric_code, label: item.label, unit: item.unit, points: item.points }))"
          />
          <EmptyState
            v-else
            title="选择至少两个指标"
            description="点上面的指标标签勾选两个以上，就能在同一张图上对比它们的趋势"
          />
          <p v-if="comparedSeries.length > 1" class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            横轴按测量日期对齐，同一天的测量落在同一条竖线上；没测的日期不补点。纵轴按所有选中指标的全局范围统一缩放，量纲不同的指标对比高低只作参考。
          </p>
        </div>
        <template v-else>
          <div v-if="selected && selected.points.length">
            <TrendChart :points="selected.points" :label="selected.label" :unit="selected.unit" />
          </div>
          <EmptyState v-else title="没有该指标的记录" description="在上方录入一次测量后会生成曲线" />
        </template>

        <div v-if="selected" class="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div>
            <p class="metric-label">最新</p>
            <p class="metric-value">{{ selected.latest ?? '-' }} <span class="text-[11px] font-normal">{{ selected.unit }}</span></p>
          </div>
          <div>
            <p class="metric-label">平均</p>
            <p class="metric-value">{{ selected.average ?? '-' }}</p>
          </div>
          <div>
            <p class="metric-label">范围</p>
            <p class="text-[14px]">{{ selected.minimum ?? '-' }} 至 {{ selected.maximum ?? '-' }}</p>
          </div>
          <div>
            <p class="metric-label">首末变化</p>
            <p class="text-[14px]" :style="{ color: selected.change && selected.change > 0 ? 'var(--color-danger)' : 'var(--color-success)' }">
              {{ selected.change === null ? '样本不足' : `${selected.change > 0 ? '+' : ''}${selected.change}` }}
            </p>
          </div>
        </div>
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
            <button class="btn btn-ghost" :disabled="feedbackBusy" @click="submitFeedback">
              {{ feedbackBusy ? '保存中' : '记录感受' }}
            </button>
          </div>
        </section>
      </div>
    </div>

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
