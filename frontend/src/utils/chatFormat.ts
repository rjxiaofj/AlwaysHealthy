export interface ChatTextSegment {
  text: string
  bold: boolean
}

const BOLD_PATTERN = /\*\*([^*\n]+?)\*\*/g

/**
 * 把助手回复里的 `**加粗**` 切成安全分段数组，交由模板用 `<strong>` 渲染。
 * 不使用 v-html，避免把模型输出或用户文本当成 HTML 注入。
 */
export function parseChatSegments(raw: string): ChatTextSegment[] {
  const source = raw || ''
  if (!source) return []
  const segments: ChatTextSegment[] = []
  let cursor = 0
  BOLD_PATTERN.lastIndex = 0
  for (const match of source.matchAll(BOLD_PATTERN)) {
    const start = match.index ?? 0
    if (start > cursor) {
      segments.push({ text: source.slice(cursor, start), bold: false })
    }
    const content = match[1]
    if (content) {
      segments.push({ text: content, bold: true })
    }
    cursor = start + match[0].length
  }
  if (cursor < source.length) {
    segments.push({ text: source.slice(cursor), bold: false })
  }
  return segments
}
