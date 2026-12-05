<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { adminApi } from '@/api'
import type {
  AccountRole,
  AdminAnalytics,
  AdminOverview,
  AdminUser,
  AgentStatus,
  AgentModelConfig,
  AuditLog,
  AuditTimeline,
  IncidentOverview,
  RuntimeConfig,
  SecurityIncident,
  ServiceStatus,
} from '@/api/types'
import AdminBarChart from '@/components/AdminBarChart.vue'
import AdminKnowledgePanel from '@/components/AdminKnowledgePanel.vue'
import AdminTrendChart from '@/components/AdminTrendChart.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()
const auth = useAuthStore()
const route = useRoute()

type MenuKey = 'overview' | 'accounts' | 'knowledge' | 'audit' | 'incidents' | 'runtime'

// 侧边栏在 AdminLayout，这里只按路由决定画哪块内容：
// 一个组件对应 6 个路由，URL 换一下就切面板，刷新和直达链接都能用
const active = computed<MenuKey>(() => (route.meta.panel as MenuKey) ?? 'overview')

const services = ref<ServiceStatus | null>(null)
const servicesFailed = ref(false)
const overview = ref<AdminOverview | null>(null)
const overviewFailed = ref(false)
const analytics = ref<AdminAnalytics | null>(null)
const analyticsFailed = ref(false)
const users = ref<AdminUser[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const keyword = ref('')
const roleFilter = ref('')
const statusFilter = ref('')
const usersFailed = ref(false)
const audits = ref<AuditLog[]>([])
const auditTotal = ref(0)
const auditPage = ref(1)
const auditAction = ref('')
const auditFailed = ref(false)
const auditTimeline = ref<AuditTimeline | null>(null)
const auditTimelineFailed = ref(false)
const incidentOverview = ref<IncidentOverview | null>(null)
const incidentOverviewFailed = ref(false)
const incidents = ref<SecurityIncident[]>([])
const incidentStatus = ref('')
const incidentSeverity = ref('')
const incidentsFailed = ref(false)
const runtime = ref<RuntimeConfig | null>(null)
const runtimeForm = ref<Partial<RuntimeConfig>>({})
const agents = ref<AgentStatus[]>([])
// 当前正在编辑端点配置的 Agent 名（空串表示没展开任何配置表单）
const editingAgent = ref('')
const agentForm = ref<AgentModelConfig>({})
const workflowStats = ref<Record<string, number>>({})
const knowledge = ref<{ chunks: number; sources: number; synced_at: string | null }>({
  chunks: 0,
  sources: 0,
  synced_at: null,
})
const runtimeFailed = ref(false)

const loading = ref(true)
const busyId = ref('')

const selfId = computed(() => auth.user?.id ?? null)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const auditPageCount = computed(() => Math.max(1, Math.ceil(auditTotal.value / pageSize)))

// 看板两条折线绑同一张图：一条新增账号、一条登录失败。
// 颜色走 CSS 变量，深色主题跟着变，不用在脚本里判断 mode
const trendSeries = computed(() => {
  const data = analytics.value
  if (!data) return []
  // 登录失败样本太少且受扫描器影响，画成 7 日折线没有解释力；只保留新增账号趋势。
  return [{ name: '新增账号', color: 'var(--color-info)', points: data.new_users_trend }]
})

const auditActionItems = computed(() =>
  (analytics.value?.audit_top_actions ?? []).map((item) => ({ label: item.action, value: item.count })),
)

// 审计折线：后端已经按动作分好线、按天补 0。颜色按序轮转，深色主题自动跟随。
const AUDIT_SERIES_COLORS = [
  'var(--color-info)',
  'var(--color-success)',
  'var(--color-warning)',
  'var(--color-danger)',
  '#8b5cf6',
  '#0891b2',
  'var(--color-neutral)',
]
const auditSeries = computed(() =>
  (auditTimeline.value?.series ?? []).map((item, index) => ({
    name: item.name,
    color: AUDIT_SERIES_COLORS[index % AUDIT_SERIES_COLORS.length],
    points: item.points,
  })),
)

// 安全事件近 7 天发生趋势，单线，红色表示「事件在增加」这件事本身值得注意。
const incidentTrendSeries = computed(() => {
  const data = incidentOverview.value
  if (!data) return []
  return [{ name: '新增事件', color: 'var(--color-danger)', points: data.occurred_trend }]
})

const resolutionPercent = computed(() => {
  const rate = incidentOverview.value?.resolution_rate ?? 0
  return Math.round(rate * 100)
})

// 结果徽标配色：成功用主色，失败/拒绝用危险色，忽略用灰
function auditResultTone(result: string): string {
  if (result === 'success') return 'chip-active'
  if (result === 'fail' || result === 'denied') return 'audit-fail'
  return 'chip-muted'
}

const PANEL_TITLES: Record<MenuKey, string> = {
  overview: '管理员总览',
  accounts: '账号与角色',
  knowledge: '知识库',
  audit: '审计日志',
  incidents: '安全事件',
  runtime: '模型与 Agent',
}

const panelTitle = computed(() => PANEL_TITLES[active.value])

const serviceRows = computed(() => {
  const data = services.value
  if (!data) return []
  return [
    { label: '断点存储', value: data.checkpointer === 'postgres' ? 'Postgres' : '内存（开发）' },
    { label: '检索通道', value: data.embedding_backend === 'bge' ? 'BGE-M3 + BM25 混合' : '本地关键词' },
    { label: '模型接口', value: data.llm_configured ? `已配置（${data.llm_model}）` : '未配置（规则回答）' },
    { label: '工作流', value: data.graph_loaded ? '已加载' : '未加载' },
  ]
})

function msg(reason: unknown): string {
  return reason instanceof Error ? reason.message : '读取管理信息失败'
}

async function loadActive() {
  loading.value = true
  const results = await Promise.allSettled([
    adminApi.services(),
    adminApi.overview(),
    adminApi.analytics(),
    adminApi.users(page.value, pageSize, {
      keyword: keyword.value || undefined,
      role: roleFilter.value || undefined,
      status: statusFilter.value || undefined,
    }),
    adminApi.audits(auditPage.value, pageSize, { action: auditAction.value || undefined }),
    adminApi.auditTimeline(),
    adminApi.incidentOverview(),
    adminApi.incidents(20, incidentStatus.value || undefined, incidentSeverity.value || undefined),
    adminApi.runtime(),
    adminApi.agents(),
    adminApi.workflowStats(),
    adminApi.knowledge(),
  ])

  const [svc, ov, an, us, au, at, io, inc, rt, ag, ws, kn] = results
  const failures: string[] = []
  if (svc.status === 'fulfilled') services.value = svc.value
  else { servicesFailed.value = true; failures.push(msg(svc.reason)) }
  if (ov.status === 'fulfilled') overview.value = ov.value
  else { overviewFailed.value = true; failures.push(msg(ov.reason)) }
  if (an.status === 'fulfilled') analytics.value = an.value
  else { analyticsFailed.value = true; failures.push(msg(an.reason)) }
  if (us.status === 'fulfilled') { users.value = us.value.items; total.value = us.value.total }
  else { usersFailed.value = true; failures.push(msg(us.reason)) }
  if (au.status === 'fulfilled') { audits.value = au.value.items; auditTotal.value = au.value.total }
  else { auditFailed.value = true; failures.push(msg(au.reason)) }
  if (at.status === 'fulfilled') auditTimeline.value = at.value
  else { auditTimelineFailed.value = true; failures.push(msg(at.reason)) }
  if (io.status === 'fulfilled') incidentOverview.value = io.value
  else { incidentOverviewFailed.value = true; failures.push(msg(io.reason)) }
  if (inc.status === 'fulfilled') incidents.value = inc.value
  else { incidentsFailed.value = true; failures.push(msg(inc.reason)) }
  if (rt.status === 'fulfilled') { runtime.value = rt.value; runtimeForm.value = { ...rt.value } }
  else { runtimeFailed.value = true; failures.push(msg(rt.reason)) }
  if (ag.status === 'fulfilled') agents.value = ag.value
  if (ws.status === 'fulfilled') workflowStats.value = ws.value
  if (kn.status === 'fulfilled') knowledge.value = kn.value
  if (failures.length) toast.error(failures[0])
  loading.value = false
}

function goPage(next: number) {
  if (next < 1 || next > pageCount.value || next === page.value) return
  page.value = next
  void loadActive()
}

function goAuditPage(next: number) {
  if (next < 1 || next > auditPageCount.value || next === auditPage.value) return
  auditPage.value = next
  void loadActive()
}

function applyFilters() {
  page.value = 1
  auditPage.value = 1
  void loadActive()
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

async function resolve(item: SecurityIncident) {
  busyId.value = item.id
  try {
    const updated = await adminApi.resolveIncident(item.id)
    incidents.value = incidents.value.map((row) => (row.id === item.id ? updated : row))
    toast.success('事件已处置')
    // 处置后处置率与未处置数会变，补拉一次可视化数据，避免图还是旧的
    await loadActive()
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

async function saveRuntime() {
  const patch: Partial<RuntimeConfig> = {}
  if (runtimeForm.value.llm_model !== runtime.value?.llm_model) patch.llm_model = runtimeForm.value.llm_model
  if (runtimeForm.value.llm_api_key !== runtime.value?.llm_api_key) patch.llm_api_key = runtimeForm.value.llm_api_key
  if (runtimeForm.value.embedding_backend !== runtime.value?.embedding_backend)
    patch.embedding_backend = runtimeForm.value.embedding_backend
  if (!Object.keys(patch).length) {
    toast.error('没有修改')
    return
  }
  try {
    const updated = await adminApi.setRuntime(patch)
    runtime.value = updated
    runtimeForm.value = { ...updated }
    toast.success('运行配置已更新')
    void loadActive()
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
    void loadActive()
  } catch (error) {
    toast.error(msg(error))
  }
}

onMounted(() => {
  // 知识库面板自己拉数据，不跟着总览那 10 路聚合请求一起跑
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
  if (prev === 'knowledge') void loadActive()
})

function formatTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

function severityClass(value: string | null): string {
  if (value === 'high' || value === 'critical') return 'level-high'
  if (value === 'medium' || value === 'warning') return 'level-mid'
  if (value === 'low') return 'level-low'
  return 'level-unknown'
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

      <!-- 总览 -->
      <template v-else-if="active === 'overview'">
        <section class="glass card-pad">
          <h2 class="card-title">统计总览</h2>
          <div v-if="overview" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div
              v-for="row in [
                { label: '用户总数', value: overview.user_total },
                { label: '管理员', value: overview.admin_total },
                { label: '待处置事件', value: overview.open_incidents },
                { label: '今日登录失败', value: overview.login_fail_today },
                { label: '今日新增账号', value: overview.new_users_today },
              ]"
              :key="row.label"
              class="tile tile-card"
            >
              <div class="metric-label">{{ row.label }}</div>
              <div class="metric-value mt-1">{{ row.value }}</div>
            </div>
          </div>
          <EmptyState
            v-else
            :title="overviewFailed ? '总览读取失败' : '暂无数据'"
            :description="overviewFailed ? '请稍后点「刷新」重试' : ''"
          />
        </section>

        <section class="glass card-pad">
          <h2 class="card-title">服务状态</h2>
          <div v-if="serviceRows.length" class="grid gap-3 sm:grid-cols-2">
            <div
              v-for="row in serviceRows"
              :key="row.label"
              class="tile tile-card flex items-center justify-between"
            >
              <span class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">{{ row.label }}</span>
              <span class="text-[13px] font-medium">{{ row.value }}</span>
            </div>
          </div>
          <EmptyState v-else title="服务状态读取失败" description="请稍后点「刷新」重试" />
        </section>
        <!-- 数据看板与统计总览同页展示，不再单独占一个管理菜单 -->
        <template v-if="analytics">
          <section class="glass card-pad">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h2 class="card-title">近 {{ analytics.range.days }} 天趋势</h2>
              <span class="chip">{{ analytics.range.start }} 至 {{ analytics.range.end }}</span>
            </div>
            <div class="grid gap-3 sm:grid-cols-2">
              <div class="tile tile-card">
                <div class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">新增账号</div>
                <div class="metric-value mt-1">{{ analytics.totals.new_users }}</div>
              </div>
              <div class="tile tile-card">
                <div class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">登录失败</div>
                <div class="metric-value mt-1" :style="{ color: 'var(--color-danger)' }">
                  {{ analytics.totals.login_fails }}
                </div>
              </div>
            </div>
            <div class="mt-5">
              <AdminTrendChart :series="trendSeries" />
            </div>
          </section>

          <div class="grid gap-4 lg:grid-cols-2">
            <section class="glass card-pad">
              <h2 class="card-title">账号角色分布</h2>
              <div>
                <AdminBarChart :items="analytics.users_by_role" empty-text="还没有账号" />
              </div>
            </section>

            <section class="glass card-pad">
              <h2 class="card-title">账号状态</h2>
              <div>
                <AdminBarChart :items="analytics.users_by_status" empty-text="还没有账号" />
              </div>
            </section>

            <section class="glass card-pad">
              <h2 class="card-title">审计动作 Top {{ analytics.audit_top_actions.length }}</h2>
              <div>
                <AdminBarChart :items="auditActionItems" empty-text="还没有审计记录" />
              </div>
            </section>

            <section class="glass card-pad">
              <h2 class="card-title">安全事件分级</h2>
              <div>
                <AdminBarChart :items="analytics.incidents_by_severity" empty-text="没有安全事件" />
              </div>
            </section>

            <section class="glass card-pad lg:col-span-2">
              <h2 class="card-title">工作流运行状态</h2>
              <div>
                <AdminBarChart :items="analytics.workflow" empty-text="还没有工作流记录" />
              </div>
            </section>
          </div>
        </template>
        <EmptyState
          v-else
          :title="analyticsFailed ? '看板读取失败' : '暂无数据'"
          :description="analyticsFailed ? '请稍后点「刷新」重试' : ''"
        />
      </template>

      <!-- 账号 -->
      <template v-else-if="active === 'accounts'">
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">账号与角色</h2>
            <span class="chip">共 {{ total }} 个账号</span>
          </div>
          <div class="mt-3 flex flex-wrap gap-2">
            <input v-model="keyword" class="field w-auto" placeholder="用户名" @keyup.enter="applyFilters" />
            <select v-model="roleFilter" class="field w-auto" @change="applyFilters">
              <option value="">全部角色</option>
              <option value="user">普通用户</option>
              <option value="admin">管理员</option>
            </select>
            <select v-model="statusFilter" class="field w-auto" @change="applyFilters">
              <option value="">全部状态</option>
              <option value="active">启用</option>
              <option value="disabled">停用</option>
            </select>
            <button class="btn btn-ghost" type="button" @click="applyFilters">筛选</button>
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

      <!-- 审计：折线图集中所有动作，失败明细压在折线图下方 -->
      <template v-else-if="active === 'audit'">
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">操作趋势</h2>
            <span v-if="auditTimeline" class="chip">近 {{ auditTimeline.range.days }} 天累计 {{ auditTimeline.total }} 条</span>
          </div>
          <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            每类动作一条线，按天统计。线突然冲高或长期为 0，多半是某类操作异常或链路断了。
          </p>
          <div class="mt-4">
            <AdminTrendChart v-if="auditSeries.length" :series="auditSeries" />
            <EmptyState
              v-else
              :title="auditTimelineFailed ? '操作趋势读取失败' : '近 14 天没有操作记录'"
              :description="auditTimelineFailed ? '请稍后点「刷新」重试' : ''"
            />
          </div>
        </section>

        <!-- 折线图下方：失败与拒绝明细，管理员直接在这里逐条看日志 -->
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">失败与拒绝记录</h2>
            <span v-if="auditTimeline" class="chip" :class="auditTimeline.failure_total ? 'audit-fail' : 'chip-muted'">
              最近 {{ auditTimeline.failure_total }} 条
            </span>
          </div>
          <div v-if="auditTimeline && auditTimeline.failures.length" class="mt-3 flex flex-col gap-2">
            <article
              v-for="item in auditTimeline.failures"
              :key="item.id"
              class="tile tile-card flex flex-wrap items-center gap-2"
            >
              <span class="chip" :class="auditResultTone(item.result)">{{ item.result }}</span>
              <span class="text-[13px] font-medium">{{ item.action }}</span>
              <span class="text-[12px] truncate" :style="{ color: 'var(--color-text-secondary)' }" :title="`${item.resource_type} / ${item.resource_id}`">
                {{ item.resource_type }} / {{ item.resource_id }}
              </span>
              <span class="ml-auto text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ item.actor_user_id ? item.actor_user_id.slice(0, 8) : '系统' }} · {{ formatTime(item.created_at) }}
              </span>
            </article>
          </div>
          <EmptyState
            v-else-if="!auditTimelineFailed"
            title="没有失败或拒绝记录"
            description="登录失败、越权拒绝等异常操作会在这里集中显示"
          />
          <EmptyState
            v-else
            title="失败记录读取失败"
            description="请稍后点「刷新」重试"
          />
        </section>

        <!-- 全部审计记录：折线看趋势、失败看异常，逐条排查时仍需要一张可按动作过滤的表 -->
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">全部审计记录</h2>
            <span class="chip">共 {{ auditTotal }} 条</span>
          </div>
          <div class="mt-3 flex flex-wrap gap-2">
            <input v-model="auditAction" class="field w-auto" placeholder="动作（如 login）" @keyup.enter="applyFilters" />
            <button class="btn btn-ghost" type="button" @click="applyFilters">筛选</button>
          </div>
          <div v-if="audits.length" class="mt-4 flex flex-col gap-2">
            <article
              v-for="item in audits"
              :key="item.id"
              class="tile tile-card flex flex-wrap items-center gap-2"
            >
              <span class="chip" :class="auditResultTone(item.result)">{{ item.result }}</span>
              <span class="text-[13px] font-medium">{{ item.action }}</span>
              <span class="text-[12px] truncate" :style="{ color: 'var(--color-text-secondary)' }" :title="`${item.resource_type} / ${item.resource_id}`">
                {{ item.resource_type }} / {{ item.resource_id }}
              </span>
              <span class="ml-auto text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ item.actor_user_id ? item.actor_user_id.slice(0, 8) : '系统' }} · {{ formatTime(item.created_at) }}
              </span>
            </article>
            <div v-if="auditPageCount > 1" class="mt-2 flex items-center justify-end gap-2">
              <span class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">第 {{ auditPage }} / {{ auditPageCount }} 页</span>
              <button class="btn btn-ghost" type="button" :disabled="auditPage <= 1" @click="goAuditPage(auditPage - 1)">上一页</button>
              <button class="btn btn-ghost" type="button" :disabled="auditPage >= auditPageCount" @click="goAuditPage(auditPage + 1)">下一页</button>
            </div>
          </div>
          <EmptyState
            v-else
            :title="auditFailed ? '审计读取失败' : '暂无审计'"
            :description="auditFailed ? '请稍后点「刷新」重试' : '操作留痕会显示在这里'"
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
                    class="h-full rounded-full transition-all"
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
            <select v-model="incidentStatus" class="field w-auto" @change="applyFilters">
              <option value="">全部状态</option>
              <option value="open">未处置</option>
              <option value="resolved">已处置</option>
            </select>
            <select v-model="incidentSeverity" class="field w-auto" @change="applyFilters">
              <option value="">全部级别</option>
              <option value="medium">中</option>
              <option value="high">高</option>
              <option value="critical">严重</option>
            </select>
            <button class="btn btn-ghost" type="button" @click="applyFilters">筛选</button>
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
          <h2 class="card-title">模型参数</h2>
          <div v-if="runtime" class="flex flex-col gap-3">
            <div>
              <label class="label" for="rt-model">模型名</label>
              <input id="rt-model" v-model="runtimeForm.llm_model" class="field" />
            </div>
            <div>
              <label class="label" for="rt-key">模型密钥（明文回显，修改请谨慎）</label>
              <input id="rt-key" v-model="runtimeForm.llm_api_key" class="field" type="text" />
            </div>
            <div>
              <label class="label" for="rt-embed">检索通道</label>
              <select id="rt-embed" v-model="runtimeForm.embedding_backend" class="field">
                <option value="keyword">本地关键词</option>
                <option value="bge">BGE-M3 + BM25 混合</option>
              </select>
            </div>
            <button class="btn btn-primary w-full" type="button" @click="saveRuntime">保存配置</button>
          </div>
          <EmptyState v-else :title="runtimeFailed ? '配置读取失败' : '暂无配置'" :description="runtimeFailed ? '请稍后点「刷新」重试' : ''" />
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
          <h2 class="card-title">工作流运行统计</h2>
          <div v-if="Object.keys(workflowStats).length" class="grid gap-2 sm:grid-cols-3">
            <div
              v-for="(value, key) in workflowStats"
              :key="key"
              class="tile tile-card"
            >
              <span class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">{{ key }}</span>
              <span class="ml-2 text-[13px] font-medium">{{ value }}</span>
            </div>
          </div>
          <div class="mt-4 flex flex-wrap gap-3 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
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
</style>
