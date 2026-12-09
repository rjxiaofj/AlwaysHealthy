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
 *
 * 每个面板各自拉数据，进哪个面板只打哪几路接口——总览不再顺带把账号列表、
 * 事件明细、运行时配置都拉一遍，这里也把「没进的面板不该发请求」钉住。
 */
const mocks = vi.hoisted(() => ({
  analytics: vi.fn(),
  todo: vi.fn(),
  users: vi.fn(),
  setRole: vi.fn(),
  setStatus: vi.fn(),
  deleteUser: vi.fn(),
  audits: vi.fn(),
  auditFilters: vi.fn(),
  auditExportUrl: vi.fn(),
  incidentOverview: vi.fn(),
  incidents: vi.fn(),
  resolveIncident: vi.fn(),
  runtime: vi.fn(),
  setRuntime: vi.fn(),
  models: vi.fn(),
  createModel: vi.fn(),
  updateModel: vi.fn(),
  deleteModel: vi.fn(),
  activateModel: vi.fn(),
  agents: vi.fn(),
  knowledge: vi.fn(),
  knowledgeSources: vi.fn(),
  knowledgeDetail: vi.fn(),
  createKnowledge: vi.fn(),
  updateKnowledge: vi.fn(),
  deleteKnowledge: vi.fn(),
  reindexKnowledge: vi.fn(),
}))

const routeState = vi.hoisted(() => ({ meta: { panel: 'overview' } as Record<string, unknown> }))
const push = vi.hoisted(() => vi.fn())

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return {
    ...actual,
    useRoute: () => routeState,
    useRouter: () => ({ push }),
  }
})

vi.mock('@/api', () => ({
  authApi: { me: vi.fn(), login: vi.fn(), register: vi.fn(), logout: vi.fn() },
  adminApi: {
    analytics: mocks.analytics,
    todo: mocks.todo,
    users: mocks.users,
    setRole: mocks.setRole,
    setStatus: mocks.setStatus,
    deleteUser: mocks.deleteUser,
    audits: mocks.audits,
    auditFilters: mocks.auditFilters,
    auditExportUrl: mocks.auditExportUrl,
    incidentOverview: mocks.incidentOverview,
    incidents: mocks.incidents,
    resolveIncident: mocks.resolveIncident,
    runtime: mocks.runtime,
    setRuntime: mocks.setRuntime,
    models: mocks.models,
    createModel: mocks.createModel,
    updateModel: mocks.updateModel,
    deleteModel: mocks.deleteModel,
    activateModel: mocks.activateModel,
    agents: mocks.agents,
    knowledge: mocks.knowledge,
    knowledgeSources: mocks.knowledgeSources,
    knowledgeDetail: mocks.knowledgeDetail,
    createKnowledge: mocks.createKnowledge,
    updateKnowledge: mocks.updateKnowledge,
    deleteKnowledge: mocks.deleteKnowledge,
    reindexKnowledge: mocks.reindexKnowledge,
  },
}))

function trendPoints(values: number[]) {
  return values.map((count, index) => ({
    date: `2026-11-${String(index + 1).padStart(2, '0')}`,
    count,
  }))
}

const analytics = {
  range: { start: '2026-11-01', end: '2026-11-07', days: 7 },
  trend: [
    {
      key: 'login_success',
      label: '登录成功',
      color: 'var(--color-success)',
      points: trendPoints([3, 2, 5, 1, 4, 6, 2]),
      total: 23,
      average: 3.29,
      peak: { date: '2026-11-06', count: 6 },
      change_rate: 0.15,
    },
    {
      key: 'login_fail',
      label: '登录失败',
      color: 'var(--color-danger)',
      points: trendPoints([0, 1, 0, 2, 0, 1, 0]),
      total: 4,
      average: 0.57,
      peak: { date: '2026-11-04', count: 2 },
      change_rate: null,
    },
    {
      key: 'new_users',
      label: '新增账号',
      color: 'var(--color-info)',
      points: trendPoints([1, 0, 0, 2, 0, 0, 1]),
      total: 4,
      average: 0.57,
      peak: { date: '2026-11-04', count: 2 },
      change_rate: -0.2,
    },
    {
      key: 'runs',
      label: '咨询运行',
      color: 'var(--color-primary)',
      points: trendPoints([8, 6, 9, 7, 10, 5, 8]),
      total: 53,
      average: 7.57,
      peak: { date: '2026-11-05', count: 10 },
      change_rate: 0.32,
    },
  ],
  run_quality: {
    total: 12,
    success: 10,
    failed: 2,
    success_rate: 0.833,
    avg_duration_seconds: 42.5,
    by_day: trendPoints([1, 2, 0, 3, 1, 4, 1]).map((item) => ({
      date: item.date,
      success: Math.max(0, item.count - 1),
      failed: item.count > 0 ? 1 : 0,
    })),
  },
  recent_actions: [
    {
      id: 'a1',
      actor_user_id: 'u9',
      actor_username: 'root',
      action: 'update_user_role',
      action_label: '修改账号角色',
      category: 'account',
      category_label: '账号管理',
      resource_type: 'user',
      resource_id: 'alice',
      result: 'success',
      request_id: 'req-9',
      created_at: '2026-11-06T09:00:00Z',
    },
  ],
  account: { total: 8, active: 7, disabled: 1, admins: 2 },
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
  actor_user_id: 'u9',
  actor_username: 'root',
  action: 'delete_user',
  action_label: '删除账号',
  category: 'account',
  category_label: '账号管理',
  resource_type: 'user',
  resource_id: 'bob',
  result: 'fail',
  request_id: 'req-1',
  created_at: '2026-11-06T09:00:00Z',
}

const runtime = {
  llm_model: 'deepseek-chat',
  llm_api_key_configured: true,
  embedding_backend: 'keyword',
  active_model_id: 'm1',
  models: [
    {
      id: 'm1',
      label: 'DeepSeek',
      model: 'deepseek-chat',
      base_url: 'https://api.deepseek.com/v1',
      api_key_configured: true,
      embedding_backend: 'keyword',
      temperature: '0.3',
      timeout: '45',
    },
    {
      id: 'm2',
      label: 'GLM',
      model: 'glm-4',
      base_url: 'https://open.bigmodel.cn/api/paas/v4',
      api_key_configured: false,
      embedding_backend: 'keyword',
    },
  ],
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
  const wrapper = mount(AdminView, { global: { plugins: [pinia], stubs: { RouterLink: true } } })
  return { wrapper, pinia }
}

function buttonByText(wrapper: VueWrapper, text: string) {
  return wrapper.findAll('button').find((item) => item.text().includes(text))
}

beforeEach(() => {
  push.mockReset()
  mocks.analytics.mockReset().mockResolvedValue(analytics)
  mocks.todo.mockReset().mockResolvedValue({
    total: 2,
    incidents: { total: 1, items: [] },
    failed_runs: { total: 1, items: [] },
    config_risks: [],
  })
  mocks.users.mockReset().mockResolvedValue({ items: [account], total: 1, page: 1, page_size: 20 })
  mocks.setRole.mockReset().mockResolvedValue({ ...account, role: 'admin' })
  mocks.setStatus.mockReset().mockResolvedValue({ ...account, status: 'disabled' })
  mocks.deleteUser.mockReset().mockResolvedValue(null)
  mocks.audits.mockReset().mockResolvedValue({ items: [audit], total: 1, page: 1, page_size: 20 })
  mocks.auditFilters
    .mockReset()
    .mockResolvedValue({
      categories: [
        { key: 'account', label: '账号管理' },
        { key: 'runtime', label: '模型与 Agent' },
      ],
      actors: [{ id: 'u9', username: 'root' }],
    })
  mocks.auditExportUrl.mockReset().mockReturnValue('http://test/api/v1/admin/audit-logs/export')
  mocks.incidentOverview.mockReset().mockResolvedValue(incidentOverview)
  mocks.incidents.mockReset().mockResolvedValue([incident])
  mocks.resolveIncident
    .mockReset()
    .mockResolvedValue({ ...incident, status: 'resolved', resolved_at: '2026-11-06T12:00:00Z' })
  mocks.runtime.mockReset().mockResolvedValue(runtime)
  mocks.setRuntime.mockReset().mockResolvedValue(runtime)
  mocks.models.mockReset().mockResolvedValue({ models: runtime.models, active_model_id: 'm1' })
  mocks.createModel.mockReset().mockResolvedValue({ id: 'm3', label: 'New', model: 'gpt-4o' })
  mocks.updateModel.mockReset().mockResolvedValue({ id: 'm1', label: 'DeepSeek', model: 'gpt-4o' })
  mocks.deleteModel.mockReset().mockResolvedValue(null)
  mocks.activateModel.mockReset().mockResolvedValue({ id: 'm2', label: 'GLM', model: 'glm-4' })
  mocks.agents.mockReset().mockResolvedValue([
    {
      name: 'supervisor',
      label: '总调度',
      group: '编排',
      description: '识别用户意图',
      loaded: true,
      model_config: {},
    },
  ])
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

describe('后台面板路由', () => {
  it('账号面板只拉账号列表，不替总览白跑一遍分析接口', async () => {
    const { wrapper } = mountAdmin(null, 'accounts')
    await flushPromises()

    expect(wrapper.text()).toContain('账号与角色')
    expect(wrapper.text()).toContain('alice')
    expect(mocks.users).toHaveBeenCalledTimes(1)
    expect(mocks.analytics).not.toHaveBeenCalled()
  })

  it('模型与 Agent 面板显示参数表单与 Agent 清单', async () => {
    const { wrapper } = mountAdmin(null, 'runtime')
    await flushPromises()

    expect(wrapper.text()).toContain('模型')
    expect(wrapper.text()).toContain('DeepSeek')
    expect(wrapper.text()).toContain('GLM')
    expect(wrapper.text()).toContain('总调度')
  })

  it('模型卡片可切换激活与编辑', async () => {
    const { wrapper } = mountAdmin(null, 'runtime')
    await flushPromises()

    await buttonByText(wrapper, '添加模型')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('显示名')
  })

  it('模型与 Agent 面板不再显示工作流运行统计', async () => {
    const { wrapper } = mountAdmin(null, 'runtime')
    await flushPromises()

    // 工作流运行统计整块下线：管理员关心的是知识库索引与 Agent 清单，
    // workflow_runs 的五个状态计数看了也不指引任何动作
    expect(wrapper.text()).not.toContain('工作流运行统计')
  })

  it('接口读失败时不停在加载中，并弹提示', async () => {
    mocks.analytics.mockRejectedValue(new Error('看板 500'))
    const { wrapper, pinia } = mountAdmin()
    await flushPromises()

    expect(wrapper.text()).not.toContain('加载中')
    expect(wrapper.text()).toContain('总览读取失败')
    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('看板 500')
  })
})

describe('总览面板', () => {
  it('四线趋势带图例、摘要与区间切换', async () => {
    const { wrapper } = mountAdmin(null, 'overview')
    await flushPromises()

    expect(wrapper.text()).toContain('平台运行趋势')
    for (const label of ['登录成功', '登录失败', '新增账号', '咨询运行']) {
      expect(wrapper.text()).toContain(label)
    }
    // 摘要行：总量 + 环比；没有同期数据的线写「无同期数据」，不能算成 0%
    expect(wrapper.text()).toContain('23')
    expect(wrapper.text()).toContain('+15%')
    expect(wrapper.text()).toContain('无同期数据')
    expect(wrapper.text()).toContain('-20%')
    // 图是 SVG，四条线四条路径
    expect(wrapper.findAll('svg path').length).toBeGreaterThanOrEqual(4)
  })

  it('切到 30 天会按新窗口重新取数', async () => {
    const { wrapper } = mountAdmin(null, 'overview')
    await flushPromises()

    await buttonByText(wrapper, '近 30 天')!.trigger('click')
    await flushPromises()

    expect(mocks.analytics).toHaveBeenLastCalledWith(30)
  })

  it('运行质量给出四个数并画按天堆叠柱', async () => {
    const { wrapper } = mountAdmin(null, 'overview')
    await flushPromises()

    expect(wrapper.text()).toContain('运行质量')
    expect(wrapper.text()).toContain('83%')
    expect(wrapper.text()).toContain('42.5 秒')
    expect(wrapper.text()).toContain('平均耗时')
  })

  it('最近操作列出中文动作名与操作者，账号只留一条窄块', async () => {
    const { wrapper } = mountAdmin(null, 'overview')
    await flushPromises()

    expect(wrapper.text()).toContain('最近操作')
    expect(wrapper.text()).toContain('修改账号角色')
    expect(wrapper.text()).toContain('root')
    expect(wrapper.text()).toContain('账号总数')
    // 旧版的统计总览数字块与五张分布图都不该再出现
    expect(wrapper.text()).not.toContain('服务状态')
    expect(wrapper.text()).not.toContain('审计动作 Top')
    expect(wrapper.text()).not.toContain('工作流运行状态')
  })

  it('点最近操作跳到审计页', async () => {
    const { wrapper } = mountAdmin(null, 'overview')
    await flushPromises()

    await buttonByText(wrapper, '查看全部')!.trigger('click')
    expect(push).toHaveBeenCalledWith('/admin/audit')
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

describe('审计面板', () => {
  it('只列管理员操作，带中文动作名与分类', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    expect(wrapper.text()).toContain('管理员操作审计')
    expect(wrapper.text()).toContain('删除账号')
    expect(wrapper.text()).toContain('账号管理')
    expect(wrapper.text()).toContain('root')
    // 旧的折线图与失败记录块都不在了。表格里的 chevron 图标也是 svg，
    // 所以只在表格外查，否则会把展开箭头误当成图表
    expect(wrapper.text()).not.toContain('操作趋势')
    expect(wrapper.text()).not.toContain('失败与拒绝记录')
    expect(wrapper.findAll('svg').filter((item) => !item.element.closest('.audit-table'))).toHaveLength(0)
  })

  it('筛选条件转成接口参数，只看异常走 abnormal_only', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    const selects = wrapper.findAll('select')
    await selects[1].setValue('account')
    await selects[2].setValue('abnormal')
    await flushPromises()

    const calls = mocks.audits.mock.calls
    const lastCall = calls[calls.length - 1]
    expect(lastCall?.[2]).toMatchObject({ category: 'account', abnormal_only: true })
    expect(lastCall?.[2]?.result).toBeUndefined()
  })

  it('点一行展开请求编号，再点收起', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    await wrapper.find('tbody tr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('请求编号：req-1')

    await wrapper.find('tbody tr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('请求编号：req-1')
  })

  it('导出按钮把当前筛选条件带上', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    await wrapper.findAll('select')[2].setValue('success')
    await flushPromises()
    await buttonByText(wrapper, '导出 CSV')!.trigger('click')

    expect(mocks.auditExportUrl).toHaveBeenCalled()
    const urlCalls = mocks.auditExportUrl.mock.calls
    expect(urlCalls[urlCalls.length - 1]?.[0]).toMatchObject({ result: 'success' })
  })

  it('动作代号进得了查询，点筛选不会白点', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    // 这个框之前只绑了 v-model 没进 auditQuery，填了也没作用
    const input = wrapper.get('input[aria-label="动作代号"]')
    await input.setValue('delete_user')
    await buttonByText(wrapper, '筛选')!.trigger('click')
    await flushPromises()

    const calls = mocks.audits.mock.calls
    expect(calls[calls.length - 1]?.[2]).toMatchObject({ action: 'delete_user' })
  })

  it('重置把五个筛选项一次性清空并重新拉取', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    await wrapper.findAll('select')[1].setValue('account')
    await wrapper.get('input[aria-label="动作代号"]').setValue('delete_user')
    await flushPromises()

    await buttonByText(wrapper, '重置')!.trigger('click')
    await flushPromises()

    const calls = mocks.audits.mock.calls
    const query = calls[calls.length - 1]?.[2] ?? {}
    expect(query.action).toBeUndefined()
    expect(query.category).toBeUndefined()
    expect(query.abnormal_only).toBeUndefined()
    expect((wrapper.get('input[aria-label="动作代号"]').element as HTMLInputElement).value).toBe('')
  })

  it('没有填任何条件时重置按钮是禁用的', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    const range = wrapper.findAll('select')[0]
    await range.setValue('all')
    await flushPromises()
    expect(buttonByText(wrapper, '重置')!.attributes('disabled')).toBeDefined()
  })

  it('展开行带 is-open 标记，箭头跟着转', async () => {
    const { wrapper } = mountAdmin(null, 'audit')
    await flushPromises()

    expect(wrapper.find('.audit-row').classes()).not.toContain('is-open')
    await wrapper.find('.audit-row').trigger('click')
    await flushPromises()
    expect(wrapper.find('.audit-row').classes()).toContain('is-open')
    expect(wrapper.find('.audit-chevron').classes()).toContain('is-open')
  })
})

describe('运行时配置', () => {
  it('添加模型保存后调用接口并回显', async () => {
    const { wrapper, pinia } = mountAdmin(null, 'runtime')
    await flushPromises()

    await buttonByText(wrapper, '添加模型')!.trigger('click')
    await flushPromises()
    await wrapper.find('input[placeholder="例如 deepseek-chat"]').setValue('gpt-4o')
    await buttonByText(wrapper, '保存')!.trigger('click')
    await flushPromises()

    expect(mocks.createModel).toHaveBeenCalledWith(expect.objectContaining({ model: 'gpt-4o' }))
    expect(useToastStore(pinia).items.map((i) => i.text)).toContain('模型已添加')
  })

  it('点模型卡片切换激活模型', async () => {
    const { wrapper } = mountAdmin(null, 'runtime')
    await flushPromises()

    await wrapper.findAll('.tile-card')[1].trigger('click')
    await flushPromises()

    expect(mocks.activateModel).toHaveBeenCalledWith('m2')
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
    expect(mocks.analytics).not.toHaveBeenCalled()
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
