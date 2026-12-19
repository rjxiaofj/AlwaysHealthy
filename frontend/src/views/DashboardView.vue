<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { assessmentApi, planApi } from '@/api'
import type { Assessment, Plan, Task } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import EmptyState from '@/components/EmptyState.vue'
import RiskBadge from '@/components/RiskBadge.vue'
import { useReminderStore } from '@/stores/reminders'
import { useToastStore } from '@/stores/toast'
import { parseChatSegments } from '@/utils/chatFormat'
import { useToday } from '@/utils/today'
import { pickActivePlan } from '@/views/planLogic'

/**
 * 健康首页：只回答三个问题——我现在风险怎么样、今天要做什么、有没有消息。
 * 指标趋势是另一个页面的主业，这里不再重复画一条折线把首屏拉长。
 */
const toast = useToastStore()
const reminderStore = useReminderStore()
const loading = ref(true)
const checking = ref('')
const markingAll = ref(false)
const assessment = ref<Assessment | null>(null)
const plan = ref<Plan | null>(null)

const dimensionNames: Record<string, string> = {
  cardiovascular: '心血管',
  metabolic: '代谢',
  sleep: '睡眠与疲劳',
  mental: '心理',
  lifestyle: '生活方式',
}

const emptyDimensions = computed(() => !assessment.value || assessment.value.dimensions.length === 0)

// 五维环形仪表盘数据：直接映射后端返回的维度等级为视觉环弧度与语义色，不做前端风险计算
const RING_CIRCUMFERENCE = 2 * Math.PI * 34

interface RingVisual {
  color: string
  ratio: number
  dashed: boolean
  shortText: string
}

function ringVisualOf(level: string): RingVisual {
  const normalized = (level || '').trim().toLowerCase()
  if (normalized === 'low' || normalized === '低' || normalized === '低风险') {
    return { color: '#16a34a', ratio: 0.86, dashed: false, shortText: '低风险' }
  }
  if (normalized === 'medium' || normalized === 'moderate' || normalized === '中' || normalized === '中风险') {
    return { color: '#d97706', ratio: 0.58, dashed: false, shortText: '中风险' }
  }
  if (normalized === 'high' || normalized === 'critical' || normalized === '高' || normalized === '高风险' || normalized === '紧急') {
    return { color: '#dc2626', ratio: 0.34, dashed: false, shortText: '高风险' }
  }
  return { color: '#94a3b8', ratio: 1, dashed: true, shortText: '待补充' }
}

const ringDimensions = computed(() =>
  (assessment.value?.dimensions ?? []).map((item) => {
    const visual = ringVisualOf(item.level)
    const detail = item.risk_factors[0]?.message || item.explanation || ''
    return {
      key: item.dimension,
      label: dimensionNames[item.dimension] || item.dimension,
      level: item.level,
      detail,
      // title 提示不需要 markdown 星号
      detailPlain: detail.replace(/\*\*/g, ''),
      ...visual,
      dashOffset: visual.dashed ? 0 : RING_CIRCUMFERENCE * (1 - visual.ratio),
    }
  }),
)

// 高风险维度单独拎出来，用户不用逐个对照颜色判断「哪几项要当心」
const highRiskCount = computed(
  () =>
    (assessment.value?.dimensions ?? []).filter(
      (item) => item.level === 'high' || item.level === 'critical' || item.level === '高' || item.level === '高风险',
    ).length,
)

const assessedDaysAgo = computed(() => {
  const created = assessment.value?.created_at
  if (!created) return null
  const then = new Date(created).getTime()
  if (Number.isNaN(then)) return null
  return Math.max(0, Math.floor((Date.now() - then) / 86400000))
})

const unreadThree = computed(() => reminderStore.items.filter((item) => !item.read_at).slice(0, 3))
const today = useToday()

const todayTasks = computed(() => {
  if (!plan.value) return []
  return plan.value.tasks.filter((task) => task.scheduled_date === today.value)
})

const doneToday = computed(() => todayTasks.value.filter((task) => task.checkin_status === 'completed').length)
const todayPercent = computed(() =>
  todayTasks.value.length ? Math.round((doneToday.value / todayTasks.value.length) * 100) : 0,
)

// 本周期进度：第几天 / 共几天，以及整周期完成率（后端 summary 里有，没有就按任务粗算）
const cycleDay = computed(() => {
  const p = plan.value
  if (!p) return 0
  const start = new Date(`${p.start_date}T00:00:00`).getTime()
  const now = new Date(`${today.value}T00:00:00`).getTime()
  if (Number.isNaN(start) || Number.isNaN(now)) return 0
  const day = Math.floor((now - start) / 86400000) + 1
  return Math.min(Math.max(day, 1), p.duration_days)
})

const cyclePercent = computed(() => {
  const p = plan.value
  if (!p || !p.duration_days) return 0
  return Math.round((cycleDay.value / p.duration_days) * 100)
})

// 整周期逐日打卡格：从计划第一天排到最后一天。
// 原来按「今天往前数 7 天」取，计划开始前的日子也占格显示 0/0，
// 周期末尾反而被裁掉。改成按计划区间铺满，每格带日期与星期
const planDays = computed(() => {
  const p = plan.value
  if (!p) return []
  const start = new Date(`${p.start_date}T00:00:00`)
  const rows: { date: string; weekday: string; dayLabel: string; total: number; done: number; isToday: boolean; future: boolean }[] = []
  for (let index = 0; index < p.duration_days; index += 1) {
    const date = new Date(start)
    date.setDate(start.getDate() + index)
    const iso = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
    const tasks = p.tasks.filter((task) => task.scheduled_date === iso)
    rows.push({
      date: iso,
      weekday: '日一二三四五六'[date.getDay()],
      dayLabel: `${date.getMonth() + 1}/${date.getDate()}`,
      total: tasks.length,
      done: tasks.filter((task) => task.checkin_status === 'completed').length,
      isToday: iso === today.value,
      future: iso > today.value,
    })
  }
  return rows
})

const quickLinks = [
  { to: '/chat', label: '问问助手', desc: '描述症状或提问', icon: 'chat' as const },
  { to: '/trends', label: '记录指标', desc: '血压、体重、睡眠', icon: 'chart' as const },
  { to: '/reports', label: '报告中心', desc: '评估与周期报告', icon: 'book' as const },
  { to: '/plans', label: '健康管理', desc: '调整今日任务', icon: 'calendar' as const },
]

async function load() {
  loading.value = true
  try {
    const [latest, plans] = await Promise.all([
      assessmentApi.latest(),
      planApi.list(),
      reminderStore.load().catch(() => undefined),
    ])
    assessment.value = latest
    // 只认真正生效中的计划，没有就清空，把空状态露出来
    const active = pickActivePlan(plans)
    plan.value = active ? await planApi.detail(active.id) : null
  } catch (error) {
    // 不接住的话首屏只剩几个空状态，看着像「我什么都没有」，其实是没读出来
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

async function markAll() {
  markingAll.value = true
  try {
    const updated = await reminderStore.readAll()
    toast.success(updated ? `已把 ${updated} 条标为已读` : '没有未读提醒')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '标记失败')
  } finally {
    markingAll.value = false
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
    <div class="grid gap-4 xl:grid-cols-[1.4fr_0.6fr]">
      <!-- 五维风险：图 + 逐行等级，顶部一句总评 -->
      <section class="glass card-pad">
        <div class="card-head">
          <h2 class="card-title">五维风险提示</h2>
          <RouterLink to="/assessment" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">查看依据</RouterLink>
        </div>

        <EmptyState
          v-if="emptyDimensions"
          title="还没有评估结果"
          description="通过智能助手描述基本情况后生成五维评估"
          action="去评估"
          @action="$router.push('/chat')"
        />

        <div v-else class="flex flex-col gap-4">
          <div class="flex flex-wrap items-center gap-2">
            <RiskBadge v-if="assessment?.overall_level" :level="assessment.overall_level" />
            <span class="chip chip-muted">{{ assessment?.dimensions.length }} 个维度</span>
            <span v-if="highRiskCount" class="chip audit-fail">{{ highRiskCount }} 个维度需重点关注</span>
            <span v-if="assessedDaysAgo !== null" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ assessedDaysAgo === 0 ? '今天评估' : `${assessedDaysAgo} 天前评估` }}
            </span>
            <RouterLink to="/assessment" class="ml-auto text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              重新评估
            </RouterLink>
          </div>

          <!-- 五维环形仪表盘：上排 3 个 + 下排 2 个等宽对齐，视觉饱满不留大块空白 -->
          <div class="grid grid-cols-2 gap-3.5 sm:grid-cols-6" data-testid="risk-ring-grid">
            <RouterLink
              v-for="(item, index) in ringDimensions"
              :key="item.key"
              to="/assessment"
              class="ring-card"
              :class="index < 3 ? 'sm:col-span-2' : 'sm:col-span-3'"
              :title="item.detailPlain || item.label"
            >
              <div class="ring-wrap">
                <svg class="ring-svg" viewBox="0 0 88 88" role="img" :aria-label="`${item.label}：${item.shortText}`">
                  <circle class="ring-track" cx="44" cy="44" r="34" />
                  <circle
                    class="ring-arc"
                    cx="44"
                    cy="44"
                    r="34"
                    :stroke="item.color"
                    :stroke-dasharray="item.dashed ? '4 5' : RING_CIRCUMFERENCE"
                    :stroke-dashoffset="item.dashOffset"
                  />
                </svg>
                <span class="ring-center" :style="{ color: item.color }">{{ item.shortText }}</span>
              </div>
              <span class="ring-label">{{ item.label }}</span>
              <p v-if="item.detail" class="ring-detail">
                <template v-for="(seg, segIndex) in parseChatSegments(item.detail)" :key="segIndex">
                  <strong v-if="seg.bold" class="font-semibold">{{ seg.text }}</strong>
                  <template v-else>{{ seg.text }}</template>
                </template>
              </p>
            </RouterLink>
          </div>
        </div>
      </section>

      <div class="flex flex-col gap-4 xl:max-h-[calc(100vh-6rem)]">
        <!-- 今日任务：完成进度 + 一行一个圆形完成按钮 -->
        <section class="glass card-pad flex min-h-0 flex-col">
          <div class="card-head">
            <h2 class="card-title">今日任务</h2>
            <RouterLink to="/plans" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">计划</RouterLink>
          </div>
          <EmptyState v-if="!todayTasks.length" title="今天没有待办任务" description="计划生效后每日任务会出现在这里" />
          <template v-else>
            <div class="mb-3 flex items-center gap-3">
              <div class="h-1.5 flex-1 overflow-hidden rounded-full" :style="{ background: 'var(--color-bg-secondary)' }">
                <div
                  class="h-full rounded-full transition-[width] duration-200"
                  :style="{ width: `${todayPercent}%`, background: 'var(--color-primary)' }"
                />
              </div>
              <span class="shrink-0 text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
                {{ doneToday }} / {{ todayTasks.length }}
              </span>
            </div>
            <ul class="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto">
              <li
                v-for="task in todayTasks"
                :key="task.id"
                class="tile flex items-start gap-3 py-2"
              >
                <button
                  v-if="plan?.status === 'active' && task.checkin_status !== 'completed'"
                  class="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border transition-colors"
                  :style="{ borderColor: 'var(--color-border)' }"
                  :disabled="checking === task.id"
                  :aria-label="`完成 ${task.title}`"
                  @click="checkin(task)"
                >
                  <span class="h-2 w-2 rounded-full" :style="{ background: 'var(--color-primary)', opacity: 0.9 }" />
                </button>
                <span
                  v-else
                  class="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full"
                  :style="{ background: 'color-mix(in srgb, var(--color-success) 18%, transparent)', color: 'var(--color-success)' }"
                >
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M5 12l4 4 10-10" />
                  </svg>
                </span>
                <div class="min-w-0 flex-1">
                  <p
                    class="truncate text-[12px] font-medium"
                    :class="task.checkin_status === 'completed' ? 'line-through opacity-60' : ''"
                  >
                    {{ task.title }}
                  </p>
                  <p class="truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ task.completion_criteria }}</p>
                </div>
              </li>
            </ul>
          </template>
        </section>

        <!-- 未读提醒：带全部标为已读。与今日任务同一列，视口矮时各自滚动 -->
        <section class="glass card-pad flex min-h-0 flex-1 flex-col">
          <div class="card-head">
            <h2 class="card-title">未读提醒</h2>
            <div class="flex items-center gap-2">
              <span v-if="reminderStore.unread" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ reminderStore.unread }} 条
              </span>
              <button
                v-if="reminderStore.unread"
                class="text-[12px]"
                type="button"
                :disabled="markingAll"
                :style="{ color: 'var(--color-text-secondary)' }"
                @click="markAll"
              >
                全部标为已读
              </button>
              <RouterLink to="/reminders" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">全部</RouterLink>
            </div>
          </div>
          <EmptyState v-if="!unreadThree.length" title="没有未读提醒" class="flex-1" />
          <ul v-else class="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto">
            <li v-for="item in unreadThree" :key="item.id" class="flex items-start justify-between gap-2 py-1">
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

    <!-- 本周期进度：天数、进度条、近 7 天打卡格 -->
    <section class="glass card-pad">
      <div class="card-head">
        <h2 class="card-title">本周期进度</h2>
        <RouterLink to="/plans" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">管理计划</RouterLink>
      </div>
      <EmptyState
        v-if="!plan"
        title="还没有生效的计划"
        description="完成评估后可以按周、月或年定制一份计划"
        action="去生成"
        @action="$router.push('/plans')"
      />
      <template v-else>
        <div class="flex flex-wrap items-end gap-x-6 gap-y-2">
          <div>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">当前第几天</p>
            <p class="metric-value mt-1">{{ cycleDay }}<span class="ml-1 text-[13px]" :style="{ color: 'var(--color-text-secondary)' }">/ {{ plan.duration_days }} 天</span></p>
          </div>
          <div class="min-w-[180px] flex-1">
            <div class="h-2 w-full overflow-hidden rounded-full" :style="{ background: 'var(--color-bg-secondary)' }">
              <div class="h-full rounded-full" :style="{ width: `${cyclePercent}%`, background: 'var(--color-primary)' }" />
            </div>
            <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ plan.start_date }} 至 {{ plan.end_date }}
            </p>
          </div>
        </div>

        <!-- 整周期逐日打卡：横向铺开，格子等宽，每格上方是「月/日 + 周几」。
             周期超过 14 天时横向滚动，不压缩格子宽度 -->
        <div v-if="planDays.length" class="scroll-thin mt-4 flex gap-2 overflow-x-auto pb-1">
          <div
            v-for="day in planDays"
            :key="day.date"
            class="flex min-w-[46px] flex-1 flex-col items-center gap-1"
          >
            <span class="text-[11px] font-medium tabular-nums" :style="{ color: day.isToday ? 'var(--color-text-primary)' : 'var(--color-text-tertiary)' }">
              {{ day.dayLabel }}
            </span>
            <span
              class="text-[11px]"
              :style="{ color: day.isToday ? 'var(--color-text-secondary)' : 'var(--color-text-tertiary)', fontWeight: day.isToday ? 500 : 400 }"
            >{{ day.weekday }}</span>
            <!-- 今天用实框强调，未来的用虚线浅底：三者一眼分得开，
                 不会因为都是灰底而看不出进度走到哪 -->
            <span
              class="flex h-8 w-full min-w-[38px] items-center justify-center rounded-[8px] text-[11px] tabular-nums"
              :style="{
                background: day.isToday
                  ? 'color-mix(in srgb, var(--color-primary) 88%, transparent)'
                  : day.future
                    ? 'transparent'
                    : day.total
                      ? day.done >= day.total
                        ? 'color-mix(in srgb, var(--color-success) 22%, transparent)'
                        : 'color-mix(in srgb, var(--color-primary) 16%, transparent)'
                      : 'var(--color-bg-secondary)',
                color: day.isToday ? 'var(--color-bg)' : day.total ? 'var(--color-text-primary)' : 'var(--color-text-tertiary)',
                border: day.isToday ? '2px solid' : '1px solid',
                borderStyle: day.future && !day.isToday ? 'dashed' : 'solid',
                borderColor: day.isToday
                  ? 'var(--color-primary)'
                  : day.future
                    ? 'var(--color-border)'
                    : 'transparent',
                boxShadow: day.isToday ? '0 0 0 2px color-mix(in srgb, var(--color-primary) 18%, transparent)' : 'none',
              }"
              :title="`${day.date}：${day.done} / ${day.total}`"
            >
              {{ day.done }}/{{ day.total }}
            </span>
          </div>
        </div>
      </template>
    </section>

    <!-- 快捷入口 -->
    <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <RouterLink
        v-for="item in quickLinks"
        :key="item.to"
        :to="item.to"
        class="quick-link glass card-pad-sm flex items-center gap-3"
      >
        <span
          class="flex h-9 w-9 shrink-0 items-center justify-center rounded-[12px]"
          :style="{
            background: 'var(--color-card-surface)',
            border: '1px solid var(--color-card-border)',
            color: 'var(--color-text-primary)',
          }"
        >
          <AppIcon :name="item.icon" :size="18" />
        </span>
        <span class="min-w-0">
          <span class="block text-[12px] font-medium">{{ item.label }}</span>
          <span class="block truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ item.desc }}</span>
        </span>
      </RouterLink>
    </div>
  </div>
</template>

<style scoped>
.audit-fail {
  background: color-mix(in srgb, var(--color-danger) 16%, transparent);
  color: var(--color-danger);
}

.ring-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 176px;
  padding: 18px 14px 16px;
  border-radius: 14px;
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
  text-decoration: none;
  transition:
    transform 150ms ease,
    border-color 150ms ease,
    box-shadow 150ms ease;
}

.ring-card:hover {
  transform: translateY(-2px);
  border-color: color-mix(in srgb, var(--color-primary) 38%, var(--color-border));
  box-shadow: 0 6px 16px color-mix(in srgb, var(--color-shadow) 70%, transparent);
}

.ring-wrap {
  position: relative;
  width: 88px;
  height: 88px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.ring-svg {
  width: 100%;
  height: 100%;
  transform: rotate(-90deg);
}

.ring-track {
  fill: none;
  stroke: color-mix(in srgb, var(--color-border) 90%, transparent);
  stroke-width: 7;
}

.ring-arc {
  fill: none;
  stroke-width: 7;
  stroke-linecap: round;
  transition: stroke-dashoffset 280ms ease;
}

.ring-center {
  position: absolute;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.01em;
}

.ring-label {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--color-text-primary);
  text-align: center;
}

.ring-detail {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--color-text-secondary);
  text-align: center;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
