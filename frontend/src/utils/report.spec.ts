import { afterEach, describe, expect, it, vi } from 'vitest'

import { downloadReportMarkdown, printReport } from '@/utils/report'

const mocks = vi.hoisted(() => ({ downloadBlob: vi.fn() }))

vi.mock('@/api/client', () => ({ tokens: { access: 'access-token' } }))
vi.mock('@/api', () => ({
  reportApi: {
    exportUrl: (id: string) => `http://api.test/api/v1/reports/${id}/export`,
    printUrl: (id: string) => `http://api.test/api/v1/reports/${id}/print`,
  },
}))
vi.mock('@/utils/download', () => ({ downloadBlob: mocks.downloadBlob }))

const report = { id: 'r1', title: '健康评估报告' }

afterEach(() => {
  vi.restoreAllMocks()
  mocks.downloadBlob.mockReset()
})

describe('报告导出', () => {
  it('下载带鉴权头，文件名用报告标题', async () => {
    const blob = new Blob(['# report'])
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, blob: async () => blob })
    vi.stubGlobal('fetch', fetchMock)

    await downloadReportMarkdown(report)

    expect(fetchMock).toHaveBeenCalledWith(
      'http://api.test/api/v1/reports/r1/export',
      { headers: { Authorization: 'Bearer access-token' } },
    )
    expect(mocks.downloadBlob).toHaveBeenCalledWith(blob, '健康评估报告.md')
  })

  it('打印先同步开窗，再写入打印 HTML 并触发打印', async () => {
    const write = vi.fn()
    const close = vi.fn()
    const print = vi.fn()
    vi.spyOn(window, 'open').mockReturnValue({
      document: { write, close },
      print,
    } as unknown as Window)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => '<html>报告</html>' }))
    vi.useFakeTimers()

    await printReport('r1')
    expect(write).toHaveBeenCalledWith('<html>报告</html>')
    expect(close).toHaveBeenCalled()

    vi.advanceTimersByTime(300)
    expect(print).toHaveBeenCalled()
    vi.useRealTimers()
  })

  it('弹窗被拦截时给可读提示，不静默', async () => {
    vi.spyOn(window, 'open').mockReturnValue(null)

    await expect(printReport('r1')).rejects.toThrow('浏览器拦截了新窗口')
  })
})