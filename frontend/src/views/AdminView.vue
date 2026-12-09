<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { adminApi } from '@/api'
import { tokens } from '@/api/client'
import type {
  AccountRole,
  AdminAnalytics,
  AdminAuditFilterOptions,
  AdminTrendSeries,
  AdminUser,
  AgentStatus,
  AgentModelConfig,
  AuditLog,
  IncidentOverview,
  ModelCard,
  RuntimeConfig,
  SecurityIncident,
} from '@/api/types'
import AdminBarChart from '@/components/AdminBarChart.vue'
import AdminKnowledgePanel from '@/components/AdminKnowledgePanel.vue'
import AdminRunQualityBars from '@/components/AdminRunQualityBars.vue'
import AdminTrendChart from '@/components/AdminTrendChart.vue'
import AppIcon from '@/components/AppIcon.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { downloadBlob } from '@/utils/download'

const toast = useToastStore()
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

type MenuKey = 'overview' | 'accounts' | 'knowledge' | 'audit' | 'incidents' | 'runtime'

// 侧边栏在 AdminLayout，这里只按路由决定画哪块内容：
// 一个组件对应 6 个路由，URL 换一下就切面板，刷新和直达链接都能用
const active = computed<MenuKey>(() => (route.meta.panel as MenuKey) ?? 'overview')

const loading = ref(true)
const busyId = ref('')

// ---------------------------------------------------------------- 总览
const analytics = ref<AdminAnalytics | null>(null)
const analyticsFailed = ref(false)
const analyticsDays = ref(7)

// ---------------------------------------------------------------- 账号
const users = ref<AdminUser[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const keyword = ref('')
const roleFilter = ref('')
const statusFilter = ref('')
// 密钥框默认遮挡，点小眼睛才切明文
const keyVisible = ref(false)
const usersFailed = ref(false)
const selfId = computed(() => auth.user?.id ?? null)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))

// ---------------------------------------------------------------- 审计
const audits = ref<AuditLog[]>([])
const auditTotal = ref(0)
const auditPage = ref(1)
const auditFailed = ref(false)
const auditLoading = ref(false)
const auditFilters = ref<AdminAuditFilterOptions>({ categories: [], actors: [] })
const auditCategory = ref('')
const auditResult = ref('')
const auditActor = ref('')
const auditRange = ref<'all' | '7' | '30'>('30')
const auditKeyword = ref('')
const expandedAudit = ref('')
const auditPageCount = computed(() => Math.max(1, Math.ceil(auditTotal.value / pageSize)))

// ---------------------------------------------------------------- 安全事件
const incidentOverview = ref<IncidentOverview | null>(null)
const incidentOverviewFailed = ref(false)
const incidents = ref<SecurityIncident[]>([])
const incidentStatus = ref('')
const incidentSeverity = ref('')
const incidentsFailed = ref(false)

// ---------------------------------------------------------------- 运行时
const runtime = ref<RuntimeConfig | null>(null)
// 模型卡片：每张含模型名 / 端点 / 检索通道，点卡片切换当前激活模型
const models = ref<ModelCard[]>([])
const activeModelId = ref('')
const modelForm = ref<Partial<ModelCard> & { api_key?: string }>({})
const modelFormVisible = ref(false)
const editingModelId = ref('')
const agents = ref<AgentStatus[]>([])
// 当前正在编辑端点配置的 Agent 名（空串表示没展开任何配置表单）
const editingAgent = ref('')
const agentForm = ref<AgentModelConfig>({})
const knowledge = ref<{ chunks: number; sources: number; synced_at: string | null }>({
  chunks: 0,
  sources: 0,
  synced_at: null,
})
const runtimeFailed = ref(false)

const PANEL_TITLES: Record<MenuKey, string> = {
  overview: '管理员总览',
  accounts: '账号与角色',
  knowledge: '知识库',
  audit: '审计日志',
  incidents: '安全事件',
  runtime: '模型与 Agent',
}

const panelTitle = computed(() => PANEL_TITLES[active.value])

function msg(reason: unknown): string {
  return reason instanceof Error ? reason.message : '读取管理信息失败'
}

// ---------------------------------------------------------------- 总览组装

// 四条线直接来自后端，颜色也由后端给（CSS 变量），深浅主题自动跟随
const trendSeries = computed(() =>
  (analytics.value?.trend ?? []).map((item) => ({
    name: item.label,
    color: item.color,
    points: item.points,
  })),
)

// 每条线一行摘要：总量、日均、峰值、环比。环比为 null 表示上一周期没有数据，不写 0%
const trendSummary = computed(() =>
  (analytics.value?.trend ?? []).map((item: AdminTrendSeries) => ({
    key: item.key,
    label: item.label,
    color: item.color,
    total: item.total,
    average: item.average,
    peak: item.peak,
    change: item.change_rate,
  })),
)

function changeText(value: number | null): string {
  if (value === null) return '无同期数据'
  const percent = Math.round(value * 1000) / 10
  return `${percent > 0 ? '+' : ''}${percent}%`
}

function changeTone(value: number | null): string {
  if (value === null || value === 0) return 'var(--color-text-tertiary)'
  return value > 0 ? 'var(--color-danger)' : 'var(--color-success)'
}

const successRatePercent = computed(() =>
  Math.round((analytics.value?.run_quality.success_rate ?? 0) * 100),
)

const avgDurationText = computed(() => {
  const value = analytics.value?.run_quality.avg_duration_seconds
  if (value === null || value === undefined) return '—'
  return value >= 60 ? `${(value / 60).toFixed(1)} 分钟` : `${value} 秒`
})

const accountStats = computed(() => {
  const data = analytics.value?.account
  if (!data) return []
  return [
    { label: '账号总数', value: data.total },
    { label: '启用', value: data.active },
    { label: '停用', value: data.disabled },
    { label: '管理员', value: data.admins },
  ]
})

async function loadOverview() {
  analyticsFailed.value = false
  try {
    analytics.value = await adminApi.analytics(analyticsDays.value)
  } catch (error) {
    analyticsFailed.value = true
    toast.error(msg(error))
  }
}

function pickRange(days: 7 | 14 | 30) {
  if (analyticsDays.value === days) return
  analyticsDays.value = days
  void loadOverview()
}

// ---------------------------------------------------------------- 账号

async function loadAccounts() {
  usersFailed.value = false
  try {
    const result = await adminApi.users(page.value, pageSize, {
      keyword: keyword.value || undefined,
      role: roleFilter.value || undefined,
      status: statusFilter.value || undefined,
    })
    users.value = result.items
    total.value = result.total
  } catch (error) {
    usersFailed.value = true
    toast.error(msg(error))
  }
}

function applyAccountFilters() {
  page.value = 1
  void loadAccounts()
}

function goPage(next: number) {
  if (next < 1 || next > pageCount.value || next === page.value) return
  page.value = next
  void loadAccounts()
}

async function changeRole(item: AdminUser) {
  const next: AccountRole = item.role === 'admin' ? 'user' : 'admin'
  if (!window.confirm(`确认把 ${item.username} 改为${next === 'admin' ? '管理员' : '普通用户'}？`)) return
  busyId.value = item.id
  try {
    const updated = await adminApi.setRole(item.id, next)
    users.value = users.value.map((row) => (row.id === item.id ? updated : row))
    toast.success(next === 'admin' ? `${item.username} 已设为管理员` : `${item.username} 已取消管理员`)
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

async function toggleStatus(item: AdminUser) {
  const next = item.status === 'active' ? 'disabled' : 'active'
  busyId.value = item.id
  try {
    const updated = await adminApi.setStatus(item.id, next)
    users.value = users.value.map((row) => (row.id === item.id ? updated : row))
    toast.success(`${item.username} 已${next === 'active' ? '启用' : '停用'}`)
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

async function removeUser(item: AdminUser) {
  const confirmName = window.prompt(`删除账号「${item.username}」及其全部数据，不可恢复。请输入用户名确认：`)
  if (confirmName === null) return
  if (confirmName !== item.username) {
    toast.error('用户名不匹配，未删除')
    return
  }
  busyId.value = item.id
  try {
    await adminApi.deleteUser(item.id, confirmName)
    users.value = users.value.filter((row) => row.id !== item.id)
    total.value -= 1
    toast.success(`${item.username} 已删除`)
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

// ---------------------------------------------------------------- 审计

function auditDateRange(): { date_from?: string; date_to?: string } {
  if (auditRange.value === 'all') return {}
  const days = Number(auditRange.value)
  const end = new Date()
  const start = new Date()
  start.setDate(end.getDate() - days + 1)
  const iso = (value: Date) =>
    `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`
  return { date_from: iso(start), date_to: iso(end) }
}

function auditQuery() {
  return {
    // 动作代号输入框之前只绑了值没进查询，点「筛选」等于白点，导出也跟着少这一条
    action: auditKeyword.value.trim() || undefined,
    category: auditCategory.value || undefined,
    result: auditResult.value && auditResult.value !== 'abnormal' ? auditResult.value : undefined,
    abnormal_only: auditResult.value === 'abnormal' || undefined,
    actor_user_id: auditActor.value || undefined,
    ...auditDateRange(),
  }
}

// 有没有填筛选项决定「重置」按钮亮不亮，也决定计数行要不要提示「已筛选」
const auditFiltered = computed(
  () =>
    !!auditKeyword.value.trim() ||
    !!auditCategory.value ||
    !!auditResult.value ||
    !!auditActor.value ||
    auditRange.value !== 'all',
)

function resetAuditFilters() {
  auditKeyword.value = ''
  auditCategory.value = ''
  auditResult.value = ''
  auditActor.value = ''
  auditRange.value = 'all'
  applyAuditFilters()
}

async function loadAuditFilters() {
  if (auditFilters.value.categories.length) return
  try {
    auditFilters.value = await adminApi.auditFilters()
  } catch {
    // 筛选项读失败不挡住列表本身，分类下拉会只剩「全部分类」
  }
}

async function loadAudits() {
  auditLoading.value = true
  auditFailed.value = false
  try {
    await loadAuditFilters()
    const result = await adminApi.audits(auditPage.value, pageSize, auditQuery())
    audits.value = result.items
    auditTotal.value = result.total
  } catch (error) {
    auditFailed.value = true
    toast.error(msg(error))
  } finally {
    auditLoading.value = false
  }
}

function applyAuditFilters() {
  auditPage.value = 1
  void loadAudits()
}

function goAuditPage(next: number) {
  if (next < 1 || next > auditPageCount.value || next === auditPage.value) return
  auditPage.value = next
  void loadAudits()
}

function toggleAuditDetail(id: string) {
  expandedAudit.value = expandedAudit.value === id ? '' : id
}

async function copyRequestId(value: string | null) {
  if (!value) return
  try {
    await navigator.clipboard.writeText(value)
    toast.success('请求编号已复制')
  } catch {
    toast.error('浏览器不允许复制，请手动选中')
  }
}

async function exportAudits() {
  try {
    const response = await fetch(adminApi.auditExportUrl(auditQuery()), {
      headers: { Authorization: `Bearer ${tokens.access}` },
    })
    if (!response.ok) throw new Error('导出失败')
    downloadBlob(await response.blob(), 'audit-logs.csv')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '导出失败')
  }
}

// 结果徽标配色：成功用主色，失败/拒绝用危险色，忽略用灰
function auditResultTone(result: string): string {
  if (result === 'success') return 'chip-active'
  if (result === 'fail' || result === 'denied') return 'audit-fail'
  return 'chip-muted'
}

const auditResultLabels: Record<string, string> = {
  success: '成功',
  fail: '失败',
  denied: '拒绝',
  ignored: '已忽略',
}

function auditResultText(row: { result: string; result_label?: string }): string {
  return row.result_label || auditResultLabels[row.result] || row.result
}

// ---------------------------------------------------------------- 安全事件

const incidentTrendSeries = computed(() => {
  const data = incidentOverview.value
  if (!data) return []
  return [{ name: '新增事件', color: 'var(--color-danger)', points: data.occurred_trend }]
})

const resolutionPercent = computed(() => {
  const rate = incidentOverview.value?.resolution_rate ?? 0
  return Math.round(rate * 100)
})

async function loadIncidents() {
  incidentOverviewFailed.value = false
  incidentsFailed.value = false
  const [overviewResult, listResult] = await Promise.allSettled([
    adminApi.incidentOverview(),
    adminApi.incidents(20, incidentStatus.value || undefined, incidentSeverity.value || undefined),
  ])
  if (overviewResult.status === 'fulfilled') incidentOverview.value = overviewResult.value
  else {
    incidentOverviewFailed.value = true
    toast.error(msg(overviewResult.reason))
  }
  if (listResult.status === 'fulfilled') incidents.value = listResult.value
  else {
    incidentsFailed.value = true
    toast.error(msg(listResult.reason))
  }
}

async function resolve(item: SecurityIncident) {
  busyId.value = item.id
  try {
    const updated = await adminApi.resolveIncident(item.id)
    incidents.value = incidents.value.map((row) => (row.id === item.id ? updated : row))
    toast.success('事件已处置')
    // 处置后处置率与未处置数会变，补拉一次概况，避免图还是旧的
    await loadIncidents()
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

// ---------------------------------------------------------------- 运行时

async function loadRuntime() {
  runtimeFailed.value = false
  const results = await Promise.allSettled([
    adminApi.runtime(),
    adminApi.agents(),
    adminApi.knowledge(),
  ])
  const [rt, ag, kn] = results
  if (rt.status === 'fulfilled') {
    runtime.value = rt.value
    models.value = rt.value.models ?? []
    activeModelId.value = rt.value.active_model_id ?? ''
  } else {
    runtimeFailed.value = true
    toast.error(msg(rt.reason))
  }
  if (ag.status === 'fulfilled') agents.value = ag.value
  if (kn.status === 'fulfilled') knowledge.value = kn.value
}

async function openModelForm() {
  editingModelId.value = ''
  modelForm.value = { embedding_backend: 'keyword', temperature: '0.3', timeout: '45' }
  modelFormVisible.value = true
}

function editModel(item: ModelCard) {
  editingModelId.value = item.id
  // 回填原始密钥供核对，文件本身不进版本库
  modelForm.value = { ...item, api_key: item.api_key ?? '' }
  modelFormVisible.value = true
}

function closeModelForm() {
  modelFormVisible.value = false
  editingModelId.value = ''
  modelForm.value = {}
}

async function saveModel() {
  const payload: Partial<ModelCard> & { model: string; api_key?: string } = {
    model: modelForm.value.model ?? '',
  }
  if (!payload.model.trim()) {
    toast.error('模型名不能为空')
    return
  }
  for (const field of ['label', 'base_url', 'embedding_backend', 'temperature', 'timeout'] as const) {
    const value = modelForm.value[field]
    if (value !== undefined && value !== '') payload[field] = value
  }
  // 密钥与当前值一致就不提交，避免把原密钥重复写一遍
  const current = models.value.find((item) => item.id === editingModelId.value)
  if (modelForm.value.api_key && modelForm.value.api_key !== current?.api_key) {
    payload.api_key = modelForm.value.api_key
  }
  try {
    if (editingModelId.value) {
      await adminApi.updateModel(editingModelId.value, payload)
      toast.success('模型已更新')
    } else {
      await adminApi.createModel(payload)
      toast.success('模型已添加')
    }
    closeModelForm()
    await loadRuntime()
  } catch (error) {
    toast.error(msg(error))
  }
}

async function removeModel(item: ModelCard) {
  if (!window.confirm(`删除模型「${item.label}」？`)) return
  try {
    await adminApi.deleteModel(item.id)
    toast.success('模型已删除')
    await loadRuntime()
  } catch (error) {
    toast.error(msg(error))
  }
}

async function activateModel(item: ModelCard) {
  if (item.id === activeModelId.value) return
  try {
    await adminApi.activateModel(item.id)
    activeModelId.value = item.id
    toast.success(`已切换到 ${item.label}`)
    await loadRuntime()
  } catch (error) {
    toast.error(msg(error))
  }
}

function agentOverrideCount(item: AgentStatus): number {
  return Object.values(item.model_config ?? {}).filter((v) => v !== undefined && v !== '').length
}

function toggleAgentConfig(item: AgentStatus) {
  if (editingAgent.value === item.name) {
    closeAgentConfig()
    return
  }
  editingAgent.value = item.name
  agentForm.value = { ...(item.model_config ?? {}) }
}

function closeAgentConfig() {
  editingAgent.value = ''
  agentForm.value = {}
}

async function saveAgentConfig(name: string) {
  // 只把填了的字段发出去；留空的字段后端视为「继承全局」
  const payload: AgentModelConfig = {}
  const keys: (keyof AgentModelConfig)[] = ['base_url', 'model', 'api_key', 'temperature', 'timeout']
  for (const key of keys) {
    const value = (agentForm.value[key] ?? '').trim()
    if (value) payload[key] = value
  }
  try {
    await adminApi.setAgentConfig(name, payload)
    toast.success('Agent 配置已更新')
    closeAgentConfig()
    await loadRuntime()
  } catch (error) {
    toast.error(msg(error))
  }
}

// ---------------------------------------------------------------- 加载与切换

async function loadActive() {
  loading.value = true
  try {
    if (active.value === 'overview') await loadOverview()
    else if (active.value === 'accounts') await loadAccounts()
    else if (active.value === 'audit') await loadAudits()
    else if (active.value === 'incidents') await loadIncidents()
    else if (active.value === 'runtime') await loadRuntime()
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  // 知识库面板自己拉数据，不跟着总览那几路聚合请求一起跑
  if (active.value === 'knowledge') {
    loading.value = false
    return
  }
  void loadActive()
})

// 六个面板共用同一个组件，路由切换不会重新挂载，onMounted 只跑一次。
// 从知识库切回其它面板时补一次拉取，否则会停在上一次的旧数据或者空白
watch(active, (next, prev) => {
  if (next === 'knowledge') {
    loading.value = false
    return
  }
  if (prev === 'knowledge' || next !== prev) void loadActive()
})

function formatTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

function formatClock(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleTimeString('zh-CN', { hour12: false })
}

function formatDay(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('zh-CN')
}

function severityClass(value: string | null): string {
  if (value === 'high' || value === 'critical') return 'level-high'
  if (value === 'medium' || value === 'warning') return 'level-mid'
  if (value === 'low') return 'level-low'
  return 'level-unknown'
}

function goAudit() {
  router.push('/admin/audit')
}
</script>

<template>
  <div class="flex min-w-0 flex-col gap-4">
    <div class="flex min-w-0 flex-1 flex-col gap-4">
      <div class="page-head">
        <h1 class="page-title">{{ panelTitle }}</h1>
        <button
          v-if="active !== 'knowledge'"
          class="btn btn-ghost"
          type="button"
          :disabled="loading"
          @click="loadActive"
        >
          刷新
        </button>
      </div>

      <div v-if="loading && active !== 'knowledge'" class="glass card-pad text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</div>

      <!-- 知识库 -->
      <AdminKnowledgePanel v-else-if="active === 'knowledge'" />

      <!-- 总览：趋势为主视图，下半区运行质量与最近操作两列，账号只留一条窄块 -->
      <template v-else-if="active === 'overview'">
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 class="card-title">平台运行趋势</h2>
              <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                登录、注册与咨询运行的每日次数。点图例可以临时隐藏某条线，看量级小的那条。
              </p>
            </div>
            <div class="flex items-center gap-1">
              <button
                v-for="option in ([7, 14, 30] as const)"
                :key="option"
                class="chip chip-btn"
                :class="{ 'is-selected': analyticsDays === option }"
                :aria-pressed="analyticsDays === option"
                @click="pickRange(option)"
              >
                近 {{ option }} 天
              </button>
            </div>
          </div>

          <template v-if="analytics">
            <div class="mt-5">
              <AdminTrendChart :series="trendSeries" />
            </div>
            <div class="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <div v-for="item in trendSummary" :key="item.key" class="tile tile-card">
                <div class="flex items-center gap-2">
                  <span class="h-2 w-2 rounded-full" :style="{ background: item.color }" />
                  <span class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">{{ item.label }}</span>
                </div>
                <div class="mt-2 flex items-end gap-2">
                  <span class="metric-value">{{ item.total }}</span>
                  <span class="pb-1 text-[11px]" :style="{ color: changeTone(item.change) }">
                    {{ changeText(item.change) }}
                  </span>
                </div>
                <div class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  日均 {{ item.average }} · 峰值 {{ item.peak.count }}（{{ item.peak.date }}）
                </div>
              </div>
            </div>
          </template>
          <EmptyState
            v-else
            :title="analyticsFailed ? '总览读取失败' : '暂无数据'"
            :description="analyticsFailed ? '请稍后点「刷新」重试' : ''"
          />
        </section>

        <div v-if="analytics" class="grid gap-4 lg:grid-cols-2">
          <section class="glass card-pad">
            <h2 class="card-title">运行质量</h2>
            <div class="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div class="tile tile-card">
                <div class="metric-label">运行总次数</div>
                <div class="metric-value mt-1">{{ analytics.run_quality.total }}</div>
              </div>
              <div class="tile tile-card">
                <div class="metric-label">成功率</div>
                <div class="metric-value mt-1">{{ successRatePercent }}%</div>
              </div>
              <div class="tile tile-card">
                <div class="metric-label">失败次数</div>
                <div
                  class="metric-value mt-1"
                  :style="{ color: analytics.run_quality.failed ? 'var(--color-danger)' : undefined }"
                >
                  {{ analytics.run_quality.failed }}
                </div>
              </div>
              <div class="tile tile-card">
                <div class="metric-label">平均耗时</div>
                <div class="metric-value mt-1 text-[20px]">{{ avgDurationText }}</div>
              </div>
            </div>
            <div class="mt-4">
              <AdminRunQualityBars :days="analytics.run_quality.by_day" />
            </div>
          </section>

          <section class="glass card-pad">
            <div class="flex items-center justify-between">
              <h2 class="card-title">最近操作</h2>
              <button class="text-[12px]" type="button" :style="{ color: 'var(--color-text-secondary)' }" @click="goAudit">
                查看全部
              </button>
            </div>
            <div v-if="analytics.recent_actions.length" class="mt-3 flex flex-col">
              <button
                v-for="item in analytics.recent_actions"
                :key="item.id"
                type="button"
                class="flex items-center gap-3 border-b py-2 text-left last:border-b-0"
                :style="{ borderColor: 'var(--color-border-subtle)' }"
                @click="goAudit"
              >
                <span class="w-[86px] shrink-0 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ formatClock(item.created_at) }}
                </span>
                <span class="min-w-0 flex-1 truncate text-[12px]">{{ item.action_label }}</span>
                <span class="shrink-0 text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
                  {{ item.actor_username || '系统' }}
                </span>
                <span class="chip shrink-0" :class="auditResultTone(item.result)">{{ auditResultText(item) }}</span>
              </button>
            </div>
            <EmptyState v-else title="还没有管理操作" description="角色变更、事件处置、配置修改会记在这里" />
          </section>
        </div>

        <section v-if="analytics" class="glass card-pad-sm">
          <div class="flex flex-wrap items-center gap-x-8 gap-y-2 px-1">
            <span class="text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">账号</span>
            <div v-for="item in accountStats" :key="item.label" class="flex items-baseline gap-2">
              <span class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">{{ item.label }}</span>
              <span class="text-[14px] font-semibold tabular-nums">{{ item.value }}</span>
            </div>
            <RouterLink to="/admin/accounts" class="ml-auto text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              管理账号
            </RouterLink>
          </div>
        </section>
      </template>

      <!-- 账号 -->
      <template v-else-if="active === 'accounts'">
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">账号与角色</h2>
            <span class="chip">共 {{ total }} 个账号</span>
          </div>
          <div class="mt-3 flex flex-wrap gap-2">
            <input v-model="keyword" class="field w-auto" placeholder="用户名" @keyup.enter="applyAccountFilters" />
            <select v-model="roleFilter" class="field w-auto" @change="applyAccountFilters">
              <option value="">全部角色</option>
              <option value="user">普通用户</option>
              <option value="admin">管理员</option>
            </select>
            <select v-model="statusFilter" class="field w-auto" @change="applyAccountFilters">
              <option value="">全部状态</option>
              <option value="active">启用</option>
              <option value="disabled">停用</option>
            </select>
            <button class="btn btn-ghost" type="button" @click="applyAccountFilters">筛选</button>
          </div>
          <div v-if="users.length" class="mt-3 flex flex-col gap-2">
            <article
              v-for="item in users"
              :key="item.id"
              class="tile tile-card flex flex-wrap items-center gap-2"
            >
              <span class="text-[13px] font-medium">{{ item.username }}</span>
              <span class="chip">{{ item.role === 'admin' ? '管理员' : '普通用户' }}</span>
              <span class="chip" :class="item.status === 'disabled' ? 'chip-muted' : 'chip-active'">
                {{ item.status === 'active' ? '启用' : '停用' }}
              </span>
              <span v-if="item.id === selfId" class="chip">当前账号</span>
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ formatTime(item.created_at) }}
              </span>
              <div class="ml-auto flex gap-2">
                <button
                  class="btn btn-ghost"
                  type="button"
                  :disabled="item.id === selfId || busyId === item.id"
                  @click="changeRole(item)"
                >
                  {{ item.role === 'admin' ? '取消管理员' : '设为管理员' }}
                </button>
                <button
                  class="btn btn-ghost"
                  type="button"
                  :disabled="item.id === selfId || busyId === item.id"
                  @click="toggleStatus(item)"
                >
                  {{ item.status === 'active' ? '停用' : '启用' }}
                </button>
                <button
                  class="btn btn-ghost"
                  type="button"
                  :disabled="item.id === selfId || busyId === item.id"
                  @click="removeUser(item)"
                >
                  删除
                </button>
              </div>
            </article>
            <div v-if="pageCount > 1" class="mt-2 flex items-center justify-end gap-2">
              <span class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">第 {{ page }} / {{ pageCount }} 页</span>
              <button class="btn btn-ghost" type="button" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
              <button class="btn btn-ghost" type="button" :disabled="page >= pageCount" @click="goPage(page + 1)">下一页</button>
            </div>
          </div>
          <EmptyState
            v-else
            :title="usersFailed ? '账号列表读取失败' : '暂无账号'"
            :description="usersFailed ? '请稍后点「刷新」重试' : '注册后的账号会显示在这里'"
          />
        </section>
      </template>

      <!-- 审计：只审计管理员的管理动作。筛选行 + 计数行 + 密集明细表，行点开看请求编号 -->
      <template v-else-if="active === 'audit'">
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 class="card-title">管理员操作审计</h2>
              <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                只记录管理员对账号、事件、模型与知识库的改动。登录类审计不在这张表里。
              </p>
            </div>
            <button class="btn btn-ghost" type="button" @click="exportAudits">导出 CSV</button>
          </div>

          <div class="mt-3 flex flex-wrap items-center gap-2">
            <select v-model="auditRange" class="field w-auto" aria-label="时间范围" @change="applyAuditFilters">
              <option value="7">近 7 天</option>
              <option value="30">近 30 天</option>
              <option value="all">全部时间</option>
            </select>
            <select v-model="auditCategory" class="field w-auto" aria-label="分类" @change="applyAuditFilters">
              <option value="">全部分类</option>
              <option v-for="item in auditFilters.categories" :key="item.key" :value="item.key">
                {{ item.label }}
              </option>
            </select>
            <select v-model="auditResult" class="field w-auto" aria-label="结果" @change="applyAuditFilters">
              <option value="">全部结果</option>
              <option value="success">成功</option>
              <option value="abnormal">只看异常</option>
            </select>
            <select v-model="auditActor" class="field w-auto" aria-label="操作者" @change="applyAuditFilters">
              <option value="">全部操作者</option>
              <option v-for="item in auditFilters.actors" :key="item.id" :value="item.id">{{ item.username }}</option>
            </select>
            <input
              v-model="auditKeyword"
              class="field w-auto min-w-[190px]"
              aria-label="动作代号"
              placeholder="动作代号（如 delete_user）"
              @keyup.enter="applyAuditFilters"
            />
            <button class="btn btn-primary" type="button" @click="applyAuditFilters">筛选</button>
            <button class="btn btn-ghost" type="button" :disabled="!auditFiltered" @click="resetAuditFilters">
              重置
            </button>
          </div>

          <div class="mt-3 flex flex-wrap items-center justify-between gap-2 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
            <span>
              共 {{ auditTotal }} 条
              <span v-if="auditLoading" class="ml-1" :style="{ color: 'var(--color-text-tertiary)' }">读取中</span>
            </span>
            <span v-if="auditFiltered" class="chip chip-muted">已按条件筛选</span>
          </div>

          <div v-if="audits.length" class="mt-2 overflow-x-auto">
            <table class="audit-table w-full min-w-[760px] border-collapse text-[12px]">
              <thead>
                <tr :style="{ color: 'var(--color-text-tertiary)' }">
                  <th class="border-b px-2 py-2 text-left font-normal" :style="{ borderColor: 'var(--color-border)' }">时间</th>
                  <th class="border-b px-2 py-2 text-left font-normal" :style="{ borderColor: 'var(--color-border)' }">分类</th>
                  <th class="border-b px-2 py-2 text-left font-normal" :style="{ borderColor: 'var(--color-border)' }">操作</th>
                  <th class="border-b px-2 py-2 text-left font-normal" :style="{ borderColor: 'var(--color-border)' }">结果</th>
                  <th class="border-b px-2 py-2 text-left font-normal" :style="{ borderColor: 'var(--color-border)' }">操作者</th>
                  <th class="border-b px-2 py-2 text-left font-normal" :style="{ borderColor: 'var(--color-border)' }">对象</th>
                  <th class="w-[28px] border-b" :style="{ borderColor: 'var(--color-border)' }" />
                </tr>
              </thead>
              <tbody>
                <template v-for="item in audits" :key="item.id">
                  <tr
                    class="audit-row cursor-pointer align-top"
                    :class="{ 'is-open': expandedAudit === item.id }"
                    @click="toggleAuditDetail(item.id)"
                  >
                    <td class="border-b px-2 py-2 whitespace-nowrap tabular-nums" :style="{ borderColor: 'var(--color-border-subtle)' }">
                      {{ formatDay(item.created_at) }}
                      <span class="ml-1" :style="{ color: 'var(--color-text-tertiary)' }">{{ formatClock(item.created_at) }}</span>
                    </td>
                    <td class="border-b px-2 py-2 whitespace-nowrap" :style="{ borderColor: 'var(--color-border-subtle)' }">
                      {{ item.category_label }}
                    </td>
                    <td class="border-b px-2 py-2" :style="{ borderColor: 'var(--color-border-subtle)' }">
                      {{ item.action_label }}
                      <span class="ml-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ item.action }}</span>
                    </td>
                    <td class="border-b px-2 py-2" :style="{ borderColor: 'var(--color-border-subtle)' }">
                      <span class="chip" :class="auditResultTone(item.result)">{{ auditResultText(item) }}</span>
                    </td>
                    <td class="border-b px-2 py-2 whitespace-nowrap" :style="{ borderColor: 'var(--color-border-subtle)' }">
                      {{ item.actor_username || '系统' }}
                    </td>
                    <td class="border-b px-2 py-2" :style="{ borderColor: 'var(--color-border-subtle)' }">
                      {{ item.resource_type }}
                      <span v-if="item.resource_id" class="ml-1" :style="{ color: 'var(--color-text-tertiary)' }">
                        {{ item.resource_id }}
                      </span>
                    </td>
                    <td class="border-b px-2 py-2 text-center" :style="{ borderColor: 'var(--color-border-subtle)' }">
                      <AppIcon
                        name="chevron-right"
                        :size="16"
                        class="audit-chevron"
                        :class="{ 'is-open': expandedAudit === item.id }"
                      />
                    </td>
                  </tr>
                  <tr v-if="expandedAudit === item.id">
                    <td colspan="7" class="border-b px-3 py-2" :style="{ borderColor: 'var(--color-border-subtle)', background: 'var(--color-bg-secondary)' }">
                      <div class="flex flex-wrap items-center gap-x-6 gap-y-1 text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
                        <span>请求编号：{{ item.request_id || '未记录' }}</span>
                        <button
                          v-if="item.request_id"
                          class="underline"
                          type="button"
                          @click.stop="copyRequestId(item.request_id)"
                        >
                          复制
                        </button>
                        <span>记录编号：{{ item.id }}</span>
                        <span>操作者编号：{{ item.actor_user_id || '系统' }}</span>
                      </div>
                    </td>
                  </tr>
                </template>
              </tbody>
            </table>
            <div v-if="auditPageCount > 1" class="mt-3 flex items-center justify-end gap-2">
              <span class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">第 {{ auditPage }} / {{ auditPageCount }} 页</span>
              <button class="btn btn-ghost" type="button" :disabled="auditPage <= 1" @click="goAuditPage(auditPage - 1)">上一页</button>
              <button class="btn btn-ghost" type="button" :disabled="auditPage >= auditPageCount" @click="goAuditPage(auditPage + 1)">下一页</button>
            </div>
          </div>
          <EmptyState
            v-else
            :title="auditFailed ? '审计读取失败' : '没有符合条件的记录'"
            :description="auditFailed ? '请稍后点「刷新」重试' : '换个时间范围或分类再看看'"
          />
        </section>
      </template>

      <!-- 安全事件：先给能看懂的图，再列明细 -->
      <template v-else-if="active === 'incidents'">
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">事件概况</h2>
            <span v-if="incidentOverview" class="chip">{{ incidentOverview.range.start }} 至 {{ incidentOverview.range.end }}</span>
          </div>
          <div v-if="incidentOverview" class="grid gap-3 sm:grid-cols-3">
            <div class="tile tile-card">
              <div class="metric-label">事件总数</div>
              <div class="metric-value mt-1">{{ incidentOverview.total }}</div>
            </div>
            <div class="tile tile-card">
              <div class="metric-label">未处置</div>
              <div class="metric-value mt-1" :style="{ color: incidentOverview.open_total ? 'var(--color-danger)' : 'var(--color-text-primary)' }">
                {{ incidentOverview.open_total }}
              </div>
            </div>
            <div class="tile tile-card">
              <div class="metric-label">处置率</div>
              <div class="metric-value mt-1" :style="{ color: 'var(--color-success)' }">{{ resolutionPercent }}%</div>
            </div>
          </div>

          <div v-if="incidentOverview" class="mt-4 grid gap-4 lg:grid-cols-2">
            <div class="tile tile-card">
              <div class="text-[12px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">按级别分布</div>
              <div class="mt-3">
                <AdminBarChart :items="incidentOverview.by_severity" empty-text="没有安全事件" />
              </div>
            </div>
            <div class="tile tile-card">
              <div class="text-[12px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">处置进度</div>
              <div class="mt-4">
                <div class="h-3 w-full overflow-hidden rounded-full" :style="{ background: 'var(--color-bg-secondary)' }">
                  <div
                    class="h-full rounded-full transition-[width] duration-200"
                    :style="{ width: `${resolutionPercent}%`, background: 'var(--color-success)' }"
                  />
                </div>
                <div class="mt-2 flex items-center justify-between text-[12px]">
                  <span :style="{ color: 'var(--color-text-secondary)' }">已处置 {{ incidentOverview.resolved_total }}</span>
                  <span :style="{ color: 'var(--color-text-tertiary)' }">未处置 {{ incidentOverview.open_total }}</span>
                </div>
              </div>
            </div>
          </div>

          <div v-if="incidentOverview" class="mt-4">
            <div class="text-[12px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">近 {{ incidentOverview.range.days }} 天发生趋势</div>
            <div class="mt-2">
              <AdminTrendChart :series="incidentTrendSeries" />
            </div>
          </div>

          <EmptyState
            v-if="!incidentOverview"
            :title="incidentOverviewFailed ? '事件概况读取失败' : '暂无数据'"
            :description="incidentOverviewFailed ? '请稍后点「刷新」重试' : '连续登录失败达到阈值时会生成安全事件'"
          />
        </section>

        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">事件明细</h2>
            <span class="chip">最近 {{ incidents.length }} 条</span>
          </div>
          <div class="mt-3 flex flex-wrap gap-2">
            <select v-model="incidentStatus" class="field w-auto" @change="loadIncidents">
              <option value="">全部状态</option>
              <option value="open">未处置</option>
              <option value="resolved">已处置</option>
            </select>
            <select v-model="incidentSeverity" class="field w-auto" @change="loadIncidents">
              <option value="">全部级别</option>
              <option value="medium">中</option>
              <option value="high">高</option>
              <option value="critical">严重</option>
            </select>
            <button class="btn btn-ghost" type="button" @click="loadIncidents">筛选</button>
          </div>
          <div v-if="incidents.length" class="mt-3 flex flex-col gap-2">
            <article
              v-for="item in incidents"
              :key="item.id"
              class="tile tile-card"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="chip" :class="severityClass(item.severity)">{{ item.severity || '未分级' }}</span>
                <span class="text-[13px] font-medium">{{ item.incident_type }}</span>
                <span class="chip">{{ item.status === 'resolved' ? '已处置' : item.status }}</span>
                <span class="ml-auto text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ formatTime(item.occurred_at) }}
                </span>
              </div>
              <p class="mt-2 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
                {{ item.description || '无描述' }}
              </p>
              <div class="mt-2 flex flex-wrap items-center gap-2">
                <button
                  v-if="item.status === 'open'"
                  class="btn btn-ghost"
                  type="button"
                  :disabled="busyId === item.id"
                  @click="resolve(item)"
                >
                  标记为已处置
                </button>
                <span v-else class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  处置时间 {{ formatTime(item.resolved_at) }}
                </span>
              </div>
            </article>
          </div>
          <EmptyState
            v-else
            :title="incidentsFailed ? '安全事件读取失败' : '暂无安全事件'"
            :description="incidentsFailed ? '请稍后点「刷新」重试' : '连续登录失败达到阈值时会在这里留一条记录'"
          />
        </section>
      </template>

      <!-- 模型与 Agent -->
      <template v-else-if="active === 'runtime'">
        <section class="glass card-pad">
          <div class="card-head">
            <h2 class="card-title">模型</h2>
            <button class="btn btn-primary !px-3 !py-1 text-[11px]" type="button" @click="openModelForm">
              添加模型
            </button>
          </div>
          <p class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
            点卡片切换当前使用的模型；检索通道跟着模型走。
          </p>

          <div v-if="models.length" class="mt-3 flex flex-col gap-2">
            <article
              v-for="item in models"
              :key="item.id"
              class="tile tile-card cursor-pointer"
              :class="{ 'is-active-model': item.id === activeModelId }"
              @click="activateModel(item)"
            >
              <div class="flex items-start justify-between gap-3">
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="text-[13px] font-medium">{{ item.label }}</span>
                    <span v-if="item.id === activeModelId" class="chip chip-active">当前</span>
                    <span class="chip chip-muted">{{ item.embedding_backend || 'keyword' }}</span>
                  </div>
                  <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
                    {{ item.model }}
                  </p>
                  <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                    {{ item.base_url || '默认端点' }} · 密钥{{ item.api_key ? '已配置' : '未配置' }}
                  </p>
                </div>
                <div class="flex shrink-0 items-center gap-1">
                  <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" @click.stop="editModel(item)">
                    编辑
                  </button>
                  <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" @click.stop="removeModel(item)">
                    删除
                  </button>
                </div>
              </div>
            </article>
          </div>
          <EmptyState v-else :title="runtimeFailed ? '配置读取失败' : '还没有模型'" :description="runtimeFailed ? '请稍后点「刷新」重试' : '添加一张模型卡片后即可切换'" />

          <div v-if="modelFormVisible" class="mt-3 flex flex-col gap-3 border-t pt-3" :style="{ borderColor: 'var(--color-border)' }">
            <div class="grid gap-3 sm:grid-cols-2">
              <div>
                <label class="label">显示名</label>
                <input v-model="modelForm.label" class="field" placeholder="例如 DeepSeek" />
              </div>
              <div>
                <label class="label">模型名</label>
                <input v-model="modelForm.model" class="field" placeholder="例如 deepseek-chat" />
              </div>
              <div>
                <label class="label">模型端点 base_url</label>
                <input v-model="modelForm.base_url" class="field" placeholder="https://api.deepseek.com/v1" />
              </div>
              <div>
                <label class="label">API Key</label>
                <div class="relative">
                  <input
                    v-model="modelForm.api_key"
                    class="field pr-10"
                    :type="keyVisible ? 'text' : 'password'"
                    placeholder="留空保持原密钥"
                  />
                  <button
                    class="absolute right-1 top-1/2 -translate-y-1/2 btn btn-ghost !px-2 !py-1"
                    type="button"
                    :aria-label="keyVisible ? '隐藏密钥' : '显示密钥'"
                    @click="keyVisible = !keyVisible"
                  >
                    <AppIcon :name="keyVisible ? 'sun' : 'moon'" :size="16" />
                  </button>
                </div>
              </div>
              <div>
                <label class="label">检索通道</label>
                <select v-model="modelForm.embedding_backend" class="field">
                  <option value="keyword">本地关键词</option>
                  <option value="bge">BGE-M3 + BM25 混合</option>
                </select>
              </div>
              <div>
                <label class="label">温度（0-2）</label>
                <input v-model="modelForm.temperature" class="field" placeholder="0.3" />
              </div>
              <div>
                <label class="label">超时秒数</label>
                <input v-model="modelForm.timeout" class="field" placeholder="45" />
              </div>
            </div>
            <div class="flex gap-2">
              <button class="btn btn-primary" type="button" @click="saveModel">保存</button>
              <button class="btn btn-ghost" type="button" @click="closeModelForm">取消</button>
            </div>
          </div>
        </section>

        <section class="glass card-pad">
          <div class="card-head">
            <h2 class="card-title">Agent 清单</h2>
            <span class="text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
              每个 Agent 可单独配模型端点，留空即继承全局
            </span>
          </div>
          <div v-if="agents.length" class="flex flex-col gap-2">
            <div v-for="item in agents" :key="item.name" class="tile tile-card">
              <div class="flex items-start justify-between gap-3">
                <div class="min-w-0">
                  <div class="flex items-center gap-2">
                    <span class="text-[13px] font-medium">{{ item.label }}</span>
                    <span class="chip chip-muted">{{ item.group }}</span>
                    <span class="chip" :class="item.loaded ? 'chip-active' : 'chip-muted'">{{ item.loaded ? '已加载' : '未加载' }}</span>
                    <span v-if="agentOverrideCount(item) > 0" class="chip chip-active">自定义端点 {{ agentOverrideCount(item) }} 项</span>
                  </div>
                  <p class="mt-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">{{ item.description }}</p>
                  <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">内部代号 {{ item.name }}</p>
                </div>
                <button class="btn btn-ghost shrink-0" type="button" @click="toggleAgentConfig(item)">
                  {{ editingAgent === item.name ? '收起' : '配置' }}
                </button>
              </div>

              <div v-if="editingAgent === item.name" class="mt-3 flex flex-col gap-3 border-t pt-3" :style="{ borderColor: 'var(--color-border-subtle)' }">
                <div class="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label class="label">模型端点 base_url</label>
                    <input v-model="agentForm.base_url" class="field" :placeholder="'继承全局'" />
                  </div>
                  <div>
                    <label class="label">模型名</label>
                    <input v-model="agentForm.model" class="field" :placeholder="runtime ? runtime.llm_model : '继承全局'" />
                  </div>
                  <div>
                    <label class="label">密钥（留空继承全局）</label>
                    <input v-model="agentForm.api_key" class="field" type="text" placeholder="继承全局" />
                  </div>
                  <div>
                    <label class="label">温度（0-2）</label>
                    <input v-model="agentForm.temperature" class="field" placeholder="继承全局" />
                  </div>
                  <div>
                    <label class="label">超时秒数</label>
                    <input v-model="agentForm.timeout" class="field" placeholder="继承全局" />
                  </div>
                </div>
                <div class="flex gap-2">
                  <button class="btn btn-primary" type="button" @click="saveAgentConfig(item.name)">保存</button>
                  <button class="btn btn-ghost" type="button" @click="closeAgentConfig">取消</button>
                </div>
              </div>
            </div>
          </div>
          <EmptyState v-else title="暂无 Agent" description="工作流未加载时列表为空" />
        </section>

        <section class="glass card-pad">
          <h2 class="card-title">知识库索引</h2>
          <div class="flex flex-wrap gap-3 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
            <span>知识源 {{ knowledge.sources }} 份</span>
            <span>索引切片 {{ knowledge.chunks }}</span>
            <span>最近同步 {{ knowledge.synced_at ? new Date(knowledge.synced_at).toLocaleString('zh-CN') : '尚未同步' }}</span>
          </div>
        </section>
      </template>
    </div>
  </div>
</template>

<style scoped>
.audit-fail {
  background: color-mix(in srgb, var(--color-danger) 16%, transparent);
  color: var(--color-danger);
}

/* 明细表：行悬停给一层极淡底色，展开行用左侧竖线标出来，
   避免展开后只剩一块灰底分不清是哪一行被点开 */
.audit-table .audit-row {
  transition: background 120ms ease;
}

.audit-table .audit-row:hover {
  background: var(--color-surface-active);
}

.audit-table .audit-row.is-open {
  background: color-mix(in srgb, var(--color-primary) 6%, transparent);
}

.audit-chevron {
  display: inline-block;
  color: var(--color-text-tertiary);
  transition:
    transform 160ms ease,
    color 160ms ease;
}

.audit-chevron.is-open {
  transform: rotate(90deg);
  color: var(--color-primary);
}
</style>
