<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'

/**
 * 修改记录卡：对话里每一次计划改动 / 档案更正都留一张，事后能回看改了什么。
 *
 * 数据来自 message.meta，不额外请求接口。后端在写入那一刻就算好了 diff，
 * 前端只负责画——旧草稿会被作废、任务会被删，事后重算永远算不回当时的样子。
 */
export interface ChangeCardMeta {
  kind: 'plan_change' | 'answer_revision'
  action?: 'created' | 'revised'
  plan_id?: string
  plan_title?: string
  from_version?: number | null
  to_version?: number | null
  reason?: string
  duration_days?: number
  task_count?: number
  counts?: { changed: number; added: number; removed: number }
  total?: number
  /** 结构调整的条数（不含三餐） */
  structural?: number
  /** 非三餐明细的条数，用来算「还有几处没展示」。不含三餐 */
  detail_total?: number
  items?: Array<Record<string, unknown>>
  /** 三餐换菜的数量。逐条列会把真正的结构调整淹掉，只汇总一行 */
  meal_summary?: { changed: number; added: number; removed: number }
  status?: 'pending' | 'approved' | 'rejected' | 'superseded' | 'done'
}

const props = defineProps<{
  meta: ChangeCardMeta
  /** 气泡里的时间，拿消息的 created_at 传进来 */
  time?: string
}>()

const router = useRouter()

const isPlan = computed(() => props.meta.kind === 'plan_change')
const counts = computed(() => props.meta.counts || { changed: 0, added: 0, removed: 0 })
const total = computed(() => props.meta.total ?? 0)
// 结构调整的条数（不含三餐）。统计块只报这个，三餐单独一句话
const structural = computed(() => props.meta.structural ?? total.value)
const items = computed(() => props.meta.items || [])
// 只算非三餐明细的隐藏条数。三餐已单独汇总一行，用 total 减会把同一批
// 换菜重复报一遍：「还有 19 处」+「三餐 19 餐换了菜」说的是同一件事
const hiddenCount = computed(() => {
  const detail = props.meta.detail_total ?? props.meta.items?.length ?? 0
  return Math.max(0, detail - (props.meta.items?.length ?? 0))
})
// 首次生成时全部任务都是「新增」，逐条列出来没有信息量，只报构成
const isCreated = computed(() => isPlan.value && props.meta.action === 'created')

// 三餐换菜汇总成一句：每次重排都会重新生成菜名，逐条列出来会把真正的结构调整淹掉
const mealSummaryText = computed(() => {
  const summary = props.meta.meal_summary
  if (!summary) return ''
  const parts: string[] = []
  if (summary.changed) parts.push(`${summary.changed} 餐换了菜`)
  if (summary.added) parts.push(`新增 ${summary.added} 餐`)
  if (summary.removed) parts.push(`删除 ${summary.removed} 餐`)
  return parts.length ? `三餐：${parts.join('、')}` : ''
})

// 首次生成只说计划由什么构成：多少项监测、多少项三餐。不搬任务清单
const createdSummary = computed(() => {
  const summary = props.meta.meal_summary
  const taskCount = props.meta.task_count || total.value
  const meals = summary ? summary.added + summary.changed + summary.removed : 0
  const other = Math.max(0, taskCount - meals)
  const parts: string[] = []
  if (other) parts.push(`${other} 项监测与习惯任务`)
  if (meals) parts.push(`${meals} 项三餐`)
  return parts.length ? `包含 ${parts.join('、')}` : ''
})

// 统计块只摆非零项。三个格子两个写 0 只是噪音，用户要看的是「删了几条」
const statItems = computed(() => {
  const source = [
    { label: '改动', value: counts.value.changed },
    { label: '新增', value: counts.value.added },
    { label: '删除', value: counts.value.removed },
  ]
  return source.filter((item) => item.value > 0)
})

// 状态决定标签文字与颜色：等待确认是中性信息色，已生效是成功色，已放弃是中性
const statusText = computed(() => {
  if (!isPlan.value) return '已记录'
  const status = props.meta.status
  if (status === 'approved') return '已生效'
  if (status === 'rejected') return '已放弃'
  if (status === 'superseded') return '已替换'
  return '待确认'
})

const statusClass = computed(() => {
  if (!isPlan.value) return 'is-done'
  if (props.meta.status === 'approved') return 'is-approved'
  if (props.meta.status === 'rejected' || props.meta.status === 'superseded') return 'is-rejected'
  return 'is-pending'
})

const titleText = computed(() => {
  if (!isPlan.value) return '档案已更正'
  if (props.meta.action === 'created') return '计划已生成'
  if (structural.value > 0) return '计划已修改'
  if (total.value > 0) return '三餐已调整'
  return '计划已更新'
})

const subtitle = computed(() => {
  if (!isPlan.value) return `共 ${total.value} 项`
  const from = props.meta.from_version
  const to = props.meta.to_version
  const version = from && to ? `v${from} → v${to}` : to ? `v${to}` : ''
  const days = props.meta.duration_days ? `${props.meta.duration_days} 天` : ''
  const tasks = props.meta.task_count ? `${props.meta.task_count} 项任务` : ''
  return [version, days, tasks].filter(Boolean).join(' · ')
})

function itemDate(item: Record<string, unknown>): string {
  const raw = String(item.date || '')
  if (!raw) return ''
  // 卡片里日期只留月-日，年份在周期内没有信息量，写全反而挤
  return raw.length === 10 ? raw.slice(5).replace('-', '/') : raw
}

function valueLabel(value: unknown, unit: unknown): string {
  if (value === null || value === undefined || value === '') return '未记录'
  const text = String(value)
  const suffix = String(unit || '')
  return suffix ? `${text} ${suffix}` : text
}

function goPlan() {
  if (props.meta.plan_id) router.push({ path: '/plans', query: { plan: props.meta.plan_id } })
}
</script>

<template>
  <div class="change-card" :class="statusClass">
    <div class="change-card-head">
      <span class="change-card-icon" aria-hidden="true">
        <AppIcon :name="isPlan ? 'calendar' : 'edit'" :size="14" />
      </span>
      <div class="change-card-title">
        <p class="change-card-name">{{ titleText }}</p>
        <p v-if="subtitle" class="change-card-sub">{{ subtitle }}</p>
      </div>
      <span class="change-card-status">{{ statusText }}</span>
    </div>

    <p v-if="meta.reason" class="change-card-reason">{{ meta.reason }}</p>

    <template v-if="isPlan">
      <div v-if="!isCreated && structural > 0" class="change-card-stats">
        <div v-for="stat in statItems" :key="stat.label" class="change-card-stat">
          <span class="change-card-stat-label">{{ stat.label }}</span>
          <span class="change-card-stat-value">{{ stat.value }}</span>
        </div>
      </div>

      <!-- 首次生成不列任务明细：全是新增，列出来只是把任务清单抄一遍 -->
      <ul v-if="!isCreated && items.length" class="change-card-items">
        <li v-for="(item, index) in items" :key="index" class="change-card-item">
          <span class="change-card-item-meta">
            <span v-if="item.date" class="change-card-item-date">
              {{ itemDate(item) }}<template v-if="Number(item.day_count) > 1"> 等 {{ item.day_count }} 天</template>
            </span>
            <span v-if="item.slot" class="change-card-item-slot">{{ item.slot }}</span>
          </span>
          <span class="change-card-item-body">
            <template v-if="item.before && item.after">
              <span class="change-card-before">{{ item.before }}</span>
              <span class="change-card-arrow" aria-hidden="true">→</span>
              <span class="change-card-after">{{ item.after }}</span>
            </template>
            <template v-else-if="item.after">
              <span class="change-card-new">新增</span>
              <span class="change-card-after">{{ item.after }}</span>
            </template>
            <template v-else>
              <span class="change-card-removed">移除</span>
              <span class="change-card-before">{{ item.before }}</span>
            </template>
          </span>
        </li>
      </ul>
      <p v-if="!isCreated && hiddenCount" class="change-card-more">还有 {{ hiddenCount }} 处改动，去计划页看完整版本</p>
      <p v-if="!isCreated && mealSummaryText" class="change-card-more">{{ mealSummaryText }}</p>
      <p v-if="isCreated" class="change-card-more">{{ createdSummary }}</p>

      <div class="change-card-foot">
        <button v-if="meta.plan_id" class="change-card-link" type="button" @click="goPlan">
          查看这一版计划
          <AppIcon name="arrow-right" :size="12" />
        </button>
        <span v-if="time" class="change-card-time">{{ time }}</span>
      </div>
    </template>

    <template v-else>
      <ul class="change-card-items">
        <li v-for="(item, index) in items" :key="index" class="change-card-item is-field">
          <span class="change-card-item-slot">{{ item.label }}</span>
          <span class="change-card-item-body">
            <span class="change-card-before">{{ valueLabel(item.before, item.unit) }}</span>
            <span class="change-card-arrow" aria-hidden="true">→</span>
            <span class="change-card-after">{{ valueLabel(item.after, item.unit) }}</span>
          </span>
        </li>
      </ul>
      <div class="change-card-foot">
        <span class="change-card-note">已同步到健康档案，后续评估按新值计算</span>
        <span v-if="time" class="change-card-time">{{ time }}</span>
      </div>
    </template>
  </div>
</template>

<style scoped>
/* 白卡 + 12% 描边，跟页面里的 .glass 同一套层级。
   左侧竖条只承担状态区分，不铺整块底色，卡片在对话流里不抢气泡的位置 */
.change-card {
  position: relative;
  border: 1px solid var(--color-card-border);
  border-radius: var(--radius-sub);
  background: var(--color-card-surface);
  padding: 12px 14px 10px;
  box-shadow: 0 1px 2px var(--color-shadow);
  max-width: 100%;
  overflow: hidden;
}

.change-card::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: var(--color-info);
}

.change-card.is-approved::before {
  background: var(--color-success);
}

.change-card.is-rejected::before {
  background: var(--color-neutral);
}

.change-card.is-done::before {
  background: var(--color-info);
}

.change-card-head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.change-card-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 8px;
  flex-shrink: 0;
  background: color-mix(in srgb, var(--color-info) 12%, transparent);
  color: var(--color-info);
}

.change-card.is-approved .change-card-icon {
  background: color-mix(in srgb, var(--color-success) 12%, transparent);
  color: var(--color-success);
}

.change-card.is-rejected .change-card-icon {
  background: color-mix(in srgb, var(--color-neutral) 14%, transparent);
  color: var(--color-neutral);
}

.change-card-title {
  min-width: 0;
  flex: 1;
}

.change-card-name {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--color-text-primary);
}

.change-card-sub {
  margin: 1px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--color-text-tertiary);
}

.change-card-status {
  flex-shrink: 0;
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--color-info) 12%, transparent);
  color: var(--color-info);
}

.change-card.is-approved .change-card-status {
  background: color-mix(in srgb, var(--color-success) 12%, transparent);
  color: var(--color-success);
}

.change-card.is-rejected .change-card-status {
  background: color-mix(in srgb, var(--color-neutral) 14%, transparent);
  color: var(--color-neutral);
}

.change-card.is-done .change-card-status {
  background: color-mix(in srgb, var(--color-info) 12%, transparent);
  color: var(--color-info);
}

.change-card-reason {
  margin: 8px 0 0;
  padding: 6px 8px;
  border-radius: 8px;
  font-size: 11px;
  line-height: 1.6;
  color: var(--color-text-secondary);
  background: var(--color-bg-secondary);
}

.change-card-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

/* 按内容宽度排，不拉满整行。只剩一项时铺满一整条会显得像空表格 */
.change-card-stat {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 72px;
  padding: 6px 10px;
  border-radius: 8px;
  background: var(--color-bg-secondary);
}

.change-card-stat-label {
  font-size: 10px;
  color: var(--color-text-tertiary);
}

.change-card-stat-value {
  font-size: 14px;
  font-weight: 500;
  line-height: 1.3;
  font-variant-numeric: tabular-nums;
  color: var(--color-text-primary);
}

.change-card-items {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
}

.change-card-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 0;
  border-top: 1px solid var(--color-border);
}

.change-card-item:first-child {
  border-top: 0;
}

.change-card-item-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 10px;
  color: var(--color-text-tertiary);
}

.change-card-item-date {
  font-variant-numeric: tabular-nums;
}

.change-card-item-slot {
  font-size: 11px;
  color: var(--color-text-tertiary);
}

.change-card-item.is-field {
  flex-direction: row;
  align-items: baseline;
  gap: 8px;
}

.change-card-item.is-field .change-card-item-slot {
  min-width: 56px;
  flex-shrink: 0;
}

.change-card-item-body {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 12px;
  line-height: 1.6;
}

.change-card-before {
  color: var(--color-text-tertiary);
  text-decoration: line-through;
}

.change-card-arrow {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.change-card-after {
  color: var(--color-text-primary);
}

.change-card-new,
.change-card-removed {
  font-size: 10px;
  padding: 0 5px;
  border-radius: 4px;
}

.change-card-new {
  background: color-mix(in srgb, var(--color-success) 14%, transparent);
  color: var(--color-success);
}

.change-card-removed {
  background: color-mix(in srgb, var(--color-neutral) 14%, transparent);
  color: var(--color-neutral);
}

.change-card-more,
.change-card-note {
  margin: 6px 0 0;
  font-size: 10px;
  line-height: 1.5;
  color: var(--color-text-tertiary);
}

.change-card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--color-border);
}

.change-card-link {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: 11px;
  color: var(--color-text-secondary);
  cursor: pointer;
}

.change-card-link:hover {
  color: var(--color-text-primary);
}

.change-card-time {
  margin-left: auto;
  font-size: 10px;
  color: var(--color-text-tertiary);
  font-variant-numeric: tabular-nums;
}
</style>
