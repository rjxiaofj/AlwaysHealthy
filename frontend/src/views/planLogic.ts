import type { Plan, Task } from '@/api/types'

const DAY_MS = 86400000
const SHIFTABLE_STATUSES = ['active', 'pending_review']
const CHECKED_STATUSES = ['completed', 'partial', 'skipped']

export interface TaskGroup {
  date: string
  tasks: Task[]
}

export interface TaskDraft {
  scheduled_date: string
  scheduled_time: string
  reminder_enabled: boolean
}

export interface TaskPatch {
  body: Record<string, unknown>
  changed: boolean
}

export function groupTasksByDate(tasks: Task[]): TaskGroup[] {
  const map = new Map<string, Task[]>()
  tasks.forEach((task) => {
    const list = map.get(task.scheduled_date) || []
    list.push(task)
    map.set(task.scheduled_date, list)
  })
  return Array.from(map.entries())
    .sort((left, right) => left[0].localeCompare(right[0]))
    .map(([date, rows]) => ({ date, tasks: rows }))
}

/** 任务分类的中文名与图标色，计划卡上给每个任务一个可识别的分类标签。 */
export const CATEGORY_LABELS: Record<string, string> = {
  monitoring: '监测',
  diet: '饮食',
  meal: '三餐',
  sleep: '睡眠',
  mental: '心理',
  exercise: '运动',
  lifestyle: '生活方式',
}

export function categoryLabel(category: string | null): string {
  if (!category) return '任务'
  return CATEGORY_LABELS[category] || category
}

export interface PlanOverview {
  /** 计划覆盖的维度（去重、保序） */
  dimensions: string[]
  /** 任务去重后的「事项清单」（同一标题只算一次），让人一眼知道这份计划要做什么 */
  taskKinds: { title: string; category: string; frequency: string | null; description: string | null }[]
  /** 按分类计数，用来说明计划的构成 */
  byCategory: { category: string; label: string; count: number }[]
}

/**
 * 从任务列表汇总出「这份计划大概长什么样」：覆盖哪些维度、有几种任务、各分类各几项。
 * 只做统计展示，不改任何任务内容；同类任务（同一标题）只算一种，避免 14 天重复任务把清单撑爆。
 */
export function buildPlanOverview(tasks: Task[]): PlanOverview {
  const kinds = new Map<string, PlanOverview['taskKinds'][number]>()
  const categoryCount = new Map<string, number>()
  for (const task of tasks) {
    if (!kinds.has(task.title)) {
      kinds.set(task.title, {
        title: task.title,
        category: task.category,
        frequency: task.frequency,
        description: task.description,
      })
    }
    categoryCount.set(task.category, (categoryCount.get(task.category) || 0) + 1)
  }
  return {
    dimensions: [],
    taskKinds: Array.from(kinds.values()),
    byCategory: Array.from(categoryCount.entries()).map(([category, count]) => ({
      category,
      label: categoryLabel(category),
      count,
    })),
  }
}

// 两端都按本地零点取时间戳，跨月跨年靠 Math.round 吸收夏令时造成的整点偏移
export function daysUntil(endDate: string, today: string): number {
  const end = new Date(`${endDate}T00:00:00`).getTime()
  const now = new Date(`${today}T00:00:00`).getTime()
  return Math.round((end - now) / DAY_MS)
}

// 后端按版本统计打卡，前端只能按当前版本任务的打卡状态粗判，最终拦截以接口为准
export function canShiftPlan(plan: Plan | null, today: string): boolean {
  if (!plan) return false
  if (!SHIFTABLE_STATUSES.includes(plan.status)) return false
  if (plan.start_date < today) return false
  return !plan.tasks.some((task) => CHECKED_STATUSES.includes(task.checkin_status || ''))
}

// 周期结束或只剩两天时才给重新评估入口，平台不自动发起下一周期
export function canReassessPlan(plan: Plan | null, daysLeft: number): boolean {
  if (!plan) return false
  if (plan.status === 'completed') return true
  return plan.status === 'active' && daysLeft <= 2
}

// 打卡允许 active 与 completed：计划到期后状态会被后端收成 completed，
// 但周期内漏掉的那几天仍要能补。补打的日期由任务本身决定，不会打到未来
export function canCheckinPlan(plan: Plan | null): boolean {
  return plan?.status === 'active' || plan?.status === 'completed'
}

// 任务日期还没到（严格晚于今天）时不能打卡，也不该显示可点按钮。
// 拿今天和任务日期都按本地零点比，避开时区导致的「同一天却判成未来」。
export function isFutureTask(scheduledDate: string, today: string): boolean {
  return scheduledDate > today
}

// 补打卡：任务排在过去、且还没有任何打卡记录。
// 这类任务要单独标出来，不然用户看不出「昨天漏了还能补」
export function isBackfillTask(scheduledDate: string, today: string, checkinStatus: string | null): boolean {
  return scheduledDate < today && !checkinStatus
}

export function canCancelPlan(plan: Plan | null): boolean {
  return ['active', 'pending_review'].includes(plan?.status || '')
}

// 待确认版本配 active 计划说明这是调整草稿，否掉只作废这一版，不动计划本身
export function isAdjustmentPending(plan: Plan | null): boolean {
  if (!plan?.pending_version) return false
  return plan.status === 'active'
}

// 时间可以清空：没有时间表示任意时间。清空要发 null，缺字段才是「不改」，
// 所以这里不能沿用「值非空才算改」的写法，否则用户点掉时间后请求里根本没有这个字段
export function buildTaskPatch(task: Task, draft: TaskDraft): TaskPatch {
  const body: Record<string, unknown> = {}
  if (draft.scheduled_date !== task.scheduled_date) body.scheduled_date = draft.scheduled_date
  const nextTime = draft.scheduled_time.trim()
  if (nextTime !== (task.scheduled_time || '')) body.scheduled_time = nextTime || null
  if (draft.reminder_enabled !== task.reminder_enabled) body.reminder_enabled = draft.reminder_enabled
  return { body, changed: Object.keys(body).length > 0 }
}

// 口味标签的展示类名。辣度用暖色递进，非辣味统一中性色，
// 避免整张任务卡被染成五颜六色，也不让颜色成为唯一区分手段（标签本身有文字）
export function tasteClass(taste?: string | null): string {
  switch (taste) {
    case '微辣':
      return 'taste-tag taste-mild'
    case '中辣':
    case '麻香':
      return 'taste-tag taste-medium'
    case '重辣':
      return 'taste-tag taste-hot'
    case '清淡':
      return 'taste-tag taste-plain'
    case '酸甜':
      return 'taste-tag taste-other taste-sweet'
    case '咸鲜':
      return 'taste-tag taste-other taste-savory'
    default:
      return ''
  }
}

// 快捷反馈的文案。用日常说法而不是「偏咸」「油腻」这类评价词，
// 用户判断的是「我吃起来觉得怎样」，不是给别人打分
export const TASTE_VERDICTS: { value: string; label: string }[] = [
  { value: 'good', label: '好吃' },
  { value: 'salty', label: '太咸' },
  { value: 'bland', label: '太淡' },
  { value: 'greasy', label: '太油' },
  { value: 'never_again', label: '不想再吃' },
]

// 只有已完成的三餐任务才允许评价口味：没吃之前不提前开放评价入口
export function canTasteFeedback(task: { category?: string; checkin_status?: string | null } | null): boolean {
  return task?.category === 'meal' && task?.checkin_status === 'completed'
}

// 首页「今日任务」只该看真正生效中的计划。
// 计划列表里还有待确认与草稿，退而取第一条会把「用户还没确认的计划」
// 当成当前计划，首页就显示出一堆他其实还没开始做的任务。
// 找不到生效计划时必须返回 null，让空状态露出来
export function pickActivePlan<T extends { status: string }>(plans: T[]): T | null {
  return plans.find((item) => item.status === 'active') || null
}
