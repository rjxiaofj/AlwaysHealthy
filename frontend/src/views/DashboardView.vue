<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { assessmentApi, planApi, trackingApi } from '@/api'
import type { Assessment, Plan, Task, Trend } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import RadarChart from '@/components/RadarChart.vue'
import RiskBadge from '@/components/RiskBadge.vue'
// 手写 SVG 之后这个组件只有几 kB，跟路由一起打进首屏比多一次请求划算，
// 不再需要 defineAsyncComponent 与占位高度
import TrendChart from '@/components/TrendChart.vue'
import { useReminderStore } from '@/stores/reminders'
import { useToastStore } from '@/stores/toast'
import { useToday } from '@/utils/today'

const toast = useToastStore()
const reminderStore = useReminderStore()
const loading = ref(true)
const checking = ref('')
const assessment = ref<Assessment | null>(null)
const plan = ref<Plan | null>(null)
const trends = ref<Trend[]>([])
const activeMetric = ref('')

const dimensionNames: Record<string, string> = {
  cardiovascular: '心血管',
  metabolic: '代谢',
  sleep: '睡眠与疲劳',
  mental: '心理',
  lifestyle: '生活方式',
}

const emptyDimensions = computed(() => !assessment.value || assessment.value.dimensions.length === 0)
// 雷达图数据：维度中文名 + 等级 + 首条风险因素/解释，作为悬浮提示
const radarDimensions = computed(() =>
  (assessment.value?.dimensions ?? []).map((item) => ({
    key: item.dimension,
    label: dimensionNames[item.dimension] || item.dimension,
    level: item.level,
    detail: item.risk_factors[0]?.message || item.explanation || '',
  })),
)
const selectedTrend = computed(() => trends.value.find((item) => item.metric_code === activeMetric.value) || trends.value[0])
const unreadThree = computed(() => reminderStore.items.filter((item) => !item.read_at).slice(0, 3))
const today = useToday()
const todayTasks = computed(() => {
  if (!plan.value) return []
  return plan.value.tasks.filter((task) => task.scheduled_date === today.value)
})

async function load() {
  loading.value = true
  try {
    const [latest, plans, trendList] = await Promise.all([
      assessmentApi.latest(),
      planApi.list(),
      trackingApi.trends(['systolic_bp', 'weight_kg', 'sleep_hours'], 30).catch(() => []),
      reminderStore.load().catch(() => undefined),
    ])
    assessment.value = latest
    trends.value = trendList
    activeMetric.value = trendList.length ? trendList[0].metric_code : ''
    const active = plans.find((item) => item.status === 'active') || plans[0]
    plan.value = active ? await planApi.detail(active.id) : null
  } catch (error) {
    // 首屏几路请求里只要有没兜住的，整个 load 就会挂在这里。
    // 不提示的话页面只剩几个空状态，看着像「我什么都没有」，其实是没读出来
    toast.error(error instanceof Error ? error.message : '读取首页数据失败')
  } finally {
    loading.value = false
  }
}

async function markRead(id: string) {
  try {
    await reminderStore.read(id)
  } catch {
    /* 标记失败不挡住页面，下次进入还会重新拉取 */
  }
}

async function checkin(task: Task) {
  checking.value = task.id
  try {
    await planApi.checkin(task.id, 'completed')
    toast.success('已记一次完成')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '打卡失败')
  } finally {
    checking.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-4">
    <div class="grid gap-4 xl:grid-cols-[1.35fr_0.65fr]">
      <section class="glass card-pad">
        <div class="card-head">
          <h2 class="card-title">五维风险提示</h2>
          <RouterLink to="/assessment" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">查看依据</RouterLink>
        </div>
        <EmptyState v-if="emptyDimensions" title="还没有评估结果" description="通过智能助手描述基本情况后生成五维评估" action="去评估" @action="$router.push('/chat')" />
        <div v-else class="flex flex-col gap-4">
          <!-- 中等屏两栏：左图右图例，避免图被拉满一整张卡却在下方空一大块 -->
          <div class="grid items-center gap-5 md:grid-cols-[1.15fr_0.85fr]">
            <RadarChart :dimensions="radarDimensions" />
            <!-- 图例：按维度逐行，右对齐等级，兼顾键盘/读屏用户，不依赖悬停也能看到等级 -->
            <ul class="flex flex-col">
              <li
                v-for="(item, index) in assessment?.dimensions"
                :key="item.dimension"
                class="flex items-center justify-between gap-3 py-2.5"
                :style="index ? { borderTop: '1px solid var(--color-border)' } : undefined"
              >
                <span class="min-w-0 truncate text-[13px]">{{ dimensionNames[item.dimension] || item.dimension }}</span>
                <RiskBadge :level="item.level" />
              </li>
            </ul>
          </div>
        </div>
      </section>

      <div class="flex flex-col gap-4">
        <section class="glass card-pad">
          <div class="card-head">
            <h2 class="card-title">今日任务</h2>
            <RouterLink to="/plans" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">计划</RouterLink>
          </div>
          <EmptyState v-if="!todayTasks.length" title="今天没有待办任务" description="计划生效后每日任务会出现在这里" />
          <ul v-else class="flex flex-col gap-2">
            <li
              v-for="task in todayTasks"
              :key="task.id"
              class="tile flex items-start justify-between gap-3"
            >
              <div class="min-w-0">
                <p class="truncate text-[12px] font-medium">{{ task.title }}</p>
                <p class="truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ task.completion_criteria }}</p>
              </div>
              <div class="flex shrink-0 items-center gap-2">
                <span class="chip" :class="task.checkin_status === 'completed' ? 'chip-active' : 'chip-muted'">
                  {{ task.checkin_status === 'completed' ? '已完成' : '待完成' }}
                </span>
                <button
                  v-if="plan?.status === 'active' && task.checkin_status !== 'completed'"
                  class="btn btn-primary !px-3 !py-1 text-[11px]"
                  :disabled="checking === task.id"
                  @click="checkin(task)"
                >
                  完成
                </button>
              </div>
            </li>
          </ul>
        </section>

        <section class="glass card-pad flex flex-1 flex-col">
          <div class="card-head">
            <h2 class="card-title">未读提醒</h2>
            <div class="flex items-center gap-2">
              <span v-if="unreadThree.length" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ reminderStore.unread }} 条
              </span>
              <RouterLink to="/reminders" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">全部</RouterLink>
            </div>
          </div>
          <EmptyState v-if="!unreadThree.length" title="没有未读提醒" class="flex-1" />
          <ul v-else class="flex flex-col gap-2">
            <li v-for="item in unreadThree" :key="item.id" class="flex items-start justify-between gap-2">
              <div class="min-w-0 text-[12px]">
                <p class="font-medium">{{ item.title }}</p>
                <p :style="{ color: 'var(--color-text-secondary)' }">{{ item.content }}</p>
              </div>
              <button class="btn btn-ghost shrink-0 !px-2 !py-1 text-[11px]" @click="markRead(item.id)">已读</button>
            </li>
          </ul>
        </section>
      </div>
    </div>

    <section class="glass card-pad">
      <div class="card-head">
        <h2 class="card-title">指标趋势</h2>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="item in trends"
            :key="item.metric_code"
            class="chip chip-btn"
            :class="{ 'is-selected': selectedTrend?.metric_code === item.metric_code }"
            :aria-pressed="selectedTrend?.metric_code === item.metric_code"
            @click="activeMetric = item.metric_code"
          >
            {{ item.label }}
          </button>
        </div>
      </div>
      <!-- 组件自带 260px 高度，这里只负责「有数据才渲染」 -->
      <div v-if="selectedTrend && selectedTrend.points.length">
        <TrendChart
          :points="selectedTrend.points"
          :label="selectedTrend.label"
          :unit="selectedTrend.unit"
        />
      </div>
      <EmptyState v-else title="还没有指标记录" description="在指标趋势页录入血压、体重或睡眠时长后生成曲线" action="录入指标" @action="$router.push('/trends')" />
    </section>
  </div>
</template>
