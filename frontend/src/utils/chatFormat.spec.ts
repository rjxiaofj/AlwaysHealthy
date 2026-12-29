import { describe, expect, it } from 'vitest'

import { parseChatBlocks, parseChatSegments } from './chatFormat'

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

describe('parseChatBlocks', () => {
  it('空文本与纯空白行返回空数组', () => {
    expect(parseChatBlocks('')).toEqual([])
    expect(parseChatBlocks('  \n\n  ')).toEqual([])
  })

  it('区分普通段落、短横线与圆点列表项并解析加粗', () => {
    const raw = '**核心结论**：先观察。\n\n- **睡眠**：规律作息\n• **饮食**：少盐\n\n普通说明'
    expect(parseChatBlocks(raw)).toEqual([
      {
        type: 'paragraph',
        segments: [
          { text: '核心结论', bold: true },
          { text: '：先观察。', bold: false },
        ],
      },
      {
        type: 'list',
        segments: [
          { text: '睡眠', bold: true },
          { text: '：规律作息', bold: false },
        ],
      },
      {
        type: 'list',
        segments: [
          { text: '饮食', bold: true },
          { text: '：少盐', bold: false },
        ],
      },
      {
        type: 'paragraph',
        segments: [{ text: '普通说明', bold: false }],
      },
    ])
  })

  it('不解析 HTML 标签为富文本，恶意片段保留为纯文本分段', () => {
    const blocks = parseChatBlocks('- **要点**：<img src=x onerror=alert(1)>')
    expect(blocks).toEqual([
      {
        type: 'list',
        segments: [
          { text: '要点', bold: true },
          { text: '：<img src=x onerror=alert(1)>', bold: false },
        ],
      },
    ])
  })
})
