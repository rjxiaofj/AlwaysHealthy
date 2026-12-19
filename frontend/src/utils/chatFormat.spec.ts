import { describe, expect, it } from 'vitest'

import { parseChatSegments } from './chatFormat'

describe('parseChatSegments', () => {
  it('普通文本保持单段非加粗', () => {
    expect(parseChatSegments('今天记得测血压')).toEqual([{ text: '今天记得测血压', bold: false }])
  })

  it('按成对星号切出加粗分段', () => {
    expect(parseChatSegments('上次血压 **138/88 mmHg**，建议 **少盐饮食**。')).toEqual([
      { text: '上次血压 ', bold: false },
      { text: '138/88 mmHg', bold: true },
      { text: '，建议 ', bold: false },
      { text: '少盐饮食', bold: true },
      { text: '。', bold: false },
    ])
  })

  it('未闭合星号保持原样，不吞字', () => {
    expect(parseChatSegments('正在流式输出 **重要结论')).toEqual([
      { text: '正在流式输出 **重要结论', bold: false },
    ])
  })

  it('跨行时各自正确分段并保留换行', () => {
    expect(parseChatSegments('**总体风险：低**\n- **建议**：保持作息')).toEqual([
      { text: '总体风险：低', bold: true },
      { text: '\n- ', bold: false },
      { text: '建议', bold: true },
      { text: '：保持作息', bold: false },
    ])
  })
})
