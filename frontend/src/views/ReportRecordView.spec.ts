import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import ReportRecordView from '@/views/ReportRecordView.vue'

/**
 * 报告记录详情是一个归档袋：能改标题、能传文件、能把散落在个人中心的旧文件挂进来。
 * 这里钉住三件事：读失败不能伪装成空记录、文件操作前必须二次确认、删除记录后回列表。
 */
const mocks = vi.hoisted(() => ({
  recordDetail: vi.fn(),
  updateRecord: vi.fn(),
  deleteRecord: vi.fn(),
  uploadRecordFile: vi.fn(),
  attachRecordFile: vi.fn(),
  detachRecordFile: vi.fn(),
  filePreviewUrl: vi.fn(),
  files: vi.fn(),
  reparseFile: vi.fn(),
  deleteFile: vi.fn(),
  parseRecordFile: vi.fn(),
  analyzeRecord: vi.fn(),
  clearRecordAnalysis: vi.fn(),
  extracted: vi.fn(),
}))

const routeState = vi.hoisted(() => ({ params: { id: 'rec1' } as Record<string, unknown> }))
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
  reportApi: {
    recordDetail: mocks.recordDetail,
    updateRecord: mocks.updateRecord,
    deleteRecord: mocks.deleteRecord,
    uploadRecordFile: mocks.uploadRecordFile,
    attachRecordFile: mocks.attachRecordFile,
    detachRecordFile: mocks.detachRecordFile,
    filePreviewUrl: mocks.filePreviewUrl,
    parseRecordFile: mocks.parseRecordFile,
    analyzeRecord: mocks.analyzeRecord,
    clearRecordAnalysis: mocks.clearRecordAnalysis,
  },
  profileApi: {
    files: mocks.files,
    reparseFile: mocks.reparseFile,
    deleteFile: mocks.deleteFile,
    extracted: mocks.extracted,
  },
}))

function mountRecord() {
  return mount(ReportRecordView, {
    global: {
      plugins: [createPinia()],
      stubs: { RouterLink: { props: ['to'], template: '<a><slot /></a>' } },
    },
  })
}

const pdfFile = {
  id: 'f1',
  original_filename: '体检报告.pdf',
  mime_type: 'application/pdf',
  file_size: 2 * 1024 * 1024,
  parse_status: 'parsed',
  created_at: '2026-11-20T08:00:00Z',
  report_record_id: 'rec1',
}

const imageFile = {
  id: 'f2',
  original_filename: '化验单.jpg',
  mime_type: 'image/jpeg',
  file_size: 300 * 1024,
  parse_status: 'parsed',
  created_at: '2026-11-20T08:10:00Z',
  report_record_id: 'rec1',
}

function detail(overrides: Record<string, unknown> = {}) {
  return {
    id: 'rec1',
    title: '2026 年 11 月体检',
    record_date: '2026-11-20',
    note: '社区医院年度体检',
    file_count: 2,
    parse_summary: '全部已识别',
    created_at: '2026-11-20T08:00:00Z',
    updated_at: '2026-11-20T08:00:00Z',
    files: [pdfFile, imageFile],
    ai_analysis: null,
    ai_analyzed_at: null,
    ...overrides,
  }
}

beforeEach(() => {
  routeState.params = { id: 'rec1' }
  mocks.recordDetail.mockReset().mockResolvedValue(detail())
  mocks.updateRecord.mockReset()
  mocks.deleteRecord.mockReset()
  mocks.uploadRecordFile.mockReset()
  mocks.attachRecordFile.mockReset()
  mocks.detachRecordFile.mockReset()
  mocks.filePreviewUrl.mockReset().mockReturnValue('/api/v1/files/f2/preview')
  mocks.files.mockReset().mockResolvedValue([])
  mocks.reparseFile.mockReset()
  mocks.deleteFile.mockReset()
  mocks.parseRecordFile.mockReset()
  mocks.analyzeRecord.mockReset()
  mocks.clearRecordAnalysis.mockReset()
  mocks.extracted.mockReset()
  vi.stubGlobal('confirm', vi.fn().mockReturnValue(true))
})

describe('报告记录详情', () => {
  it('显示标题、检查日期、文件数与识别状态', async () => {
    const wrapper = mountRecord()
    await flushPromises()

    expect(wrapper.text()).toContain('2026 年 11 月体检')
    expect(wrapper.text()).toContain('检查日期 2026-11-20')
    expect(wrapper.text()).toContain('2 份文件')
    expect(wrapper.text()).toContain('全部已识别')
    expect(wrapper.text()).toContain('社区医院年度体检')
  })

  it('文件列表给出大小与识别状态，图片走缩略图', async () => {
    const wrapper = mountRecord()
    await flushPromises()

    expect(wrapper.text()).toContain('体检报告.pdf')
    expect(wrapper.text()).toContain('2.0 MB')
    expect(wrapper.text()).toContain('化验单.jpg')
    expect(wrapper.text()).toContain('300 KB')
    expect(mocks.filePreviewUrl).toHaveBeenCalledWith('f2')
    expect(wrapper.find('img').attributes('src')).toBe('/api/v1/files/f2/preview')
  })

  it('读取失败给错误态与重试，不伪装成记录不存在', async () => {
    mocks.recordDetail.mockRejectedValueOnce(new Error('记录服务超时'))
    const wrapper = mountRecord()
    await flushPromises()

    expect(wrapper.text()).toContain('记录读取失败')
    expect(wrapper.text()).toContain('记录服务超时')

    mocks.recordDetail.mockResolvedValue(detail())
    const retry = wrapper.findAll('button').find((item) => item.text() === '重试')!
    await retry.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('2026 年 11 月体检')
  })

  it('没有文件时给空状态，不显示空列表', async () => {
    mocks.recordDetail.mockResolvedValue(detail({ files: [], file_count: 0, parse_summary: '' }))
    const wrapper = mountRecord()
    await flushPromises()

    expect(wrapper.text()).toContain('这条记录还没有文件')
  })

  it('编辑信息：标题为空拦下，填好后提交', async () => {
    mocks.updateRecord.mockResolvedValue(detail({ title: '十一月体检' }))
    const wrapper = mountRecord()
    await flushPromises()

    await wrapper.findAll('button').find((item) => item.text() === '编辑信息')!.trigger('click')
    const titleInput = wrapper.find('input[maxlength="128"]')
    await titleInput.setValue('   ')
    await wrapper.findAll('button').find((item) => item.text() === '保存')!.trigger('click')
    await flushPromises()
    expect(mocks.updateRecord).not.toHaveBeenCalled()

    await titleInput.setValue('十一月体检')
    await wrapper.findAll('button').find((item) => item.text() === '保存')!.trigger('click')
    await flushPromises()
    expect(mocks.updateRecord).toHaveBeenCalledWith('rec1', {
      title: '十一月体检',
      record_date: '2026-11-20',
      note: '社区医院年度体检',
    })
    expect(wrapper.text()).toContain('十一月体检')
  })

  it('从已有资料归档：只列未归档的文件', async () => {
    mocks.files.mockResolvedValue([
      { ...pdfFile, id: 'f9', original_filename: '散落的旧报告.pdf', report_record_id: null },
      { ...pdfFile, id: 'f8', original_filename: '别的记录里的.pdf', report_record_id: 'rec2' },
      { ...pdfFile, id: 'f1', original_filename: '体检报告.pdf', report_record_id: 'rec1' },
    ])
    mocks.attachRecordFile.mockResolvedValue(detail())
    const wrapper = mountRecord()
    await flushPromises()

    await wrapper.findAll('button').find((item) => item.text() === '从已有资料归档')!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('散落的旧报告.pdf')
    expect(wrapper.text()).not.toContain('别的记录里的.pdf')

    await wrapper.findAll('button').find((item) => item.text() === '归档')!.trigger('click')
    await flushPromises()
    expect(mocks.attachRecordFile).toHaveBeenCalledWith('rec1', 'f9')
  })

  it('移出文件要确认，取消就不发请求', async () => {
    const wrapper = mountRecord()
    await flushPromises()

    vi.stubGlobal('confirm', vi.fn().mockReturnValue(false))
    await wrapper.findAll('button').find((item) => item.text() === '移出')!.trigger('click')
    await flushPromises()
    expect(mocks.detachRecordFile).not.toHaveBeenCalled()
  })

  it('删除记录后回报告中心', async () => {
    mocks.deleteRecord.mockResolvedValue(null)
    const wrapper = mountRecord()
    await flushPromises()

    await wrapper.findAll('button').find((item) => item.text() === '删除记录')!.trigger('click')
    await flushPromises()
    expect(mocks.deleteRecord).toHaveBeenCalledWith('rec1')
    expect(push).toHaveBeenCalledWith('/reports')
  })
})

/**
 * 上传与识别彻底分开：
 * 1) 上传立即返回 pending，不再等模型；
 * 2) 识别是单独按钮触发的动作；
 * 3) 分析结果从记录上读，不会因为刷新或重新识别被冲掉。
 */
describe('先上传、后识别、再分析', () => {
  const pendingFile = {
    id: 'f3',
    original_filename: '新体检单.pdf',
    mime_type: 'application/pdf',
    file_size: 1024 * 1024,
    parse_status: 'pending',
    created_at: '2026-12-13T08:00:00Z',
    report_record_id: 'rec1',
  }

  it('待识别文件不展示逐张「AI 识别」按钮，提供一键「AI 分析」按钮', async () => {
    mocks.recordDetail.mockResolvedValue(
      detail({ files: [pendingFile], file_count: 1, parse_summary: '全部待识别' }),
    )
    const wrapper = mountRecord()
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('待识别')
    expect(wrapper.findAll('button').some((b) => b.text() === 'AI 识别')).toBe(false)
    expect(wrapper.find('[data-testid="ai-analyze-button"]').text()).toBe('AI 分析')
  })

  it('点「AI 分析」自动先识别全部待识别文件，再调综合分析接口', async () => {
    mocks.recordDetail
      .mockResolvedValueOnce(detail({ files: [pendingFile], file_count: 1, parse_summary: '全部待识别' }))
      .mockResolvedValue(detail({ files: [{ ...pendingFile, parse_status: 'parsed' }], file_count: 1, parse_summary: '全部已识别' }))
    mocks.parseRecordFile.mockResolvedValue({ id: 'f3', parse_status: 'parsed', parse_message: '识别出 2 项指标' })
    mocks.analyzeRecord.mockResolvedValue({ summary: 'ok', sections: [] })
    const wrapper = mountRecord()
    await flushPromises()

    await wrapper.find('[data-testid="ai-analyze-button"]').trigger('click')
    await flushPromises()

    expect(mocks.parseRecordFile).toHaveBeenCalledWith('rec1', 'f3')
    expect(mocks.analyzeRecord).toHaveBeenCalledWith('rec1')
    expect(mocks.uploadRecordFile).not.toHaveBeenCalled()
  })

  it('待识别文件也可直接点击「AI 分析」一键全部分析（不再禁用）', async () => {
    mocks.recordDetail.mockResolvedValue(
      detail({ files: [pendingFile], file_count: 1, parse_summary: '全部待识别' }),
    )
    const wrapper = mountRecord()
    await flushPromises()

    const analyze = wrapper.find('[data-testid="ai-analyze-button"]')
    expect(analyze.exists()).toBe(true)
    expect(analyze.attributes('disabled')).toBeUndefined()
  })

  it('已有分析时渲染摘要与小节，不是每次打开重算', async () => {
    mocks.recordDetail.mockResolvedValue(
      detail({
        ai_analysis: {
          summary: '本次资料共 2 项指标，收缩压偏高。',
          sections: [
            { heading: '需要关注的指标', paragraphs: ['收缩压 150 mmHg 高于常见参考范围。'], items: ['复查血压'] },
          ],
          metric_count: 2,
          profile_field_count: 1,
          generated_at: '2026-12-13T08:30:00Z',
        },
        ai_analyzed_at: '2026-12-13T08:30:00Z',
      }),
    )
    const wrapper = mountRecord()
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('本次资料共 2 项指标，收缩压偏高。')
    expect(text).toContain('需要关注的指标')
    expect(text).toContain('收缩压 150 mmHg')
    expect(text).toContain('复查血压')
    expect(text).toContain('2 项指标')
    expect(text).toContain('重新 AI 分析')
    // 只读快照，不该在挂载时自动调分析接口
    expect(mocks.analyzeRecord).not.toHaveBeenCalled()
  })

  it('点「AI 分析」调接口并刷新记录', async () => {
    mocks.recordDetail.mockResolvedValue(
      detail({
        ai_analysis: null,
      }),
    )
    mocks.analyzeRecord.mockResolvedValue({ summary: 'ok', sections: [] })
    const wrapper = mountRecord()
    await flushPromises()

    await wrapper.find('[data-testid="ai-analyze-button"]').trigger('click')
    await flushPromises()

    expect(mocks.analyzeRecord).toHaveBeenCalledWith('rec1')
  })

  it('清除分析只清结果，不动文件', async () => {
    mocks.recordDetail.mockResolvedValue(
      detail({
        ai_analysis: { summary: '旧分析', sections: [], metric_count: 1 },
        ai_analyzed_at: '2026-12-13T08:30:00Z',
      }),
    )
    mocks.clearRecordAnalysis.mockResolvedValue(null)
    const wrapper = mountRecord()
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text() === '清除')!.trigger('click')
    await flushPromises()

    expect(mocks.clearRecordAnalysis).toHaveBeenCalledWith('rec1')
    expect(mocks.deleteFile).not.toHaveBeenCalled()
  })

  it('上传后提示去点识别，而不是假装已经识别完', async () => {
    const wrapper = mountRecord()
    await flushPromises()
    mocks.uploadRecordFile.mockResolvedValue({ id: 'f9', original_filename: 'a.pdf', parse_status: 'pending', parse_message: null })

    const input = wrapper.find('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [new File(['%PDF'], 'a.pdf', { type: 'application/pdf' })] })
    await input.trigger('change')
    await flushPromises()

    expect(mocks.uploadRecordFile).toHaveBeenCalled()
    expect(mocks.parseRecordFile).not.toHaveBeenCalled()
  })
})
