import { flushPromises, mount } from '@vue/test-utils'
import type { VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import AdminView from '@/views/AdminView.vue'

/**
 * 后台面板：侧边栏搬到了 AdminLayout，这里只按路由 meta.panel 决定画哪块内容。
 * 所以每条用例先设好 panel 再挂载，等价于用户点了对应菜单。
 * 首屏十路接口各自降级，写操作（角色/状态/删除/处置/运行时配置）不能误改本地行。
 */
const mocks = vi.hoisted(() => ({
  services: vi.fn(),
  overview: vi.fn(),
  analytics: vi.fn(),
  users: vi.fn(),
  setRole: vi.fn(),
  setStatus: vi.fn(),
  deleteUser: vi.fn(),
  audits: vi.fn(),
  auditTimeline: vi.fn(),
  incidentOverview: vi.fn(),
  incidents: vi.fn(),
  resolveIncident: vi.fn(),
  runtime: vi.fn(),
  setRuntime: vi.fn(),
  agents: vi.fn(),
  workflowStats: vi.fn(),
  knowledge: vi.fn(),
  knowledgeSources: vi.fn(),
  knowledgeDetail: vi.fn(),
  createKnowledge: vi.fn(),
  updateKnowledge: vi.fn(),
  deleteKnowledge: vi.fn(),
  reindexKnowledge: vi.fn(),
}))

const routeState = vi.hoisted(() => ({ meta: { panel: 'overview' } as Record<string, unknown> }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return { ...actual, useRoute: () => routeState }
})

vi.mock('@/api', () => ({
  authApi: { me: vi.fn(), login: vi.fn(), register: vi.fn(), logout: vi.fn() },
  adminApi: {
    services: mocks.services,
    overview: mocks.overview,
    analytics: mocks.analytics,
    users: mocks.users,
    setRole: mocks.setRole,
    setStatus: mocks.setStatus,
    deleteUser: mocks.deleteUser,
    audits: mocks.audits,
    auditTimeline: mocks.auditTimeline,
    incidentOverview: mocks.incidentOverview,
    incidents: mocks.incidents,
    resolveIncident: mocks.resolveIncident,
    runtime: mocks.runtime,
    setRuntime: mocks.setRuntime,
    agents: mocks.agents,
    workflowStats: mocks.workflowStats,
    knowledge: mocks.knowledge,
    knowledgeSources: mocks.knowledgeSources,
    knowledgeDetail: mocks.knowledgeDetail,
    createKnowledge: mocks.createKnowledge,
    updateKnowledge: mocks.updateKnowledge,
    deleteKnowledge: mocks.deleteKnowledge,
    reindexKnowledge: mocks.reindexKnowledge,
  },
}))

const status = {
  checkpointer: 'postgres',
  embedding_backend: 'keyword',
  llm_configured: false,
  llm_model: 'deepseek-chat',
  graph_loaded: true,
}

const overview = {
  user_total: 3,
  admin_total: 1,
  open_incidents: 2,
  login_fail_today: 5,
  new_users_today: 1,
}

const analytics = {
  range: { start: '2026-11-01', end: '2026-11-07', days: 7 },
  users_by_role: [
    { key: 'admin', label: '管理员', value: 1 },
    { key: 'user', label: '普通用户', value: 2 },
  ],
  users_by_status: [{ key: 'active', label: '启用', value: 3 }],
  new_users_trend: [
    { date: '2026-11-01', count: 0 },
    { date: '2026-11-07', count: 2 },
  ],
  audit_top_actions: [
    { action: 'login', count: 9 },
    { action: 'update_user_role', count: 2 },
  ],
  incidents_by_severity: [{ key: 'medium', label: '中', value: 1 }],
  workflow: [{ key: 'completed', label: '已完成', value: 4 }],
  totals: { new_users: 2, login_fails: 6 },
}

const incident = {
  id: 'i1',
  incident_type: 'login_bruteforce',
  severity: 'medium',
  description: 'account=tester 连续失败 5 次',
  status: 'open',
  occurred_at: '2026-11-06T10:00:00Z',
  resolved_at: null,
}

const account = {
  id: 'u1',
  username: 'alice',
  email: null,
  role: 'user',
  status: 'active',
  created_at: '2026-11-06T09:00:00Z',
  last_login_at: null,
  nickname: null,
  avatar_url: null,
  avatar_updated_at: null,
}

const audit = {
  id: 'a1',
  actor_user_id: null,
  action: 'login',
  resource_type: 'user',
  resource_id: 'alice',
  result: 'fail',
  request_id: 'req1',
  created_at: '2026-11-06T09:00:00Z',
}

const runtime = { llm_model: 'deepseek-chat', llm_api_key: 'sk-test', embedding_backend: 'keyword' }

const auditTimeline = {
  range: { start: '2026-11-01', end: '2026-11-14', days: 14 },
  series: [
    {
      name: 'login',
      points: [
        { date: '2026-11-01', count: 0 },
        { date: '2026-11-14', count: 3 },
      ],
    },
  ],
  total: 3,
  failure_total: 1,
  failures: [audit],
}

const incidentOverview = {
  range: { start: '2026-11-01', end: '2026-11-07', days: 7 },
  total: 3,
  open_total: 1,
  resolved_total: 2,
  resolution_rate: 0.667,
  by_severity: [{ key: 'medium', label: '中', value: 2 }],
  occurred_trend: [
    { date: '2026-11-01', count: 1 },
    { date: '2026-11-07', count: 0 },
  ],
}

function mountAdmin(selfId: string | null = null, panel = 'overview') {
  routeState.meta = { panel }
  const pinia = createPinia()
  if (selfId !== null) {
    useAuthStore(pinia).user = { ...account, id: selfId, role: 'admin' }
  }
  const wrapper = mount(AdminView, { global: { plugins: [pinia] } })
  return { wrapper, pinia }
}

function buttonByText(wrapper: VueWrapper, text: string) {
  return wrapper.findAll('button').find((item) => item.text().includes(text))
}

beforeEach(() => {
  mocks.services.mockReset().mockResolvedValue(status)
  mocks.overview.mockReset().mockResolvedValue(overview)
  mocks.analytics.mockReset().mockResolvedValue(analytics)
  mocks.users.mockReset().mockResolvedValue({ items: [account], total: 1, page: 1, page_size: 20 })
  mocks.setRole.mockReset().mockResolvedValue({ ...account, role: 'admin' })
  mocks.setStatus.mockReset().mockResolvedValue({ ...account, status: 'disabled' })
  mocks.deleteUser.mockReset().mockResolvedValue(null)
  mocks.audits.mockReset().mockResolvedValue({ items: [audit], total: 1, page: 1, page_size: 20 })
  mocks.auditTimeline.mockReset().mockResolvedValue(auditTimeline)
  mocks.incidentOverview.mockReset().mockResolvedValue(incidentOverview)
  mocks.incidents.mockReset().mockResolvedValue([incident])
  mocks.resolveIncident
    .mockReset()
    .mockResolvedValue({ ...incident, status: 'resolved', resolved_at: '2026-11-06T12:00:00Z' })
  mocks.runtime.mockReset().mockResolvedValue(runtime)
  mocks.setRuntime.mockReset().mockResolvedValue(runtime)
  mocks.agents.mockReset().mockResolvedValue([{ name: 'supervisor', loaded: true }])
  mocks.workflowStats
    .mockReset()
    .mockResolvedValue({ running: 0, waiting_user: 0, cancelled: 0, failed: 0, completed: 1 })
  mocks.knowledge.mockReset().mockResolvedValue({ chunks: 48, sources: 14, synced_at: '2026-11-30T08:00:00Z' })
  mocks.knowledgeSources.mockReset().mockResolvedValue({ items: [], total: 0, chunks: 48 })
  mocks.knowledgeDetail.mockReset().mockResolvedValue({
    source_id: 'KB_CN_001',
    meta: { title: '高血压指南', effective_status: 'active' },
    body: '## 概述\n内容',
    sections: [],
    indexable_chunks: 1,
  })
  mocks.createKnowledge.mockReset().mockResolvedValue({ source_id: 'KB_CN_NEW' })
  mocks.updateKnowledge.mockReset().mockResolvedValue({ source_id: 'KB_CN_001' })
  mocks.deleteKnowledge.mockReset().mockResolvedValue(null)
  mocks.reindexKnowledge.mockReset().mockResolvedValue({ synced: 1, chunks: 48 })
})

describe('后台面板', () => {
  it('面板标题跟着路由走，总览显示统计与服务状态', async () => {
    const { wrapper, pinia } = mountAdmin()
    await flushPromises()

    expect(wrapper.text()).toContain('用户总数')
    expect(wrapper.text()).toContain('断点存储')
    expect(wrapper.text()).toContain('Postgres')
    expect(useToastStore(pinia).items).toHaveLength(0)
  })

  it('账号面板显示账号列表', async () => {
    const { wrapper } = mountAdmin(null, 'accounts')
    await flushPromises()

    expect(wrapper.text()).toContain('账号与角色')
    expect(wrapper.text()).toContain('alice')
  })

  it('模型与 Agent 面板显示参数表单与 Agent 清单', async () => {
    const { wrapper } = mountAdmin(null, 'runtime')
    await flushPromises()

    expect(wrapper.text()).toContain('模型参数')
    expect(wrapper.text()).toContain('supervisor')
    expect(wrapper.text()).toContain('索引切片 48')
    expect(wrapper.text()).toContain('知识源 14 份')
  })

  it('服务状态读失败时弹提示，但总览仍渲染', async () => {
    mocks.services.mockRejectedValue(new Error('服务状态 503'))
    const { wrapper, pinia } = mountAdmin()
    await flushPromises()

    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('服务状态 503')
    expect(wrapper.text()).toContain('用户总数')
    expect(wrapper.text()).toContain('服务状态读取失败')
  })

  it('十路都失败时不停在加载中', async () => {
    mocks.services.mockRejectedValue(new Error('x'))
    mocks.overview.mockRejectedValue(new Error('x'))
    mocks.analytics.mockRejectedValue(new Error('x'))
    mocks.users.mockRejectedValue(new Error('x'))
    mocks.audits.mockRejectedValue(new Error('x'))
    mocks.auditTimeline.mockRejectedValue(new Error('x'))
    mocks.incidentOverview.mockRejectedValue(new Error('x'))
    mocks.incidents.mockRejectedValue(new Error('x'))
    mocks.runtime.mockRejectedValue(new Error('x'))
    const { wrapper } = mountAdmin()
    await flushPromises()
    expect(wrapper.text()).not.toContain('加载中')
  })
})

describe('数据看板', () => {
  it('渲染 7 天新增账号趋势与汇总数，不再画登录失败折线', async () => {
    const { wrapper } = mountAdmin(null, 'overview')
    await flushPromises()

    expect(wrapper.text()).toContain('近 7 天趋势')
    expect(wrapper.text()).toContain('2026-11-01 至 2026-11-07')
    // 登录失败只保留汇总计数，不进入折线
    expect(wrapper.text()).toContain('新增账号')
    expect(wrapper.text()).toContain('登录失败')
    expect(wrapper.findAll('svg circle')).toHaveLength(2)
    expect(wrapper.findAll('svg path').length).toBeGreaterThanOrEqual(1)
  })

  it('分布用条形图列出角色、状态、审计动作、事件分级与工作流', async () => {
    const { wrapper } = mountAdmin(null, 'overview')
    await flushPromises()

    for (const label of ['管理员', '普通用户', '启用', 'login', 'update_user_role', '中', '已完成']) {
      expect(wrapper.text()).toContain(label)
    }
    expect(wrapper.text()).toContain('审计动作 Top 2')
  })

  it('看板读取失败时降级提示，不影响其它面板', async () => {
    mocks.analytics.mockRejectedValue(new Error('看板 500'))
    const { wrapper, pinia } = mountAdmin(null, 'overview')
    await flushPromises()

    expect(wrapper.text()).toContain('看板读取失败')
    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('看板 500')
  })
})

describe('账号写操作', () => {
  async function goAccounts() {
    const { wrapper, pinia } = mountAdmin('self-id', 'accounts')
    await flushPromises()
    return { wrapper, pinia }
  }

  it('设管理员前弹确认，确认后提交', async () => {
    vi.stubGlobal('confirm', vi.fn().mockReturnValue(true))
    const { wrapper } = await goAccounts()

    await buttonByText(wrapper, '设为管理员')!.trigger('click')
    await flushPromises()

    expect(mocks.setRole).toHaveBeenCalledWith('u1', 'admin')
    expect(window.confirm).toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('取消确认不提交', async () => {
    vi.stubGlobal('confirm', vi.fn().mockReturnValue(false))
    const { wrapper } = await goAccounts()

    await buttonByText(wrapper, '设为管理员')!.trigger('click')
    await flushPromises()

    expect(mocks.setRole).not.toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('停用账号提交并更新行', async () => {
    const { wrapper, pinia } = await goAccounts()

    await buttonByText(wrapper, '停用')!.trigger('click')
    await flushPromises()

    expect(mocks.setStatus).toHaveBeenCalledWith('u1', 'disabled')
    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('alice 已停用')
  })

  it('删除前要输入用户名，不匹配则拦截', async () => {
    vi.stubGlobal('prompt', vi.fn().mockReturnValue('wrong'))
    const { wrapper, pinia } = await goAccounts()

    await buttonByText(wrapper, '删除')!.trigger('click')
    await flushPromises()

    expect(mocks.deleteUser).not.toHaveBeenCalled()
    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('用户名不匹配，未删除')
    vi.unstubAllGlobals()
  })

  it('删除确认成功从列表移除', async () => {
    vi.stubGlobal('prompt', vi.fn().mockReturnValue('alice'))
    const { wrapper, pinia } = await goAccounts()

    await buttonByText(wrapper, '删除')!.trigger('click')
    await flushPromises()

    expect(mocks.deleteUser).toHaveBeenCalledWith('u1', 'alice')
    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('alice 已删除')
    vi.unstubAllGlobals()
  })
})

describe('运行时配置', () => {
  it('修改模型名保存后调用接口并回显', async () => {
    const { wrapper, pinia } = mountAdmin(null, 'runtime')
    await flushPromises()

    await wrapper.find('#rt-model').setValue('gpt-4o')
    await buttonByText(wrapper, '保存配置')!.trigger('click')
    await flushPromises()

    expect(mocks.setRuntime).toHaveBeenCalledWith({ llm_model: 'gpt-4o' })
    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('运行配置已更新')
  })

  it('没有修改时点保存给提示不调接口', async () => {
    const { wrapper, pinia } = mountAdmin(null, 'runtime')
    await flushPromises()

    await buttonByText(wrapper, '保存配置')!.trigger('click')
    await flushPromises()

    expect(mocks.setRuntime).not.toHaveBeenCalled()
    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('没有修改')
  })
})

describe('安全事件处置', () => {
  it('标记为已处置提交并替换行', async () => {
    const { wrapper } = mountAdmin(null, 'incidents')
    await flushPromises()

    await buttonByText(wrapper, '标记为已处置')!.trigger('click')
    await flushPromises()

    expect(mocks.resolveIncident).toHaveBeenCalledWith('i1')
    expect(wrapper.text()).toContain('已处置')
  })

  it('事件概况展示总数、未处置、处置率与分级分布', async () => {
    const { wrapper } = mountAdmin(null, 'incidents')
    await flushPromises()

    expect(wrapper.text()).toContain('事件概况')
    expect(wrapper.text()).toContain('处置率')
    expect(wrapper.text()).toContain('67%')
    expect(wrapper.text()).toContain('按级别分布')
    expect(wrapper.text()).toContain('近 7 天发生趋势')
  })
})

describe('审计面板', () => {
  it('操作趋势折线 + 失败明细在折线下方展示', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    expect(wrapper.text()).toContain('操作趋势')
    expect(wrapper.text()).toContain('近 14 天累计 3 条')
    expect(wrapper.text()).toContain('失败与拒绝记录')
    // 失败明细里能看到触发动作
    expect(wrapper.text()).toContain('login')
    // 折线图渲染了 svg 路径
    expect(wrapper.findAll('svg path').length).toBeGreaterThanOrEqual(1)
  })
})

describe('知识库面板', () => {
  const source = {
    source_id: 'KB_CN_001',
    title: '中国高血压防治指南',
    issuing_org: '国家心血管病中心',
    document_type: 'guideline',
    version: '2024',
    publish_date: '2024-06-01',
    effective_status: 'active',
    applicable_population: 'adult',
    dimensions: ['cardiovascular'],
    original_url: null,
    import_date: '2026-11-01T00:00:00Z',
  }

  it('知识库面板不复用首屏聚合请求，自己拉资料清单', async () => {
    mocks.knowledgeSources.mockResolvedValue({ items: [source], total: 1, chunks: 12 })
    const { wrapper } = mountAdmin(null, 'knowledge')
    await flushPromises()

    expect(wrapper.text()).toContain('中国高血压防治指南')
    expect(wrapper.text()).toContain('索引切片 12')
    // 首屏 10 路接口不该为知识库面板白跑一趟
    expect(mocks.services).not.toHaveBeenCalled()
    expect(mocks.knowledgeSources).toHaveBeenCalled()
  })

  it('停用资料走 PATCH 更新单字段', async () => {
    mocks.knowledgeSources.mockResolvedValue({ items: [source], total: 1, chunks: 12 })
    const { wrapper } = mountAdmin(null, 'knowledge')
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text().includes('中国高血压防治指南'))!.trigger('click')
    await flushPromises()

    await buttonByText(wrapper, '停用这份资料')!.trigger('click')
    await flushPromises()

    expect(mocks.updateKnowledge).toHaveBeenCalledWith('KB_CN_001', { effective_status: 'archived' })
  })

  it('新建资料前端拦截非法编号，不提交', async () => {
    const { wrapper } = mountAdmin(null, 'knowledge')
    await flushPromises()

    await buttonByText(wrapper, '新建资料')!.trigger('click')
    await wrapper.find('#kb-id').setValue('1bad')
    await wrapper.find('#kb-title').setValue('测试资料')
    await wrapper.find('#kb-body').setValue('## 章节\n' + '这是足够长的正文内容，用于通过四十字校验。'.repeat(3))
    await flushPromises()

    await buttonByText(wrapper, '创建并入库')!.trigger('click')
    await flushPromises()

    expect(mocks.createKnowledge).not.toHaveBeenCalled()
  })
})
