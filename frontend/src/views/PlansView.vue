<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { assessmentApi, planApi, reportApi, trackingApi } from '@/api'
import type { Plan, PlanSummary, Task, TrackingSummary } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useReminderStore } from '@/stores/reminders'
import { useToastStore } from '@/stores/toast'
import { useToday } from '@/utils/today'
import { weekdayLabel } from '@/utils/datetime'
import {
  buildPlanOverview,
  buildTaskPatch,
  canCancelPlan,
  canCheckinPlan,
  canReassessPlan,
  canShiftPlan,
  categoryLabel,
  daysUntil,
  isAdjustmentPending,
  isBackfillTask,
  isFutureTask,
  TASTE_VERDICTS,
  tasteClass,
  canTasteFeedback,
} from '@/views/planLogic'

/**
 * 健康管理：以「一个周期」为单位看执行情况。
 * 页面只回答三件事——这个周期走到哪了、哪天做了什么、还剩哪些要补。
 * 生成、调整、改期、取消这些低频操作收进「更多」弹层，不在首屏堆五组表单。
 */
const toast = useToastStore()
const reminders = useReminderStore()
const router = useRouter()
const route = useRoute()
const plans = ref<PlanSummary[]>([])
// 待确认与草稿计划单列展示，聊天里生成的待确认方案在健康管理页也能直接打开、确认或作废
const pendingPlans = ref<PlanSummary[]>([])
// 主列表只装还能执行的计划；已取消与已归档的落到 historyPlans，
// 由「历史计划」折叠区单独展示，不占主列表的位置
const historyPlans = ref<PlanSummary[]>([])
const historyOpen = ref(false)
const renamingId = ref('')
const renameDraft = ref('')
const renameBusy = ref(false)
const selected = ref<Plan | null>(null)
const summary = ref<TrackingSummary | null>(null)
const loading = ref(true)
const busy = ref(false)
const reporting = ref(false)
const reassessing = ref(false)

const moreWrap = ref<HTMLElement | null>(null)
const moreOpen = ref(false)
const pendingOpen = ref(false)
const explainOpen = ref(false)

// 弹层类型：同一时间只开一个，内容按类型切换，避免五套重复的遮罩
type DialogKey = 'create' | 'adjust' | 'shift' | 'reassess' | 'cancel' | 'delete' | ''
const dialog = ref<DialogKey>('')
const dialogTitles: Record<string, string> = {
  create: '新建计划',
  adjust: '生成调整版本',
  shift: '整体改期',
  reassess: '重新评估',
  cancel: '取消计划',
  delete: '删除计划',
}

const duration = ref(14)
const DURATION_PRESETS = [
  { days: 7, label: '7 天' },
  { days: 14, label: '14 天' },
  { days: 21, label: '21 天' },
  { days: 28, label: '28 天' },
  { days: 30, label: '1 个月' },
  { days: 90, label: '3 个月' },
  { days: 180, label: '半年' },
  { days: 365, label: '1 年' },
  { days: 730, label: '2 年' },
]

function isValidDuration(days: number): boolean {
  if (!Number.isInteger(days) || days < 7 || days > 1095) return false
  return days % 7 === 0 || days % 30 === 0 || days % 365 === 0
}
const goal = ref('')
const adjustReason = ref('')
const adjustmentNote = ref('')
const shiftStart = ref('')
const shiftReason = ref('')
const feedbackTask = ref('')
const feedbackText = ref('')
const rescheduleTask = ref('')
const rescheduleDate = ref('')
const editTime = ref('')
const editReminder = ref(true)
const reassessReason = ref('')
// 单日饮食修改：只改选中那一天的三餐，不动其他日期
const mealDate = ref('')
const mealNote = ref('')
const mealBusy = ref(false)

const today = useToday()

const dimensionNames: Record<string, string> = {
  cardiovascular: '心血管',
  metabolic: '代谢',
  sleep: '睡眠与疲劳',
  mental: '心理',
  lifestyle: '生活方式',
}

const planStatusLabels: Record<string, string> = {
  draft: '草稿',
  pending_review: '待确认',
  active: '执行中',
  paused: '已暂停',
  completed: '已完成',
  cancelled: '已取消',
  superseded: '已归档',
}

const adjustmentStatusLabels: Record<string, string> = {
  pending: '待处理',
  approved: '已确认',
  rejected: '已放弃',
}

const checkinLabels: Record<string, string> = {
  completed: '已完成',
  partial: '部分完成',
  skipped: '已跳过',
}

function planStatusText(status: string) {
  return planStatusLabels[status] || status
}

// 执行中用主色，其余状态一律灰，页面里不出现第三种状态色
function planStatusTone(status: string) {
  return status === 'active' ? 'chip-active' : 'chip-muted'
}

function adjustmentStatusText(status: string) {
  return adjustmentStatusLabels[status] || status
}

function checkinLabel(status: string | null) {
  return status ? checkinLabels[status] || status : '待完成'
}

const overview = computed(() => {
  const plan = selected.value
  if (!plan) return null
  const base = buildPlanOverview(plan.tasks)
  return { ...base, dimensions: plan.dimensions || [] }
})

const pendingVersion = computed(() => selected.value?.pending_version || null)
const pendingIsAdjustment = computed(() => isAdjustmentPending(selected.value))
const adjustment = computed(() => selected.value?.adjustment || null)
const canCheckin = computed(() => canCheckinPlan(selected.value))
const canCancel = computed(() => canCancelPlan(selected.value))
const canShift = computed(() => canShiftPlan(selected.value, today.value))
const canApprove = computed(() => !!pendingVersion.value)
const canAdjust = computed(() => ['active', 'pending_review'].includes(selected.value?.status || ''))
const canReassess = computed(() => canReassessPlan(selected.value, daysLeft.value))

const daysLeft = computed(() => {
  const plan = selected.value
  if (!plan) return 0
  return daysUntil(plan.end_date, today.value)
})

interface PlanDayCell {
  date: string
  dayNumber: number
  weekday: number
  tasks: Task[]
  total: number
  done: number
  future: boolean
}

// 计划周期内的所有日期，任务按日期挂到格子上。7 列网格按周分行的原始数据
const planDays = computed<PlanDayCell[]>(() => {
  const plan = selected.value
  if (!plan) return []
  const start = new Date(`${plan.start_date}T00:00:00`)
  const end = new Date(`${plan.end_date}T00:00:00`)
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end < start) return []

  const byDate = new Map<string, Task[]>()
  plan.tasks.forEach((task) => {
    const rows = byDate.get(task.scheduled_date) || []
    rows.push(task)
    byDate.set(task.scheduled_date, rows)
  })

  const rows: PlanDayCell[] = []
  const cursor = new Date(start)
  // 后端支持 7 天至 3 年（1095 天），上限放到 1200 防脏数据把循环拉爆
  while (cursor <= end && rows.length < 1200) {
    const date = `${cursor.getFullYear()}-${String(cursor.getMonth() + 1).padStart(2, '0')}-${String(cursor.getDate()).padStart(2, '0')}`
    const tasks = byDate.get(date) || []
    rows.push({
      date,
      dayNumber: cursor.getDate(),
      weekday: cursor.getDay(),
      tasks,
      total: tasks.length,
      done: tasks.filter((task) => task.checkin_status === 'completed').length,
      future: date > today.value,
    })
    cursor.setDate(cursor.getDate() + 1)
  }
  return rows
})

// 超过 1 个月（>31 天）的计划在周期打卡区切换为按月翻页日历视图
const isMonthlyView = computed(() => (selected.value?.duration_days ?? 0) > 31)

const planMonths = computed<string[]>(() => {
  const seen = new Set<string>()
  const list: string[] = []
  for (const cell of planDays.value) {
    const ym = cell.date.slice(0, 7)
    if (!seen.has(ym)) {
      seen.add(ym)
      list.push(ym)
    }
  }
  return list
})

const activeMonth = ref('')

const activeMonthIndex = computed(() => {
  const idx = planMonths.value.indexOf(activeMonth.value)
  return idx >= 0 ? idx : 0
})

const canPrevMonth = computed(() => activeMonthIndex.value > 0)
const canNextMonth = computed(() => activeMonthIndex.value < planMonths.value.length - 1)

function formatMonthLabel(ym: string): string {
  const [y, m] = ym.split('-')
  if (!y || !m) return ym
  return `${y}年${Number(m)}月`
}

function goMonth(ym: string) {
  if (!planMonths.value.includes(ym)) return
  activeMonth.value = ym
  // 翻页后若当前选中日期不在目标月份内，默认落在该月第一个计划日（或今天）
  if (!pickedDate.value.startsWith(ym)) {
    const monthDays = planDays.value.filter((cell) => cell.date.startsWith(ym))
    if (monthDays.length) {
      pickedDate.value = monthDays.some((cell) => cell.date === today.value) ? today.value : monthDays[0].date
    }
  }
}

function prevMonth() {
  if (!canPrevMonth.value) return
  goMonth(planMonths.value[activeMonthIndex.value - 1])
}

function nextMonth() {
  if (!canNextMonth.value) return
  goMonth(planMonths.value[activeMonthIndex.value + 1])
}

const activeMonthStats = computed(() => {
  const ym = activeMonth.value
  const days = ym ? planDays.value.filter((cell) => cell.date.startsWith(ym)) : []
  return {
    total: days.reduce((sum, cell) => sum + cell.total, 0),
    done: days.reduce((sum, cell) => sum + cell.done, 0),
  }
})

// 周一为一周第一天，首尾补空格，保证 7 列对齐。
// 31 天及以内平铺整周期；超过 1 个月只展示 activeMonth 当月日历网格
const weekRows = computed<(PlanDayCell | null)[][]>(() => {
  const days = planDays.value
  if (!days.length) return []
  if (!isMonthlyView.value) {
    const firstWeekday = (new Date(`${days[0].date}T00:00:00`).getDay() + 6) % 7
    const cells: (PlanDayCell | null)[] = [...Array(firstWeekday).fill(null), ...days]
    while (cells.length % 7 !== 0) cells.push(null)
    const rows: (PlanDayCell | null)[][] = []
    for (let index = 0; index < cells.length; index += 7) rows.push(cells.slice(index, index + 7))
    return rows
  }
  const ym = activeMonth.value || planMonths.value[0]
  if (!ym) return []
  const [yStr, mStr] = ym.split('-')
  const year = Number(yStr)
  const month = Number(mStr)
  const lastDay = new Date(year, month, 0).getDate()
  const byDate = new Map(days.filter((cell) => cell.date.startsWith(ym)).map((cell) => [cell.date, cell]))
  const firstWeekday = (new Date(year, month - 1, 1).getDay() + 6) % 7
  const cells: (PlanDayCell | null)[] = [...Array(firstWeekday).fill(null)]
  for (let d = 1; d <= lastDay; d += 1) {
    const iso = `${yStr}-${mStr}-${String(d).padStart(2, '0')}`
    cells.push(byDate.get(iso) || null)
  }
  while (cells.length % 7 !== 0) cells.push(null)
  const rows: (PlanDayCell | null)[][] = []
  for (let index = 0; index < cells.length; index += 7) rows.push(cells.slice(index, index + 7))
  return rows
})

const pickedDate = ref('')

const pickedCell = computed(() => planDays.value.find((cell) => cell.date === pickedDate.value) || null)

const pickedTasks = computed(() => {
  const rows = pickedCell.value?.tasks || []
  // 没填时间的排在最后，时间只用于排序展示，不改任务本身
  return [...rows].sort((left, right) =>
    (left.scheduled_time || '99:99').localeCompare(right.scheduled_time || '99:99'),
  )
})

// 当日任务里是否有三餐：只有 meal 类才给「改这天的饮食」入口
const hasMealTasks = computed(() => pickedTasks.value.some((task) => task.category === 'meal'))

const todayInPlan = computed(() => planDays.value.some((cell) => cell.date === today.value))

function dayBackground(cell: PlanDayCell) {
  if (!cell.total) return cell.future ? 'transparent' : 'var(--color-bg-secondary)'
  if (cell.done >= cell.total) return 'var(--color-primary)'
  if (cell.done > 0) return 'color-mix(in srgb, var(--color-primary) 32%, transparent)'
  return 'color-mix(in srgb, var(--color-primary) 9%, transparent)'
}

function dayColor(cell: PlanDayCell) {
  return cell.total && cell.done >= cell.total ? 'var(--color-bg)' : 'var(--color-text-primary)'
}

// 用 duration_days 与剩余天数反推，避免直接按日期数组长度算（脏数据里 duration 可能和起止日期不一致）
const cycleDay = computed(() => {
  const duration = selected.value?.duration_days || 0
  if (!duration) return 0
  if (daysLeft.value < 0) return duration
  return Math.min(duration, Math.max(0, duration - daysLeft.value))
})

const cyclePercent = computed(() => {
  const total = selected.value?.duration_days || planDays.value.length
  if (!total) return 0
  return Math.min(100, Math.max(0, Math.round((cycleDay.value / total) * 100)))
})

const taskStats = computed(() => {
  const tasks = selected.value?.tasks || []
  const due = tasks.filter((task) => task.scheduled_date <= today.value)
  const todayTasks = tasks.filter((task) => task.scheduled_date === today.value)
  return {
    total: tasks.length,
    done: tasks.filter((task) => task.checkin_status === 'completed').length,
    dueTotal: due.length,
    dueDone: due.filter((task) => task.checkin_status === 'completed').length,
    todayTotal: todayTasks.length,
    todayDone: todayTasks.filter((task) => task.checkin_status === 'completed').length,
  }
})

// 全勤天数只统计已经过去且有任务的日期，未来的日子不参与，避免一开始就显示 0%
const elapsedStats = computed(() => {
  const days = planDays.value.filter((cell) => cell.date <= today.value && cell.total > 0)
  return { total: days.length, full: days.filter((cell) => cell.done >= cell.total).length }
})

// 三环用三个语义色区分：周期进度=主色、任务完成率=信息蓝、全勤天数=成功绿。
// 之前三环都是主色、只靠透明度拉开，视觉上像同一条环叠了三遍，分不出哪个是哪个
// 只有执行中或已暂停的计划才画进度环，待确认与历史计划不画
const showRings = computed(() => {
  const status = selected.value?.status
  return status === 'active' || status === 'paused'
})

const ringMetrics = computed(() => {
  const taskRate = taskStats.value.dueTotal
    ? Math.round((taskStats.value.dueDone / taskStats.value.dueTotal) * 100)
    : 0
  const fullRate = elapsedStats.value.total
    ? Math.round((elapsedStats.value.full / elapsedStats.value.total) * 100)
    : 0
  return [
    { key: 'cycle', label: '周期进度', percent: cyclePercent.value, radius: 78, color: 'var(--color-primary)' },
    { key: 'task', label: '任务完成率', percent: taskRate, radius: 60, color: 'var(--color-info)' },
    { key: 'full', label: '全勤天数', percent: fullRate, radius: 42, color: 'var(--color-success)' },
  ]
})

function circumference(radius: number) {
  return 2 * Math.PI * radius
}

function ringDash(percent: number, radius: number) {
  const total = circumference(radius)
  return `${(percent / 100) * total} ${total}`
}

const heroStats = computed(() => [
  { label: '周期第几天', value: `${cycleDay.value}`, unit: `/ ${selected.value?.duration_days ?? 0} 天` },
  { label: '剩余天数', value: `${Math.max(0, daysLeft.value)}`, unit: '天' },
  { label: '已完成任务', value: `${taskStats.value.done}`, unit: `/ ${taskStats.value.total} 项` },
  { label: '今日完成', value: `${taskStats.value.todayDone}`, unit: `/ ${taskStats.value.todayTotal} 项` },
])

const visibleMoreActions = computed(() => {
  const actions: { key: string; label: string; danger?: boolean }[] = []
  if (canAdjust.value) actions.push({ key: 'adjust', label: '生成调整版本' })
  if (canShift.value) actions.push({ key: 'shift', label: '整体改期' })
  if (selected.value?.status === 'completed') actions.push({ key: 'report', label: '生成本周期报告' })
  if (canReassess.value) actions.push({ key: 'reassess', label: '重新评估' })
  // 暂停与恢复是一对：执行中能暂停，暂停中能恢复
  if (selected.value?.status === 'active') actions.push({ key: 'pause', label: '暂停计划' })
  if (selected.value?.status === 'paused') actions.push({ key: 'resume', label: '恢复计划' })
  if (canCancel.value) actions.push({ key: 'cancel', label: '取消计划' })
  // 删除是最后一项，单独标红：它不可恢复，和上面那些改状态的操作用颜色分开
  if (selected.value) actions.push({ key: 'delete', label: '删除计划', danger: true })
  return actions
})

function syncPickedDate() {
  const days = planDays.value
  if (!days.length) {
    pickedDate.value = ''
    activeMonth.value = ''
    return
  }
  if (!days.some((cell) => cell.date === pickedDate.value)) {
    pickedDate.value = days.some((cell) => cell.date === today.value) ? today.value : days[0].date
  }
  const ym = pickedDate.value.slice(0, 7)
  if (planMonths.value.includes(ym)) {
    activeMonth.value = ym
  } else {
    activeMonth.value = planMonths.value[0] || ''
  }
}

async function load(preferId?: string) {
  loading.value = true
  try {
    // 两路一起拉：主列表只要还能执行的，历史区单取已取消与已归档的。
    // 分两次请求而不是本地过滤，是因为后端默认就把隐藏状态滤掉了，
    // 拿回来再筛等于让列表接口白算一遍。
    const [main, history] = await Promise.all([planApi.list(), planApi.list(true)])
    // 健康管理主列表展示执行中与已暂停计划；待确认/草稿计划单列展示，方便直接确认或放弃
    plans.value = main.filter((item) => item.status === 'active' || item.status === 'paused')
    pendingPlans.value = main.filter((item) => item.status === 'pending_review' || item.status === 'draft')
    historyPlans.value = history.filter((item) => ['completed', 'cancelled', 'superseded'].includes(item.status))
    // 从提醒中心或聊天卡片带 plan 参数进来时优先选中；否则默认选中执行中/已暂停计划，其次待确认草稿，再其次历史计划
    const wanted = preferId || (typeof route.query.plan === 'string' ? route.query.plan : '')
    const all = [...plans.value, ...pendingPlans.value, ...historyPlans.value]
    const allRaw = [...main, ...history]
    const target =
      wanted && allRaw.some((item) => item.id === wanted)
        ? wanted
        : selected.value && all.some((item) => item.id === selected.value?.id)
          ? selected.value.id
          : plans.value[0]?.id || pendingPlans.value[0]?.id || historyPlans.value[0]?.id
    selected.value = target ? await planApi.detail(target) : null
    shiftStart.value = selected.value?.start_date || ''
    shiftReason.value = ''
    pendingOpen.value = false
    syncPickedDate()
    await loadSummary()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '读取计划失败')
  } finally {
    loading.value = false
  }
}

function startRename(item: PlanSummary) {
  renamingId.value = item.id
  renameDraft.value = item.title
}

function cancelRename() {
  renamingId.value = ''
  renameDraft.value = ''
}

// 名字改了只影响列表与详情标题，不重建版本；所以就地替换两份列表里的 title，
// 不整页重拉，避免打卡地图和选中状态被刷掉
async function submitRename(item: PlanSummary) {
  const title = renameDraft.value.trim()
  if (!title) {
    toast.error('计划名称不能为空')
    return
  }
  if (title === item.title) {
    cancelRename()
    return
  }
  renameBusy.value = true
  try {
    const updated = await planApi.rename(item.id, title)
    const patch = (row: PlanSummary) => (row.id === updated.id ? { ...row, title: updated.title } : row)
    plans.value = plans.value.map(patch)
    historyPlans.value = historyPlans.value.map(patch)
    if (selected.value?.id === updated.id) selected.value = { ...selected.value, title: updated.title }
    cancelRename()
    toast.success('计划名称已更新')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '改名失败')
  } finally {
    renameBusy.value = false
  }
}

async function loadSummary() {
  const plan = selected.value
  // 草稿计划还没有打卡记录，取总结只会得到全零，不展示
  if (!plan || !['active', 'completed'].includes(plan.status)) {
    summary.value = null
    return
  }
  summary.value = await trackingApi.summary(plan.id).catch(() => null)
}

function pickDate(date: string) {
  pickedDate.value = date
  const ym = date.slice(0, 7)
  if (planMonths.value.includes(ym)) activeMonth.value = ym
}

function openDialog(key: DialogKey) {
  moreOpen.value = false
  if (key === 'adjust') adjustReason.value = ''
  if (key === 'shift') {
    shiftStart.value = selected.value?.start_date || ''
    shiftReason.value = ''
  }
  if (key === 'reassess') reassessReason.value = ''
  dialog.value = key
}

function closeDialog() {
  dialog.value = ''
}

async function generate() {
  const days = Number(duration.value)
  if (!isValidDuration(days)) {
    toast.error('周期需为 7 天倍数（如 7/14/21/28 天）或按月、年设置（最多 1095 天）')
    return
  }
  busy.value = true
  try {
    const plan = await planApi.generate(days, goal.value || undefined)
    toast.success('计划草稿已生成，确认后生效')
    closeDialog()
    await load(plan.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '生成失败')
  } finally {
    busy.value = false
  }
}

async function approve() {
  const version = pendingVersion.value
  if (!selected.value || !version) return
  busy.value = true
  try {
    selected.value = await planApi.approve(selected.value.id, version.id)
    toast.success('新版本已生效')
    await load(selected.value.id)
    // 确认新计划会把其他 active 计划置为 superseded，那些计划的提醒也会被服务端收掉
    await reminders.load().catch(() => undefined)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '确认失败')
  } finally {
    busy.value = false
  }
}

async function rejectPending() {
  const version = pendingVersion.value
  if (!selected.value || !version) return
  const wasAdjustment = pendingIsAdjustment.value
  busy.value = true
  try {
    const plan = await planApi.rejectVersion(selected.value.id, version.id)
    toast.success(wasAdjustment ? '这次调整已作废，计划保持原样' : '计划已取消')
    await load(plan.id)
    // 首次计划的草稿被否，计划本身也取消，提醒会跟着收掉；调整草稿被否则计划还在，
    // 不重拉也不影响。统一刷一次最省心，多一次请求换不会出现「铃铛不降」的疑惑
    await reminders.load().catch(() => undefined)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '作废失败')
  } finally {
    busy.value = false
  }
}

async function removeDraftTask(taskId: string) {
  const plan = selected.value
  const version = pendingVersion.value
  if (!plan || !version) return
  busy.value = true
  try {
    selected.value = await planApi.removeDraftTask(plan.id, version.id, taskId)
    toast.success('已从待确认版本里删掉')
    await loadSummary()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    busy.value = false
  }
}

async function submitAdjustmentFeedback(verdict: string) {
  const plan = selected.value
  const record = adjustment.value
  if (!plan || !record?.version_id) return
  const note = adjustmentNote.value.trim()
  const text = note ? `${verdict}：${note}` : verdict
  busy.value = true
  try {
    await planApi.adjustmentFeedback(plan.id, record.version_id, text)
    adjustmentNote.value = ''
    toast.success('反馈已记下')
    await load(plan.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '提交失败')
  } finally {
    busy.value = false
  }
}

async function adjust() {
  if (!selected.value || adjustReason.value.trim().length < 2) {
    toast.error('填写调整原因')
    return
  }
  busy.value = true
  try {
    await planApi.adjust(selected.value.id, adjustReason.value.trim())
    adjustReason.value = ''
    closeDialog()
    toast.success('已生成调整版本草稿，请确认后生效')
    await load(selected.value.id)
    if (selected.value?.pending_version) pendingOpen.value = true
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '调整失败')
  } finally {
    busy.value = false
  }
}

async function shiftPlan() {
  const plan = selected.value
  if (!plan) return
  if (!shiftStart.value || shiftStart.value === plan.start_date) {
    toast.error('新的开始日期要与当前不同')
    return
  }
  busy.value = true
  try {
    selected.value = await planApi.shift(plan.id, shiftStart.value, shiftReason.value.trim() || undefined)
    closeDialog()
    toast.success('已整体改期，任务日期同步平移')
    await load(plan.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '改期失败')
  } finally {
    busy.value = false
  }
}

async function reassess() {
  if (!selected.value) return
  const reason = reassessReason.value.trim() || '计划周期结束，主动发起重新评估'
  reassessing.value = true
  try {
    await trackingApi.reassessment(reason)
    await assessmentApi.create()
    reassessReason.value = ''
    closeDialog()
    toast.success('新的评估已生成，可以按新结果生成下一周期计划')
    router.push('/assessment')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '重新评估失败')
  } finally {
    reassessing.value = false
  }
}

async function createTrackingReport() {
  if (!selected.value) return
  moreOpen.value = false
  reporting.value = true
  try {
    const report = await reportApi.createTracking(selected.value.id)
    toast.success('本周期报告已生成')
    router.push(`/reports/${report.id}`)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '生成报告失败')
  } finally {
    reporting.value = false
  }
}

async function cancelPlan() {
  if (!selected.value) return
  busy.value = true
  try {
    await planApi.cancel(selected.value.id)
    closeDialog()
    toast.success('计划已取消')
    await load(selected.value.id)
    // 计划取消后，挂在它上面的提醒服务端会一并收掉。本地 store 不重拉的话，
    // 顶部铃铛的数字要等下一次进页面才变，用户会以为取消没生效
    await reminders.load().catch(() => undefined)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '取消失败')
  } finally {
    busy.value = false
  }
}

// 历史区直接删。这里没有「更多」菜单可挂，所以用一次 confirm 兜住；
// 文案要写清连带删掉什么，不能只说「确定删除」
async function removeHistory(item: PlanSummary) {
  if (!window.confirm(`删除「${item.title}」？它的全部任务与打卡记录会一起消失，无法恢复。`)) return
  try {
    await planApi.remove(item.id)
    toast.success('已删除')
    historyPlans.value = historyPlans.value.filter((row) => row.id !== item.id)
    if (selected.value?.id === item.id) {
      selected.value = null
      await load()
    }
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  }
}

async function deletePlan() {
  const plan = selected.value
  if (!plan) return
  busy.value = true
  try {
    await planApi.remove(plan.id)
    closeDialog()
    toast.success('计划已删除')
    // 必须先摘掉选中：load 里 selected.value?.id 会作为首选目标，
    // 保留它的话 load 会去拉一份刚被删掉的计划，拿到 404
    selected.value = null
    await load()
    await reminders.load().catch(() => undefined)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    busy.value = false
  }
}

function runMore(key: string) {
  if (key === 'report') {
    void createTrackingReport()
    return
  }
  // 暂停/恢复只切状态，没有参数要填，弹一层确认反而多一步
  if (key === 'pause') {
    void togglePause('pause')
    return
  }
  if (key === 'resume') {
    void togglePause('resume')
    return
  }
  openDialog(key as DialogKey)
}

async function togglePause(action: 'pause' | 'resume') {
  const plan = selected.value
  if (!plan) return
  busy.value = true
  try {
    selected.value = action === 'pause' ? await planApi.pause(plan.id) : await planApi.resume(plan.id)
    toast.success(action === 'pause' ? '计划已暂停，打卡与提醒都停下' : '计划已恢复')
    await load(plan.id)
    // 暂停后提醒不该再催，恢复后要重新算
    await reminders.load().catch(() => undefined)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '操作失败')
  } finally {
    busy.value = false
  }
}

function openFeedback(task: Task) {
  feedbackTask.value = feedbackTask.value === task.id ? '' : task.id
  feedbackText.value = ''
}

function openReschedule(task: Task) {
  rescheduleTask.value = rescheduleTask.value === task.id ? '' : task.id
  rescheduleDate.value = task.scheduled_date
  editTime.value = task.scheduled_time || ''
  editReminder.value = task.reminder_enabled
}

async function reschedule(task: Task) {
  if (!rescheduleDate.value) {
    toast.error('选择新的任务日期')
    return
  }
  const patch = buildTaskPatch(task, {
    scheduled_date: rescheduleDate.value,
    scheduled_time: editTime.value,
    reminder_enabled: editReminder.value,
  })
  if (!patch.changed) {
    toast.error('日期、时间与提醒都没有变化')
    return
  }
  busy.value = true
  try {
    await planApi.patchTask(task.id, patch.body)
    rescheduleTask.value = ''
    toast.success('任务已更新')
    await load(selected.value?.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '调整失败')
  } finally {
    busy.value = false
  }
}

// 正在展开口味反馈的那一顿。一次只允许展开一个，同时摊开多个按钮会盖住任务本身
const tasteOpenFor = ref('')
// 本次选择的反馈值，选完立即提交
const tastePicked = ref('')

function toggleTaste(task: Task) {
  if (tasteOpenFor.value === task.id) {
    tasteOpenFor.value = ''
    return
  }
  tasteOpenFor.value = task.id
  tastePicked.value = ''
}

// 反馈后的提示要说明具体影响，不能统一说「已记下」
function tasteFeedbackMessage(verdict: string, affectedStyle: string | null): string {
  if (verdict === 'good') return '已记下，以后会偶尔安排这道菜'
  if (verdict === 'never_again') return '已记下，这道菜不会再出现'
  if (verdict === 'salty') {
    return affectedStyle
      ? `已记下，下次${affectedStyle}类菜会少放盐`
      : '已记下，下次这道菜会少放盐'
  }
  if (verdict === 'bland') {
    return affectedStyle ? `已记下，下次${affectedStyle}类菜会加重调味` : '已记下，下次会加重调味'
  }
  if (verdict === 'greasy') {
    return affectedStyle ? `已记下，下次${affectedStyle}类菜会减少用油` : '已记下，下次会减少用油'
  }
  return '已记下，下次会调整'
}

async function submitTaste(task: Task, verdict: string) {
  if (busy.value) return
  busy.value = true
  tastePicked.value = verdict
  try {
    // 只提交口味反馈，不动打卡状态。吃完才评价，这一顿通常已经打过卡了，
    // 走打卡接口会把状态重写一遍，还可能撞上重复提交的校验
    const result = await planApi.tasteFeedback(task.id, verdict)
    tasteOpenFor.value = ''
    // 告诉用户这次反馈影响了什么，否则他不知道填了有没有用。
    // 「好吃」和「不想再吃」没有 affected_style，要按反馈类型分别说
    toast.success(tasteFeedbackMessage(verdict, result.affected_style))
    await load(selected.value?.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '反馈提交失败')
  } finally {
    busy.value = false
    tastePicked.value = ''
  }
}

async function checkin(task: Task, status: 'completed' | 'partial' | 'skipped') {
  busy.value = true
  try {
    const feedback = feedbackTask.value === task.id ? feedbackText.value : undefined
    // 带上任务自己的日期：补打昨天必须记在昨天。不带的话后端会用今天，
    // 打卡地图上昨天仍是 0，今天平白多出一条，周期完成率也是错的
    await planApi.checkin(task.id, status, feedback, task.scheduled_date)
    feedbackTask.value = ''
    toast.success(status === 'completed' ? '已完成打卡' : status === 'partial' ? '已记录为部分完成' : '已标记跳过')
    await load(selected.value?.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '打卡失败')
  } finally {
    busy.value = false
  }
}

// 单日饮食修改：只改选中那一天的三餐，其他天不动
async function submitMealChange() {
  const plan = selected.value
  if (!plan || !pickedDate.value) return
  mealBusy.value = true
  try {
    selected.value = await planApi.updateDayMeals(plan.id, pickedDate.value, {
      note: mealNote.value.trim() || undefined,
    })
    mealNote.value = ''
    toast.success('这天的饮食已更新')
    await load(plan.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '更新失败')
  } finally {
    mealBusy.value = false
  }
}

function onDocumentPointerDown(event: PointerEvent) {
  if (!moreOpen.value) return
  const target = event.target as Node | null
  if (moreWrap.value && target && !moreWrap.value.contains(target)) moreOpen.value = false
}

function onDocumentKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape') return
  if (dialog.value) closeDialog()
  else if (moreOpen.value) moreOpen.value = false
}

onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointerDown)
  document.addEventListener('keydown', onDocumentKeydown)
  void load()
})

onUnmounted(() => {
  document.removeEventListener('pointerdown', onDocumentPointerDown)
  document.removeEventListener('keydown', onDocumentKeydown)
})
</script>

<template>
  <div class="flex flex-col gap-4">
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <h1 class="page-title">健康管理</h1>
          <p class="page-subtitle">一个周期一份计划，按日打卡，指标与完成情况都留在这里</p>
        </div>
        <div class="flex items-center gap-2">
          <button class="btn btn-primary" type="button" :disabled="busy" @click="openDialog('create')">新建计划</button>
          <div v-if="selected" ref="moreWrap" class="relative">
            <button
              class="btn btn-ghost"
              type="button"
              :aria-expanded="moreOpen"
              @click="moreOpen = !moreOpen"
            >
              更多
              <AppIcon name="chevron-right" :size="16" class="rotate-90" />
            </button>
            <div
              v-if="moreOpen"
              class="glass-strong absolute right-0 top-[46px] z-30 w-[200px] rounded-[16px] p-1.5 shadow-xl"
            >
              <button
                v-for="action in visibleMoreActions"
                :key="action.key"
                class="more-item"
                :class="action.danger ? 'is-danger' : ''"
                type="button"
                @click="runMore(action.key)"
              >
                {{ action.label }}
              </button>
              <p v-if="!visibleMoreActions.length" class="px-2 py-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                当前计划没有可执行的操作
              </p>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section v-if="pendingPlans.length" class="glass card-pad-sm" data-testid="pending-plans-section">
      <div class="mb-2 flex items-center justify-between gap-2">
        <span class="text-[11px] font-medium" :style="{ color: 'var(--color-text-tertiary)' }">
          待确认草稿（{{ pendingPlans.length }} 份 · 确认后生效）
        </span>
      </div>
      <div class="plan-tabs scroll-thin flex gap-2.5 overflow-x-auto pb-0.5">
        <div
          v-for="item in pendingPlans"
          :key="item.id"
          class="plan-tab shrink-0 rounded-[14px] border px-3.5 py-2.5 transition-all"
          :class="{ 'is-active': item.id === selected?.id }"
        >
          <button class="min-w-0 text-left" type="button" @click="load(item.id)">
            <span class="flex items-center gap-2">
              <span class="h-2 w-2 shrink-0 rounded-full" :style="{ background: 'var(--color-warning, #f59e0b)' }" />
              <span class="max-w-[180px] truncate text-[13px] font-medium">{{ item.title }}</span>
              <span class="chip chip-muted">{{ planStatusText(item.status) }}</span>
            </span>
            <span class="mt-1 block text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ item.duration_days }} 天 · {{ item.start_date }} 起
            </span>
          </button>
        </div>
      </div>
    </section>

    <section v-if="plans.length" class="glass card-pad-sm">
      <div class="mb-2 flex items-center justify-between gap-2">
        <span class="text-[11px] font-medium" :style="{ color: 'var(--color-text-tertiary)' }">
          当前计划（{{ plans.length }} 份 · 仅展示执行中与已暂停）
        </span>
      </div>
      <div class="plan-tabs scroll-thin flex gap-2.5 overflow-x-auto pb-0.5">
        <div
          v-for="item in plans"
          :key="item.id"
          class="plan-tab shrink-0 rounded-[14px] border px-3.5 py-2.5 transition-all"
          :class="{ 'is-active': item.id === selected?.id }"
        >
          <template v-if="renamingId === item.id">
            <input
              v-model="renameDraft"
              class="field text-[12px]"
              maxlength="128"
              :disabled="renameBusy"
              @keydown.enter.prevent="submitRename(item)"
              @keydown.esc.prevent="cancelRename"
            />
            <div class="mt-1 flex items-center gap-1">
              <button class="btn btn-primary !px-2 !py-0.5 text-[11px]" type="button" :disabled="renameBusy" @click="submitRename(item)">
                保存
              </button>
              <button class="btn btn-ghost !px-2 !py-0.5 text-[11px]" type="button" :disabled="renameBusy" @click="cancelRename">
                取消
              </button>
            </div>
          </template>
          <template v-else>
            <div class="flex items-center gap-2.5">
              <button class="min-w-0 text-left" type="button" @click="load(item.id)">
                <span class="flex items-center gap-2">
                  <span
                    class="h-2 w-2 shrink-0 rounded-full"
                    :style="{ background: item.status === 'active' ? 'var(--color-success)' : 'var(--color-text-tertiary)' }"
                    aria-hidden="true"
                  />
                  <span class="max-w-[168px] truncate text-[12px] font-medium">{{ item.title }}</span>
                  <span class="chip shrink-0" :class="planStatusTone(item.status)">{{ planStatusText(item.status) }}</span>
                </span>
                <span class="mt-1 block pl-4 text-[10px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ item.start_date }} 至 {{ item.end_date }} · {{ item.duration_days }} 天
                </span>
              </button>
              <button
                class="btn btn-ghost !px-1.5 !py-0.5 text-[11px]"
                type="button"
                :aria-label="`重命名 ${item.title}`"
                @click="startRename(item)"
              >
                改名
              </button>
            </div>
          </template>
        </div>
      </div>
    </section>

    <!-- 历史计划：已取消与已归档的收在这里，折叠起来不占主列表 -->
    <section v-if="historyPlans.length" class="glass card-pad-sm">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 class="card-title">历史计划</h2>
        <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :aria-expanded="historyOpen" @click="historyOpen = !historyOpen">
          {{ historyOpen ? '收起' : '展开' }}（{{ historyPlans.length }} 份）
        </button>
      </div>
      <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        已取消与已归档的计划留在这里，可以点开看，也可以改名，但不再进主列表。
      </p>
      <div v-if="historyOpen" class="scroll-thin mt-3 flex max-h-56 flex-col gap-1.5 overflow-y-auto">
        <div
          v-for="item in historyPlans"
          :key="item.id"
          class="rounded-[12px] px-2 py-1.5"
          :style="{ background: 'var(--color-bg-secondary)' }"
        >
          <template v-if="renamingId === item.id">
            <input
              v-model="renameDraft"
              class="field text-[12px]"
              maxlength="128"
              :disabled="renameBusy"
              @keydown.enter.prevent="submitRename(item)"
              @keydown.esc.prevent="cancelRename"
            />
            <div class="mt-1 flex items-center gap-1">
              <button class="btn btn-primary !px-2 !py-0.5 text-[11px]" type="button" :disabled="renameBusy" @click="submitRename(item)">
                保存
              </button>
              <button class="btn btn-ghost !px-2 !py-0.5 text-[11px]" type="button" :disabled="renameBusy" @click="cancelRename">
                取消
              </button>
            </div>
          </template>
          <div v-else class="flex items-center justify-between gap-2">
            <button class="min-w-0 flex-1 text-left" type="button" @click="load(item.id)">
              <span class="flex items-center gap-2">
                <span class="truncate text-[12px]">{{ item.title }}</span>
                <span class="chip shrink-0" :class="planStatusTone(item.status)">{{ planStatusText(item.status) }}</span>
              </span>
            </button>
            <button
              class="btn btn-ghost !px-2 !py-0.5 text-[11px]"
              type="button"
              :aria-label="`重命名 ${item.title}`"
              @click="startRename(item)"
            >
              改名
            </button>
            <button
              class="btn btn-ghost !px-2 !py-0.5 text-[11px]"
              type="button"
              :style="{ color: 'var(--color-danger)' }"
              :aria-label="`删除 ${item.title}`"
              @click="removeHistory(item)"
            >
              删除
            </button>
          </div>
        </div>
      </div>
    </section>

    <template v-if="selected">
      <!-- 待确认版本改顶部提示条：不确认就不生效，所以放在计划内容之前 -->
      <section v-if="pendingVersion" class="glass card-pad pending-banner">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="min-w-0 flex-1">
            <p class="text-[13px] font-medium">
              待确认 v{{ pendingVersion.version_no }}
              <span class="ml-1 font-normal" :style="{ color: 'var(--color-text-secondary)' }">
                {{ pendingVersion.change_reason || '首次生成的计划' }}
              </span>
            </p>
            <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              共 {{ pendingVersion.tasks.length }} 项任务。确认后按这一版执行{{ pendingIsAdjustment ? '，放弃则继续用原版本' : '，不接受则计划取消' }}。
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button class="btn btn-primary" type="button" :disabled="busy" @click="approve">确认启用</button>
            <button class="btn btn-ghost" type="button" :disabled="busy" @click="rejectPending">
              {{ pendingIsAdjustment ? '放弃这次调整' : '不接受这份计划' }}
            </button>
            <button class="btn btn-ghost" type="button" @click="pendingOpen = !pendingOpen">
              {{ pendingOpen ? '收起任务' : '查看任务' }}
            </button>
          </div>
        </div>
        <ul v-if="pendingOpen" class="scroll-thin mt-3 flex max-h-56 flex-col gap-1 overflow-y-auto">
          <li
            v-for="item in pendingVersion.tasks"
            :key="item.id"
            class="flex items-center justify-between gap-2 rounded-[8px] px-2 py-1 text-[11px]"
            :style="{ background: 'var(--color-bg-secondary)' }"
          >
            <span class="truncate">{{ item.scheduled_date }} {{ item.title }}</span>
            <button class="btn btn-ghost !px-2 !py-0.5 text-[11px]" type="button" :disabled="busy" @click="removeDraftTask(item.id)">
              删掉
            </button>
          </li>
        </ul>
      </section>

      <!-- 周期概览：三层环看进度，右侧四个数看具体量 -->
      <section class="glass card-pad">
        <div class="grid items-center gap-5" :class="showRings ? 'lg:grid-cols-[220px_1fr]' : ''">
          <!-- 已取消、已放弃的计划不再画进度环：它已经没有「进度」可言，
               三环全 0 反而像没开始，容易和刚建的计划混淆 -->
          <div v-if="showRings" class="flex flex-col items-center">
            <svg viewBox="0 0 180 180" class="h-[180px] w-[180px]" role="img" aria-label="周期进度环">
              <g transform="rotate(-90 90 90)">
                <circle
                  v-for="ring in ringMetrics"
                  :key="`track-${ring.key}`"
                  cx="90"
                  cy="90"
                  :r="ring.radius"
                  fill="none"
                  stroke="var(--color-bg-secondary)"
                  stroke-width="10"
                />
                <circle
                  v-for="ring in ringMetrics"
                  :key="ring.key"
                  cx="90"
                  cy="90"
                  :r="ring.radius"
                  fill="none"
                  :stroke="ring.color"
                  stroke-width="10"
                  stroke-linecap="round"
                  :stroke-dasharray="ringDash(ring.percent, ring.radius)"
                />
              </g>
              <text
                x="90"
                y="88"
                text-anchor="middle"
                fill="var(--color-text-primary)"
                style="font-size: 22px; font-weight: 600"
              >{{ ringMetrics[0].percent }}%</text>
              <text
                x="90"
                y="106"
                text-anchor="middle"
                fill="var(--color-text-tertiary)"
                style="font-size: 10px"
              >周期进度</text>
            </svg>
            <div class="mt-2 flex w-[180px] flex-col gap-1">
              <span
                v-for="ring in ringMetrics"
                :key="`legend-${ring.key}`"
                class="flex items-center justify-between text-[11px]"
              >
                <span class="flex items-center gap-1.5" :style="{ color: 'var(--color-text-secondary)' }">
                  <span
                    class="h-2 w-2 rounded-full"
                    :style="{ background: ring.color }"
                  />
                  {{ ring.label }}
                </span>
                <span class="font-medium tabular-nums">{{ ring.percent }}%</span>
              </span>
            </div>
          </div>

          <div class="min-w-0">
            <div class="flex flex-wrap items-start justify-between gap-2">
              <div class="min-w-0">
                <h2 class="truncate text-[16px] font-semibold">{{ selected.title }}</h2>
                <p class="page-subtitle">{{ selected.start_date }} 至 {{ selected.end_date }}，共 {{ selected.duration_days }} 天</p>
              </div>
              <span class="chip" :class="planStatusTone(selected.status)">{{ planStatusText(selected.status) }}</span>
            </div>

            <div class="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
              <div v-for="item in heroStats" :key="item.label" class="tile">
                <p class="metric-label">{{ item.label }}</p>
                <p class="mt-0.5 text-[17px] font-semibold leading-tight">
                  {{ item.value }}
                  <span class="text-[11px] font-normal" :style="{ color: 'var(--color-text-tertiary)' }">{{ item.unit }}</span>
                </p>
              </div>
            </div>

            <div v-if="overview?.dimensions.length" class="mt-3 flex flex-wrap items-center gap-1.5">
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">覆盖维度</span>
              <span v-for="dim in overview.dimensions" :key="dim" class="chip chip-muted">
                {{ dimensionNames[dim] || dim }}
              </span>
            </div>
            <p v-else class="mt-3 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">这份计划没有标注覆盖维度</p>
          </div>
        </div>

        <!-- 计划说明与事项：原来在「任务构成」卡里。任务构成条形图删掉后，
             目标、注意事项、依据资料、事项清单这些只在这里出现，不能跟着一起消失 -->
        <div class="mt-4 border-t pt-3" :style="{ borderColor: 'var(--color-border)' }">
          <!-- 目标常显：折叠状态下只剩一行标题会显得这张卡没内容，
               而目标是这份计划做什么的一句话答案，本来就该看得见 -->
          <p class="text-[12px] leading-relaxed" :style="{ color: 'var(--color-text-secondary)' }">
            <span :style="{ color: 'var(--color-text-tertiary)' }">阶段目标：</span>{{ selected.goal || '围绕评估结论安排每日可执行的记录与调整任务' }}
          </p>
          <button class="mt-2 flex w-full items-center justify-between" type="button" @click="explainOpen = !explainOpen">
            <span class="text-[11px] font-medium" :style="{ color: 'var(--color-text-tertiary)' }">注意事项、依据资料与事项清单</span>
            <span class="flex items-center gap-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ explainOpen ? '收起' : '展开' }}
              <AppIcon name="chevron-right" :size="16" :class="explainOpen ? 'rotate-90' : ''" />
            </span>
          </button>
          <div v-if="explainOpen" class="mt-2 flex flex-col gap-2">
            <div v-if="selected.cautions.length">
              <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">注意事项</p>
              <ul class="mt-1 flex flex-col gap-1">
                <li v-for="line in selected.cautions" :key="line" class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">{{ line }}</li>
              </ul>
            </div>
            <div v-if="selected.basis.length">
              <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">依据资料</p>
              <ul class="mt-1 flex flex-col gap-1">
                <li
                  v-for="(src, i) in selected.basis"
                  :key="`${src.title}-${i}`"
                  class="text-[11px]"
                  :style="{ color: 'var(--color-text-secondary)' }"
                >
                  {{ src.title || '资料' }}<span v-if="src.version" :style="{ color: 'var(--color-text-tertiary)' }">（{{ src.version }}）</span>
                </li>
              </ul>
            </div>
            <div v-if="overview?.taskKinds.length">
              <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">事项清单</p>
              <ul class="mt-1 flex flex-col gap-1.5">
                <li v-for="kind in overview.taskKinds" :key="kind.title" class="text-[11px]">
                  <span class="chip chip-muted mr-1 align-middle">{{ categoryLabel(kind.category) }}</span>
                  <span class="font-medium">{{ kind.title }}</span>
                  <span v-if="kind.frequency === 'every_other_day'" class="ml-1" :style="{ color: 'var(--color-text-tertiary)' }">隔天</span>
                </li>
              </ul>
            </div>
          </div>
        </div>
      </section>

      <div class="grid items-start gap-3">
          <!-- 整周期打卡地图：7 列一周，点日期切换下方任务 -->
          <section class="glass card-pad">
            <div class="card-head flex-wrap gap-2">
              <div class="flex flex-wrap items-center gap-2">
                <h2 class="card-title">周期打卡</h2>
                <span v-if="isMonthlyView" class="chip chip-muted" data-testid="monthly-view-badge">按月视图</span>
              </div>
              <div class="flex flex-wrap items-center gap-2">
                <div v-if="isMonthlyView && planMonths.length" class="flex items-center gap-1.5" data-testid="month-pager">
                  <button
                    class="btn btn-ghost !px-2 !py-1 text-[11px]"
                    type="button"
                    data-testid="month-prev"
                    :disabled="!canPrevMonth"
                    @click="prevMonth"
                  >
                    上个月
                  </button>
                  <select
                    v-if="planMonths.length > 3"
                    :value="activeMonth"
                    class="field !h-7 !w-auto !py-0 !px-2 text-[11px]"
                    aria-label="选择月份"
                    data-testid="month-select"
                    @change="goMonth(($event.target as HTMLSelectElement).value)"
                  >
                    <option v-for="ym in planMonths" :key="ym" :value="ym">{{ formatMonthLabel(ym) }}</option>
                  </select>
                  <span v-else class="min-w-[82px] text-center text-[12px] font-medium" data-testid="month-label">
                    {{ formatMonthLabel(activeMonth) }}
                  </span>
                  <span class="text-[11px] tabular-nums" :style="{ color: 'var(--color-text-tertiary)' }">
                    {{ activeMonthIndex + 1 }} / {{ planMonths.length }} 月
                  </span>
                  <button
                    class="btn btn-ghost !px-2 !py-1 text-[11px]"
                    type="button"
                    data-testid="month-next"
                    :disabled="!canNextMonth"
                    @click="nextMonth"
                  >
                    下个月
                  </button>
                </div>
                <span v-if="isMonthlyView" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  本月 {{ activeMonthStats.done }} / {{ activeMonthStats.total }} 项
                </span>
                <span v-else class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  点日期查看当天任务
                </span>
                <button
                  v-if="todayInPlan && (pickedDate !== today || (isMonthlyView && activeMonth !== today.slice(0, 7)))"
                  class="btn btn-ghost !px-2 !py-1 text-[11px]"
                  type="button"
                  @click="pickDate(today)"
                >
                  回到今天
                </button>
              </div>
            </div>

            <div v-if="!planDays.length" class="py-4 text-center text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
              这个周期还没有任务
            </div>
            <template v-else>
              <div class="mb-1 grid grid-cols-7 gap-1.5">
                <span
                  v-for="label in ['一', '二', '三', '四', '五', '六', '日']"
                  :key="label"
                  class="text-center text-[11px]"
                  :style="{ color: 'var(--color-text-tertiary)' }"
                >{{ label }}</span>
              </div>
              <div class="flex flex-col gap-1.5">
                <div v-for="(week, index) in weekRows" :key="index" class="grid grid-cols-7 gap-1.5">
                  <button
                    v-for="(cell, cellIndex) in week"
                    :key="cell ? cell.date : `blank-${cellIndex}`"
                    class="plan-day flex min-h-[54px] flex-col items-start justify-between rounded-[12px] border p-1.5 text-left"
                    :class="[
                      cell && cell.date === pickedDate ? 'is-picked' : '',
                      cell ? '' : 'invisible',
                    ]"
                    :type="cell ? 'button' : undefined"
                    :disabled="!cell"
                    :data-testid="cell ? 'plan-day' : undefined"
                    :title="cell ? `${cell.date}：完成 ${cell.done} / ${cell.total}` : undefined"
                    :style="cell
                      ? {
                          background: dayBackground(cell),
                          color: dayColor(cell),
                          borderStyle: cell.future ? 'dashed' : 'solid',
                          borderColor: cell.total ? 'transparent' : 'var(--color-border)',
                          cursor: 'pointer',
                        }
                      : undefined"
                    @click="cell && pickDate(cell.date)"
                  >
                    <template v-if="cell">
                      <span class="flex w-full items-center justify-between text-[11px]">
                        <span class="font-medium">{{ cell.dayNumber }}</span>
                        <span v-if="cell.date === today" class="h-1 w-1 rounded-full" :style="{ background: 'currentColor' }" />
                      </span>
                      <span class="text-[11px]" :style="{ opacity: cell.total ? 0.8 : 0.7 }">
                        {{ cell.total ? `${cell.done}/${cell.total}` : '无任务' }}
                      </span>
                    </template>
                  </button>
                </div>
              </div>
              <div class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                <span class="flex items-center gap-1.5"><span class="h-2.5 w-2.5 rounded-[4px]" :style="{ background: 'var(--color-primary)' }" />全部完成</span>
                <span class="flex items-center gap-1.5"><span class="h-2.5 w-2.5 rounded-[4px]" :style="{ background: 'color-mix(in srgb, var(--color-primary) 32%, transparent)' }" />部分完成</span>
                <span class="flex items-center gap-1.5"><span class="h-2.5 w-2.5 rounded-[4px]" :style="{ background: 'color-mix(in srgb, var(--color-primary) 9%, transparent)', border: '1px solid var(--color-border)' }" />有任务未完成</span>
                <span class="flex items-center gap-1.5"><span class="h-2.5 w-2.5 rounded-[4px]" :style="{ background: 'var(--color-bg-secondary)' }" />无任务</span>
              </div>
            </template>
          </section>

          <!-- 当日任务时间轴：按时间从早到晚，打卡动作只在这一条里 -->
          <section class="glass card-pad">
            <div class="card-head">
              <h2 class="card-title">
                {{ pickedDate ? `${pickedDate} ${weekdayLabel(pickedDate)}` : '当日任务' }}
                <span v-if="pickedDate === today" class="chip chip-muted ml-2 align-middle">今天</span>
              </h2>
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ pickedCell?.total ? `完成 ${pickedCell.done} / ${pickedCell.total}` : '' }}
              </span>
            </div>

            <div v-if="hasMealTasks" class="mb-3 flex flex-wrap items-end gap-2">
              <div>
                <label class="label" for="meal-note">改这天的饮食</label>
                <input id="meal-note" v-model="mealNote" class="field w-[240px] max-w-full" placeholder="例如：晚餐想吃辣一点" />
              </div>
              <button
                class="btn !px-3 !py-1 text-[11px]"
                :class="mealNote.trim() ? 'btn-primary' : 'btn-ghost opacity-55 cursor-not-allowed'"
                type="button"
                :disabled="mealBusy || !mealNote.trim()"
                @click="submitMealChange"
              >
                {{ mealBusy ? '调整中' : '调整计划' }}
              </button>
            </div>

            <EmptyState
              v-if="!pickedTasks.length"
              :title="pickedCell?.future ? '这一天还没到' : '这一天没有任务'"
              :description="pickedCell?.future ? '任务到当天才会显示打卡操作' : '换一天看看，或从周期打卡图上选其他日期'"
            />
            <ol v-else class="flex flex-col">
              <li v-for="(task, index) in pickedTasks" :key="task.id" class="flex gap-3">
                <div class="w-[46px] shrink-0 pt-2 text-right text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ task.scheduled_time || '任意' }}
                </div>
                <div class="flex shrink-0 flex-col items-center">
                  <span
                    class="mt-2.5 h-2.5 w-2.5 rounded-full"
                    :style="{
                      background: task.checkin_status === 'completed' ? 'var(--color-primary)' : 'var(--color-bg-secondary)',
                      border: task.checkin_status === 'completed' ? '0' : '1px solid var(--color-border)',
                    }"
                  />
                  <span
                    v-if="index < pickedTasks.length - 1"
                    class="w-px flex-1"
                    :style="{ background: 'var(--color-border)' }"
                  />
                </div>
                <div class="tile mb-2 min-w-0 flex-1">
                  <div class="flex flex-wrap items-start justify-between gap-2">
                    <div class="min-w-0">
                      <div class="flex flex-wrap items-center gap-2">
                        <span class="chip chip-muted shrink-0">{{ categoryLabel(task.category) }}</span>
                        <p class="text-[13px] font-medium">{{ task.title }}</p>
                        <!-- 口味标签贴在菜名旁边，让用户不点开就知道这顿清淡还是辣。
                             没有标签时整块不渲染，不留空占位 -->
                        <span v-if="task.taste" :class="tasteClass(task.taste)">{{ task.taste }}</span>
                        <!-- 已完成的状态只留右侧那一处，左侧不再重复一遍。
                             其他状态（部分完成/已跳过）仍在这里标出来 -->
                        <span
                          v-if="task.checkin_status && task.checkin_status !== 'completed'"
                          class="chip chip-muted"
                        >
                          {{ checkinLabel(task.checkin_status) }}
                        </span>
                      </div>
                      <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                        <span v-if="task.duration_minutes">{{ task.duration_minutes }} 分钟 · </span>
                        <span v-if="task.reminder_enabled">当天提醒</span>
                        <span v-else>不提醒</span>
                      </p>
                      <p class="mt-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
                        <span :style="{ color: 'var(--color-text-tertiary)' }">完成标准：</span>{{ task.completion_criteria }}
                      </p>
                      <p v-if="task.description" class="mt-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
                        <span :style="{ color: 'var(--color-text-tertiary)' }">做法：</span>{{ task.description }}
                      </p>
                    </div>
                    <div class="flex flex-wrap items-center gap-2">
                      <template v-if="canCheckin">
                        <!-- 已完成的不再挂任何操作：再点「完成」「跳过」都没有意义，
                             留着四个灰按钮只会让人以为还有事情要做 -->
                        <template v-if="task.checkin_status === 'completed'">
                          <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">已完成</span>
                          <!-- 吃完才能评价，所以已完成的任务恰恰最需要这个入口。
                               之前只把入口放在未完成分支里，等于让它永远用不上 -->
                          <button
                            v-if="canTasteFeedback(task)"
                            class="btn btn-ghost !px-2 !py-1 text-[11px]"
                            type="button"
                            @click="toggleTaste(task)"
                          >
                            评价口味
                          </button>
                        </template>
                        <span v-else-if="isFutureTask(task.scheduled_date, today)" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">未到日期</span>
                        <template v-else>
                          <span v-if="isBackfillTask(task.scheduled_date, today, task.checkin_status)" class="chip chip-muted">补打</span>
                          <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" @click="openFeedback(task)">未完成原因</button>
                          <!-- 口味评价只对三餐有意义，其他任务不显示入口。
                               完全可选：不点也不影响打卡 -->
                          <button
                            v-if="canTasteFeedback(task)"
                            class="btn btn-ghost !px-2 !py-1 text-[11px]"
                            type="button"
                            @click="toggleTaste(task)"
                          >
                            评价口味
                          </button>
                          <button
                            v-if="!task.checkin_status && task.scheduled_date >= today"
                            class="btn btn-ghost !px-2 !py-1 text-[11px]"
                            type="button"
                            @click="openReschedule(task)"
                          >
                            调整
                          </button>
                          <button class="btn btn-primary !px-3 !py-1 text-[11px]" type="button" :disabled="busy" @click="checkin(task, 'completed')">
                            {{ isBackfillTask(task.scheduled_date, today, task.checkin_status) ? '补记完成' : '完成' }}
                          </button>
                          <button class="btn btn-ghost !px-3 !py-1 text-[11px]" type="button" :disabled="busy" @click="checkin(task, 'skipped')">跳过</button>
                        </template>
                      </template>
                      <span v-else class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">计划不在执行中，只读</span>
                    </div>
                  </div>

                  <!-- 快捷口味反馈：点「评价口味」才展开，避免每顿都摊一排按钮。
                       选完立即提交并收起，不需要额外的确定步骤 -->
                  <div v-if="tasteOpenFor === task.id" class="taste-feedback">
                    <button
                      v-for="option in TASTE_VERDICTS"
                      :key="option.value"
                      :class="['taste-feedback-btn', { 'is-selected': tastePicked === option.value }]"
                      type="button"
                      :disabled="busy"
                      @click="submitTaste(task, option.value)"
                    >
                      {{ option.label }}
                    </button>
                  </div>

                  <div v-if="rescheduleTask === task.id" class="mt-2 flex flex-wrap items-end gap-2">
                    <div>
                      <label class="label" :for="`reschedule-${task.id}`">新的日期</label>
                      <input
                        :id="`reschedule-${task.id}`"
                        v-model="rescheduleDate"
                        class="field w-[150px]"
                        type="date"
                        :min="selected.start_date > today ? selected.start_date : today"
                        :max="selected.end_date"
                      />
                    </div>
                    <div>
                      <label class="label" :for="`time-${task.id}`">提醒时间</label>
                      <input :id="`time-${task.id}`" v-model="editTime" class="field w-[104px]" placeholder="HH:MM" />
                    </div>
                    <label class="flex items-center gap-2 pb-2 text-[12px]">
                      <input v-model="editReminder" type="checkbox" />
                      当天提醒
                    </label>
                    <button class="btn btn-primary !py-1 text-[11px]" type="button" :disabled="busy" @click="reschedule(task)">保存调整</button>
                    <p class="w-full text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                      日期只能落在计划周期内，已打卡的任务不能改日期
                    </p>
                  </div>

                  <div v-if="feedbackTask === task.id" class="mt-2">
                    <textarea v-model="feedbackText" class="field h-16 resize-none" placeholder="填写执行困难或原因，不会据此判断健康变差" />
                    <button class="btn btn-ghost mt-2 !py-1 text-[11px]" type="button" :disabled="busy" @click="checkin(task, 'partial')">提交部分完成</button>
                  </div>
                </div>
              </li>
            </ol>
          </section>

          <section v-if="summary" class="glass card-pad">
            <div class="card-head">
              <h2 class="card-title">周期累计总结（截至今日）</h2>
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ summary.period_start }} 至 {{ summary.period_end }}
              </span>
            </div>
            <div class="flex flex-wrap items-end gap-x-6 gap-y-3">
              <div>
                <p class="metric-label">完成率</p>
                <p class="metric-value">{{ summary.completion_rate }}%</p>
              </div>
              <div>
                <p class="metric-label">已完成任务</p>
                <p class="metric-value">{{ summary.task_completed }} / {{ summary.task_total }}</p>
              </div>
              <div>
                <p class="metric-label">指标记录</p>
                <p class="metric-value">{{ summary.metrics.length }} 项</p>
              </div>
              <div class="min-w-[160px] flex-1">
                <div class="h-2 w-full overflow-hidden rounded-full" :style="{ background: 'var(--color-bg-secondary)' }">
                  <div
                    class="h-full rounded-full"
                    :style="{ width: `${Math.min(100, summary.completion_rate)}%`, background: 'var(--color-primary)' }"
                  />
                </div>
              </div>
            </div>
            <ul v-if="summary.notes.length" class="mt-3 flex flex-col gap-1">
              <li v-for="line in summary.notes" :key="line" class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
                {{ line }}
              </li>
            </ul>
            <ul v-if="summary.metrics.length" class="mt-3 grid gap-2 sm:grid-cols-2">
              <li v-for="metric in summary.metrics" :key="metric.metric_code" class="tile">
                <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ metric.label }}</p>
                <p class="text-[13px] font-medium">
                  最新 {{ metric.latest ?? '-' }} <span class="text-[11px] font-normal">{{ metric.unit }}</span>
                  <span v-if="metric.change !== null" class="ml-2 text-[11px] font-normal" :style="{ color: 'var(--color-text-tertiary)' }">
                    首末 {{ metric.change > 0 ? '+' : '' }}{{ metric.change }}
                  </span>
                </p>
              </li>
            </ul>
            <p class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              完成率只反映执行情况，不代表身体指标改善或恶化
            </p>
          </section>
          <!-- 调整反馈：只在有调整记录时出现 -->
          <section v-if="adjustment" class="glass card-pad">
            <h2 class="card-title">这次调整合适吗</h2>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              调整原因：{{ adjustment.reason || '当时没有填写' }}
            </p>
            <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              处理结果：{{ adjustmentStatusText(adjustment.status) }} · {{ new Date(adjustment.created_at).toLocaleString('zh-CN') }}
            </p>
            <template v-if="!adjustment.feedback">
              <div class="mt-2 flex flex-wrap gap-2">
                <button class="btn btn-ghost !px-3 !py-1 text-[11px]" type="button" :disabled="busy" @click="submitAdjustmentFeedback('更合适了')">更合适了</button>
                <button class="btn btn-ghost !px-3 !py-1 text-[11px]" type="button" :disabled="busy" @click="submitAdjustmentFeedback('差别不大')">差别不大</button>
                <button class="btn btn-ghost !px-3 !py-1 text-[11px]" type="button" :disabled="busy" @click="submitAdjustmentFeedback('还是不合适')">还是不合适</button>
              </div>
              <input v-model="adjustmentNote" class="field mt-2" maxlength="60" placeholder="想补充一句就写在这里，可留空" />
            </template>
            <p v-else class="mt-2 text-[12px]">已记录：{{ adjustment.feedback }}</p>
          </section>
      </div>
    </template>

    <section v-else-if="!loading" class="glass card-pad">
      <EmptyState title="还没有计划" description="先完成一次评估，再按周期生成计划草稿" action="去评估" @action="$router.push('/assessment')" />
    </section>
    <section v-else class="glass card-pad">
      <p class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</p>
    </section>

    <!-- 弹层：新建、调整、改期、重新评估、取消都走同一个壳 -->
    <transition name="fade">
      <div v-if="dialog" class="fixed inset-0 z-50 flex items-center justify-center p-4">
        <div class="absolute inset-0 bg-black/20" @click="closeDialog" />
        <div class="glass-strong relative w-full max-w-[480px] rounded-[16px] p-5">
          <div class="flex items-center justify-between gap-3">
            <h2 class="text-[14px] font-semibold">{{ dialogTitles[dialog] }}</h2>
            <button class="btn btn-ghost !px-2 !py-1" type="button" aria-label="关闭" @click="closeDialog">
              <AppIcon name="close" :size="16" />
            </button>
          </div>

          <div v-if="dialog === 'create'" class="mt-3 flex flex-col gap-3">
            <div>
              <label class="label" for="plan-duration">周期天数</label>
              <div class="flex flex-wrap items-center gap-2">
                <button
                  v-for="option in DURATION_PRESETS"
                  :key="option.days"
                  class="chip chip-btn"
                  :class="{ 'is-selected': duration === option.days }"
                  :aria-pressed="duration === option.days"
                  type="button"
                  @click="duration = option.days"
                >
                  {{ option.label }}
                </button>
                <input
                  id="plan-duration"
                  v-model.number="duration"
                  class="field w-[102px]"
                  type="number"
                  min="7"
                  max="1095"
                  step="7"
                />
              </div>
              <p class="mt-1.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                支持 7 天倍数（如 7/14/21/28 天）或按月、按年定制（最长 3 年 / 1095 天）；超过 1 个月的计划将自动按月翻页打卡
              </p>
            </div>
            <div>
              <label class="label" for="plan-goal">阶段目标</label>
              <input id="plan-goal" v-model="goal" class="field" placeholder="可留空，例如：把入睡时间稳定到 23 点前" />
            </div>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              生成的是待确认草稿，确认后才会按这版执行
            </p>
          </div>

          <div v-else-if="dialog === 'adjust'" class="mt-3 flex flex-col gap-3">
            <div>
              <label class="label" for="plan-adjust">调整原因</label>
              <input id="plan-adjust" v-model="adjustReason" class="field" placeholder="例如：任务太多，想减少到每天两项" />
            </div>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              会基于当前版本生成一份新草稿，原版本在确认前继续生效
            </p>
          </div>

          <div v-else-if="dialog === 'shift'" class="mt-3 flex flex-col gap-3">
            <div>
              <label class="label" for="plan-shift-start">新的开始日期</label>
              <input id="plan-shift-start" v-model="shiftStart" class="field" type="date" :min="today" />
            </div>
            <div>
              <label class="label" for="plan-shift-reason">改期原因</label>
              <input id="plan-shift-reason" v-model="shiftReason" class="field" placeholder="可留空，例如：下周出差，整体推迟三天" />
            </div>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              只平移开始与结束日期，任务内容不变；计划一旦开始或已有打卡就不能整体改期
            </p>
          </div>

          <div v-else-if="dialog === 'reassess'" class="mt-3 flex flex-col gap-3">
            <div>
              <label class="label" for="plan-reassess">重新评估的原因</label>
              <input id="plan-reassess" v-model="reassessReason" class="field" placeholder="例如：一个周期做完了，想看看指标有没有变化" />
            </div>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              平台不会自动发起下一周期，重新评估后可以按新结果生成计划
            </p>
          </div>

          <div v-else-if="dialog === 'cancel'" class="mt-3 flex flex-col gap-3">
            <p class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              取消后计划不再出现在执行列表，已有任务与打卡记录会保留，历史仍可查。这个动作不能撤回。
            </p>
          </div>

          <!-- 删除是不可恢复的，必须把连带的损失写清楚，不能只说「确定删除吗」 -->
          <div v-else-if="dialog === 'delete'" class="mt-3 flex flex-col gap-2">
            <p class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              删除「{{ selected?.title }}」后，它的全部任务与 {{ taskStats.total }} 条打卡记录会一起消失，无法恢复。
            </p>
            <p class="text-[12px]" :style="{ color: 'var(--color-danger)' }">
              这份计划的历史报告与统计也会失去依据。只想停下执行的话，用「暂停」或「取消」更稳妥。
            </p>
          </div>

          <div class="mt-4 flex justify-end gap-2">
            <button class="btn btn-ghost" type="button" @click="closeDialog">先不操作</button>
            <button v-if="dialog === 'create'" class="btn btn-primary" type="button" :disabled="busy" @click="generate">生成计划草稿</button>
            <button v-else-if="dialog === 'adjust'" class="btn btn-primary" type="button" :disabled="busy" @click="adjust">生成调整版本</button>
            <button v-else-if="dialog === 'shift'" class="btn btn-primary" type="button" :disabled="busy" @click="shiftPlan">整体改期</button>
            <button v-else-if="dialog === 'reassess'" class="btn btn-primary" type="button" :disabled="reassessing" @click="reassess">
              {{ reassessing ? '评估中' : '基于当前档案重新评估' }}
            </button>
            <button v-else-if="dialog === 'cancel'" class="btn btn-danger" type="button" :disabled="busy" @click="cancelPlan">确认取消计划</button>
            <button v-else-if="dialog === 'delete'" class="btn btn-danger" type="button" :disabled="busy" @click="deletePlan">确认删除</button>
          </div>
        </div>
      </div>
    </transition>
  </div>
</template>

<style scoped>
.plan-tab {
  border-color: var(--color-border);
  background: transparent;
  transition:
    background 140ms ease,
    border-color 140ms ease;
}

.plan-tab:hover {
  background: var(--color-surface-active);
}

.plan-tab.is-active {
  border-color: var(--color-primary);
  background: color-mix(in srgb, var(--color-primary) 6%, transparent);
}

.plan-day {
  transition:
    background 140ms ease,
    box-shadow 140ms ease;
}

.plan-day.is-picked {
  box-shadow: 0 0 0 2px var(--color-primary);
}

.pending-banner {
  border-color: color-mix(in srgb, var(--color-primary) 26%, transparent);
}

.more-item {
  display: flex;
  width: 100%;
  align-items: center;
  border-radius: 10px;
  padding: 8px 10px;
  font-size: 12px;
  text-align: left;
}

.more-item:hover {
  background: var(--color-surface-active);
}

/* 删除不可恢复，比同菜单里的改状态操作更显眼一档 */
.more-item.is-danger {
  color: var(--color-danger);
}

.more-item.is-danger:hover {
  background: color-mix(in srgb, var(--color-danger) 10%, transparent);
}
</style>
