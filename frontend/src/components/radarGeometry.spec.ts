import { describe, expect, it } from 'vitest'

import { buildRadar, nearestVertex } from '@/components/radarGeometry'

const dims = [
  { key: 'cardiovascular', label: '心血管', level: '高' },
  { key: 'metabolic', label: '代谢', level: '中' },
  { key: 'sleep', label: '睡眠与疲劳', level: '低' },
  { key: 'mental', label: '心理', level: '信息不足' },
  { key: 'lifestyle', label: '生活方式', level: '中' },
]

describe('雷达图几何', () => {
  it('维度数为 0 时返回空布局', () => {
    const layout = buildRadar([], { width: 400, height: 320 })
    expect(layout.axes).toHaveLength(0)
    expect(layout.polygon).toBe('')
  })

  it('五个维度各生成一个轴，等级映射成分值', () => {
    const layout = buildRadar(dims, { width: 400, height: 320 })
    expect(layout.axes).toHaveLength(5)
    const scores = layout.axes.map((a) => a.score)
    // 高 3 / 中 2 / 低 1 / 信息不足 0
    expect(scores).toEqual([3, 2, 1, 0, 2])
  })

  it('第一个维度落在正上方，信息不足塌到圆心', () => {
    const layout = buildRadar(dims, { width: 400, height: 320 })
    const first = layout.axes[0]
    // 正上方：x 与圆心一致，y 在圆心上侧
    expect(Math.abs(first.pointX - layout.cx)).toBeLessThan(0.5)
    expect(first.pointY).toBeLessThan(layout.cy)
    // 信息不足记 0 分，顶点就在圆心
    const unknown = layout.axes[3]
    expect(unknown.pointX).toBe(layout.cx)
    expect(unknown.pointY).toBe(layout.cy)
  })

  it('网格环是三档', () => {
    const layout = buildRadar(dims, { width: 400, height: 320 })
    expect(layout.rings.map((r) => r.value)).toEqual([1, 2, 3])
  })

  it('nearestVertex 命中最近的顶点', () => {
    const layout = buildRadar(dims, { width: 400, height: 320 })
    const target = layout.axes[2]
    expect(nearestVertex(layout.vertices, target.pointX, target.pointY)).toBe(2)
  })

  it('空顶点列表返回 null', () => {
    expect(nearestVertex([], 10, 10)).toBeNull()
  })
})
