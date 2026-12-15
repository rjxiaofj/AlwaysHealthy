import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import ReportsView from '@/views/ReportsView.vue'

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  remove: vi.fn(),
  records: vi.fn(),
  createRecord: vi.fn(),
  deleteRecord: vi.fn(),
  filePreviewBlob: vi.fn(),
}))

vi.mock('@/api', () => ({
  reportApi: {
    list: mocks.list,
    remove: mocks.remove,
    records: mocks.records,
    createRecord: mocks.createRecord,
    deleteRecord: mocks.deleteRecord,
    filePreviewBlob: mocks.filePreviewBlob,
  },
}))
vi.mock('@/utils/report', () => ({
  downloadReportMarkdown: vi.fn(),
  printReport: vi.fn(),
}))

function mountReports() {
  return mount(ReportsView, {
    global: {
      plugins: [createPinia()],
      stubs: { RouterLink: { props: ['to'], template: '<a><slot /></a>' } },
    },
  })
}

const reports = [
  { id: 'r1', report_type: 'assessment', title: '健康评估报告 2026-12-01', created_at: '2026-12-01T08:00:00Z' },
  { id: 'r2', report_type: 'tracking', title: '阶段跟踪报告 2026-11-30', created_at: '2026-11-30T08:00:00Z' },
]

const record = {
  id: 'rec1',
  title: '2026 年 11 月体检',
  record_date: '2026-11-20',
  note: '社区医院年度体检',
  file_count: 2,
  parse_summary: '全部已识别',
  created_at: '',
  updated_at: '',
}

beforeEach(() => {
  mocks.list.mockReset().mockResolvedValue(reports)
  mocks.remove.mockReset().mockResolvedValue(null)
  mocks.records.mockReset().mockResolvedValue([record])
  mocks.createRecord.mockReset()
  mocks.deleteRecord.mockReset()
  mocks.filePreviewBlob.mockReset().mockResolvedValue(new Blob(['img'], { type: 'image/jpeg' }))
  vi.stubGlobal('confirm', vi.fn().mockReturnValue(true))
})

describe('报告中心', () => {
  it('系统报告按类型分组，仍能筛选与查看', async () => {
    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('系统报告')
    expect(wrapper.text()).toContain('健康评估报告 2026-12-01')
    expect(wrapper.text()).toContain('阶段跟踪报告 2026-11-30')

    const trackingFilter = wrapper.findAll('button').find((item) => item.text().startsWith('周期报告'))!
    await trackingFilter.trigger('click')
    expect(wrapper.text()).not.toContain('健康评估报告 2026-12-01')
  })

  it('我的上传按记录归档成卡片，卡片带文件数与识别状态', async () => {
    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('我的上传')
    expect(wrapper.text()).toContain('2026 年 11 月体检')
    expect(wrapper.text()).toContain('2 份文件')
    expect(wrapper.text()).toContain('全部已识别')
  })

  it('新建报告记录：标题为空拦下，填好后提交', async () => {
    mocks.createRecord.mockResolvedValue({ ...record, id: 'rec2' })
    const wrapper = mountReports()
    await flushPromises()

    const open = wrapper.findAll('button').find((item) => item.text() === '新建报告记录')!
    await open.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('检查日期')

    const submit = wrapper.findAll('button').find((item) => item.text() === '创建记录')!
    await submit.trigger('click')
    await flushPromises()
    expect(mocks.createRecord).not.toHaveBeenCalled()

    await wrapper.get('#record-title').setValue('新的体检记录')
    await submit.trigger('click')
    await flushPromises()
    expect(mocks.createRecord).toHaveBeenCalledWith({ title: '新的体检记录', record_date: expect.any(String), note: null })
  })

  it('没有记录时给新建入口，不伪装成加载失败', async () => {
    mocks.records.mockResolvedValue([])
    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('还没有报告记录')
  })

  it('系统报告为空时提示去评估，记录区仍可新建', async () => {
    mocks.list.mockResolvedValue([])
    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('还没有系统报告')
    expect(wrapper.text()).toContain('我的上传')
  })

  it('系统报告可删除，确认后调用删除接口并从列表移除', async () => {
    const wrapper = mountReports()
    await flushPromises()

    const deleteButtons = wrapper.findAll('button').filter((item) => item.text() === '删除')
    await deleteButtons[0].trigger('click')
    await flushPromises()

    expect(mocks.remove).toHaveBeenCalledWith('r1')
    expect(wrapper.text()).not.toContain('健康评估报告 2026-12-01')
  })

  it('读取失败给错误态与重试，不伪装成没有报告', async () => {
    mocks.list.mockRejectedValueOnce(new Error('报告服务超时'))
    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('报告读取失败')
    expect(wrapper.text()).toContain('报告服务超时')

    mocks.list.mockResolvedValue(reports)
    const retry = wrapper.findAll('button').find((item) => item.text() === '重试')!
    await retry.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('健康评估报告 2026-12-01')
  })
})
