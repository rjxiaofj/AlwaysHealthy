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
  AuditLog,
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
const incidents = ref<SecurityIncident[]>([])
const incidentStatus = ref('')
const incidentSeverity = ref('')
const incidentsFailed = ref(false)
const runtime = ref<RuntimeConfig | null>(null)
const runtimeForm = ref<Partial<RuntimeConfig>>({})
const agents = ref<AgentStatus[]>([])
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

// 审计页顶部概况：本页成功/失败计数，比一屏看不出重点的堆叠行有用
const auditStats = computed(() => {
  const list = audits.value
  const fail = list.filter((item) => item.result !== 'success').length
  return { total: auditTotal.value, fail, ok: list.length - fail }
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
    { label: '检索通道', value: data.embedding_backend === 'bge' ? 'BGE-M3 + Chroma' : '本地关键词' },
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
    adminApi.incidents(20, incidentStatus.value || undefined, incidentSeverity.value || undefined),
    adminApi.runtime(),
    adminApi.agents(),
    adminApi.workflowStats(),
    adminApi.knowledge(),
  ])

  const [svc, ov, an, us, au, inc, rt, ag, ws, kn] = results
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
              class="tile"
              :style="{ background: 'var(--color-bg-secondary)' }"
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
              class="tile flex items-center justify-between"
              :style="{ background: 'var(--color-bg-secondary)' }"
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
              <div class="tile" :style="{ background: 'var(--color-bg-secondary)' }">
                <div class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">新增账号</div>
                <div class="metric-value mt-1">{{ analytics.totals.new_users }}</div>
              </div>
              <div class="tile" :style="{ background: 'var(--color-bg-secondary)' }">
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
          <div v-if="users.length" class="flex flex-col gap-2">
            <article
              v-for="item in users"
              :key="item.id"
              class="tile flex flex-wrap items-center gap-2"
              :style="{ background: 'var(--color-bg-secondary)' }"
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

      <!-- 审计 -->
      <template v-else-if="active === 'audit'">
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">审计日志</h2>
            <span class="chip">共 {{ auditTotal }} 条</span>
          </div>

          <!-- 概览条：一屏先看到总量与失败占比，再看明细 -->
          <div class="mt-3 grid gap-2 sm:grid-cols-3">
            <div class="tile audit-stat" :style="{ background: 'var(--color-bg-secondary)' }">
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">累计记录</span>
              <span class="metric-value mt-1 !text-[20px]">{{ auditStats.total }}</span>
            </div>
            <div class="tile audit-stat" :style="{ background: 'var(--color-bg-secondary)' }">
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">本页成功</span>
              <span class="metric-value mt-1 !text-[20px]" :style="{ color: 'var(--color-success, #2f9e6e)' }">{{ auditStats.ok }}</span>
            </div>
            <div class="tile audit-stat" :style="{ background: 'var(--color-bg-secondary)' }">
              <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">本页失败</span>
              <span class="metric-value mt-1 !text-[20px]" :style="{ color: 'var(--color-danger)' }">{{ auditStats.fail }}</span>
            </div>
          </div>

          <div class="mt-3 flex flex-wrap gap-2">
            <input v-model="auditAction" class="field w-auto" placeholder="动作（如 login）" @keyup.enter="applyFilters" />
            <button class="btn btn-ghost" type="button" @click="applyFilters">筛选</button>
          </div>

          <!-- 表格化：动作/结果/对象/操作人/时间分列对齐，扫读比堆叠行快 -->
          <div v-if="audits.length" class="audit-table mt-4">
            <div class="audit-row audit-head">
              <span>动作</span>
              <span>结果</span>
              <span>对象</span>
              <span>操作人</span>
              <span>时间</span>
            </div>
            <div v-for="item in audits" :key="item.id" class="audit-row">
              <span class="truncate text-[13px] font-medium" :title="item.action">{{ item.action }}</span>
              <span>
                <span class="chip" :class="auditResultTone(item.result)">{{ item.result }}</span>
              </span>
              <span class="truncate text-[12px]" :style="{ color: 'var(--color-text-secondary)' }" :title="`${item.resource_type} / ${item.resource_id}`">
                {{ item.resource_type }} / {{ item.resource_id }}
              </span>
              <span class="truncate text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ item.actor_user_id ? item.actor_user_id.slice(0, 8) : '系统' }}
                <template v-if="item.request_id"> · {{ item.request_id.slice(0, 8) }}</template>
              </span>
              <span class="text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ formatTime(item.created_at) }}</span>
            </div>
          </div>
          <div v-if="audits.length && auditPageCount > 1" class="mt-3 flex items-center justify-end gap-2">
            <span class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">第 {{ auditPage }} / {{ auditPageCount }} 页</span>
            <button class="btn btn-ghost" type="button" :disabled="auditPage <= 1" @click="goAuditPage(auditPage - 1)">上一页</button>
            <button class="btn btn-ghost" type="button" :disabled="auditPage >= auditPageCount" @click="goAuditPage(auditPage + 1)">下一页</button>
          </div>
          <EmptyState
            v-else-if="!audits.length"
            :title="auditFailed ? '审计读取失败' : '暂无审计'"
            :description="auditFailed ? '请稍后点「刷新」重试' : '操作留痕会显示在这里'"
          />
        </section>
      </template>

      <!-- 安全事件 -->
      <template v-else-if="active === 'incidents'">
        <section class="glass card-pad">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="card-title">安全事件</h2>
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
          <div v-if="incidents.length" class="flex flex-col gap-2">
            <article
              v-for="item in incidents"
              :key="item.id"
              class="tile"
              :style="{ background: 'var(--color-bg-secondary)' }"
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
                <option value="bge">BGE-M3 + Chroma</option>
              </select>
            </div>
            <button class="btn btn-primary w-full" type="button" @click="saveRuntime">保存配置</button>
          </div>
          <EmptyState v-else :title="runtimeFailed ? '配置读取失败' : '暂无配置'" :description="runtimeFailed ? '请稍后点「刷新」重试' : ''" />
        </section>

        <section class="glass card-pad">
          <h2 class="card-title">Agent 清单</h2>
          <div v-if="agents.length" class="grid gap-2 sm:grid-cols-2">
            <div
              v-for="item in agents"
              :key="item.name"
              class="tile flex items-center justify-between"
              :style="{ background: 'var(--color-bg-secondary)' }"
            >
              <span class="text-[13px]">{{ item.name }}</span>
              <span class="chip" :class="item.loaded ? 'chip-active' : 'chip-muted'">{{ item.loaded ? '已加载' : '未加载' }}</span>
            </div>
          </div>
        </section>

        <section class="glass card-pad">
          <h2 class="card-title">工作流运行统计</h2>
          <div v-if="Object.keys(workflowStats).length" class="grid gap-2 sm:grid-cols-3">
            <div
              v-for="(value, key) in workflowStats"
              :key="key"
              class="tile"
              :style="{ background: 'var(--color-bg-secondary)' }"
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
/* 审计表格：CSS Grid 五列固定比例，表头 sticky 便于长列表对齐扫读。
   窄屏自动退化为两列堆叠，避免每列被挤成省略号 */
.audit-table {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--color-border);
  border-radius: 14px;
  overflow: hidden;
}

.audit-row {
  display: grid;
  grid-template-columns: 120px 96px minmax(0, 1.4fr) minmax(0, 1.2fr) 150px;
  align-items: center;
  gap: 10px;
  padding: 9px 14px;
  font-size: 12px;
  border-top: 1px solid var(--color-border);
}

.audit-row:first-child {
  border-top: none;
}

.audit-head {
  background: var(--color-bg-secondary);
  font-weight: 600;
  color: var(--color-text-secondary);
}

.audit-row:not(.audit-head):nth-child(odd) {
  background: color-mix(in srgb, var(--color-bg-secondary) 60%, transparent);
}

.audit-fail {
  background: color-mix(in srgb, var(--color-danger) 16%, transparent);
  color: var(--color-danger);
}

@media (max-width: 720px) {
  .audit-row {
    grid-template-columns: 1fr 1fr;
    row-gap: 6px;
  }
  .audit-head {
    display: none;
  }
}
</style>
