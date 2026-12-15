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
  filePreviewBlob: vi.fn(),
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
    filePreviewBlob: mocks.filePreviewBlob,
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
  mocks.filePreviewBlob.mockReset().mockResolvedValue(new Blob(['img'], { type: 'image/jpeg' }))
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:preview-f2')
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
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

  it('文件列表给出大小与识别状态，图片经鉴权拉取缩略图并支持页内灯箱预览', async () => {
    const wrapper = mountRecord()
    await flushPromises()

    expect(wrapper.text()).toContain('体检报告.pdf')
    expect(wrapper.text()).toContain('2.0 MB')
    expect(wrapper.text()).toContain('化验单.jpg')
    expect(wrapper.text()).toContain('300 KB')
    expect(mocks.filePreviewBlob).toHaveBeenCalledWith('f2')
    expect(wrapper.find('img').attributes('src')).toBe('blob:preview-f2')

    // 点击缩略图打开页内灯箱弹窗
    await wrapper.find('button[aria-label="预览 化验单.jpg"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect(wrapper.find('[role="dialog"]').text()).toContain('化验单.jpg')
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

  it('进入存在待识别文件的记录时，自动在后台逐张识别并生成综合分析，且不展示「查看结果」按钮', async () => {
    mocks.recordDetail
      .mockResolvedValueOnce(detail({ files: [pendingFile], file_count: 1, parse_summary: '全部待识别' }))
      .mockResolvedValue(detail({ files: [{ ...pendingFile, parse_status: 'parsed' }], file_count: 1, parse_summary: '全部已识别' }))
    mocks.parseRecordFile.mockResolvedValue({ id: 'f3', parse_status: 'parsed', parse_message: '识别出 2 项指标' })
    mocks.analyzeRecord.mockResolvedValue({ summary: 'ok', sections: [] })
    const wrapper = mountRecord()
    await flushPromises()

    expect(wrapper.findAll('button').some((b) => b.text() === '查看结果')).toBe(false)
    expect(wrapper.findAll('button').some((b) => b.text() === 'AI 识别')).toBe(false)
    expect(mocks.parseRecordFile).toHaveBeenCalledWith('rec1', 'f3')
    expect(mocks.analyzeRecord).toHaveBeenCalledWith('rec1')
    expect(mocks.uploadRecordFile).not.toHaveBeenCalled()
  })

  it('AI 正在读取单份文件时显示局部遮罩层，左上角返回图标位于标题左侧', async () => {
    let resolveParse!: (val: unknown) => void
    mocks.recordDetail.mockResolvedValue(
      detail({ files: [pendingFile], file_count: 1, parse_summary: '全部待识别' }),
    )
    mocks.parseRecordFile.mockImplementation(
      () => new Promise((resolve) => { resolveParse = resolve }),
    )
    const wrapper = mountRecord()
    await flushPromises()

    // 识别尚未完成时，该文件行显示局部遮罩层
    expect(wrapper.find('.file-reading-mask').exists()).toBe(true)
    expect(wrapper.text()).toContain('AI 正在读取这份资料')
    // 返回按钮使用无 emoji 的图标链接，带有无障碍标签
    expect(wrapper.find('a[aria-label="返回报告中心"]').exists()).toBe(true)

    resolveParse({ id: 'f3', parse_status: 'parsed', parse_message: 'ok' })
    await flushPromises()
  })

  it('全部已识别但尚未生成综合分析时，全页只保留一个「开始 AI 分析」入口', async () => {
    mocks.recordDetail.mockResolvedValue(detail({ ai_analysis: null }))
    const wrapper = mountRecord()
    await flushPromises()

    const analyzeButtons = wrapper.findAll('[data-testid="ai-analyze-button"]')
    expect(analyzeButtons).toHaveLength(1)
    expect(analyzeButtons[0].text()).toBe('开始 AI 分析')
    expect(analyzeButtons[0].attributes('disabled')).toBeUndefined()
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
    expect(text).toContain('重新分析')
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

  it('多图识别过程中切页导致路由参数丢失时，仍使用原 recordId 识别完所有图片后再生成综合分析', async () => {
    const img1 = { ...imageFile, id: 'img1', original_filename: '1.jpeg', parse_status: 'pending' }
    const img2 = { ...imageFile, id: 'img2', original_filename: '2.jpeg', parse_status: 'pending' }
    const parsedImg1 = { ...img1, parse_status: 'parsed' }
    const parsedImg2 = { ...img2, parse_status: 'parsed' }

    const callOrder: string[] = []
    let resolveFirst!: () => void
    mocks.recordDetail
      .mockResolvedValueOnce(detail({ files: [img1, img2], ai_analysis: null }))
      .mockResolvedValueOnce(detail({ files: [parsedImg1, parsedImg2], ai_analysis: null }))

    mocks.parseRecordFile.mockImplementation((rid: string, fid: string) => {
      callOrder.push(`parse:${rid}:${fid}`)
      if (fid === 'img1') {
        return new Promise<void>((resolve) => {
          resolveFirst = resolve
        })
      }
      return Promise.resolve({ id: fid, parse_status: 'parsed' })
    })
    mocks.analyzeRecord.mockImplementation((rid: string) => {
      callOrder.push(`analyze:${rid}`)
      return Promise.resolve({ summary: 'ok', sections: [] })
    })

    const wrapper = mountRecord()
    await flushPromises()

    // 第一张图片识别中，用户切换路由离开当前页
    routeState.params = {}
    wrapper.unmount()

    resolveFirst()
    await flushPromises()

    expect(callOrder).toEqual(['parse:rec1:img1', 'parse:rec1:img2', 'analyze:rec1'])
  })

  it('过滤报告完整内容清单并在固定高度滚动容器内展示重点摘要，支持重试 unsupported 文件', async () => {
    const unsupportedImg = { ...imageFile, id: 'img3', original_filename: '模糊单.jpg', parse_status: 'unsupported' }
    mocks.recordDetail.mockResolvedValue(
      detail({
        files: [pdfFile, unsupportedImg],
        ai_analysis: {
          summary: '空腹血糖偏高，建议复查。',
          sections: [
            { heading: '报告完整内容清单', paragraphs: [], items: ['身高 170 cm'] },
            { heading: '重点关注与异常提醒', paragraphs: [], items: ['空腹血糖 7.2 mmol/L'] },
          ],
          metric_count: 1,
          profile_field_count: 0,
        },
      }),
    )
    mocks.parseRecordFile.mockResolvedValue({ id: 'img3', parse_status: 'parsed' })
    mocks.analyzeRecord.mockResolvedValue({ summary: 'ok', sections: [] })

    const wrapper = mountRecord()
    await flushPromises()

    const scrollBox = wrapper.find('[data-testid="ai-analysis-scroll"]')
    expect(scrollBox.exists()).toBe(true)
    expect(scrollBox.text()).toContain('重点关注与异常提醒')
    expect(scrollBox.text()).not.toContain('报告完整内容清单')

    await wrapper.find('[data-testid="ai-analyze-button"]').trigger('click')
    await flushPromises()
    expect(mocks.parseRecordFile).toHaveBeenCalledWith('rec1', 'img3')
  })
})
