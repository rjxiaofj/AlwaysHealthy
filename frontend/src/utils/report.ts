import { reportApi } from '@/api'
import { tokens } from '@/api/client'
import { downloadBlob } from '@/utils/download'

export type ReportRef = { id: string; title: string }

export async function downloadReportMarkdown(report: ReportRef): Promise<void> {
  const response = await fetch(reportApi.exportUrl(report.id), {
    headers: { Authorization: `Bearer ${tokens.access}` },
  })
  if (!response.ok) throw new Error('导出失败')
  downloadBlob(await response.blob(), `${report.title}.md`)
}

export async function printReport(reportId: string): Promise<void> {
  // 先同步开窗拿引用：浏览器只在用户手势的同步调用栈里放行 window.open，
  // 放到 fetch 之后（异步回调里）会被弹窗拦截器挡住
  const win = window.open('', '_blank')
  if (!win) throw new Error('浏览器拦截了新窗口，请允许弹出窗口后重试')
  try {
    const response = await fetch(reportApi.printUrl(reportId), {
      headers: { Authorization: `Bearer ${tokens.access}` },
    })
    if (!response.ok) throw new Error('导出失败')
    win.document.write(await response.text())
    win.document.close()
    // document.write 是同步的，close 时文档已就绪；再监听 load 收不到事件。
    // 写完直接触发打印即可，等 300ms 让样式先应用
    setTimeout(() => win.print(), 300)
  } catch (error) {
    win.close()
    throw error
  }
}