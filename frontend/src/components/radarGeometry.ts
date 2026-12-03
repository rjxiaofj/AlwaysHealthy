/**
 * 五维风险雷达图的几何计算。
 *
 * 和趋势图一样，禁 echarts（规则里写死），手写 SVG。把「等级 → 分值 → 屏幕坐标」这件事
 * 算成纯数据，组件只负责拼 SVG，所以能单独写单测。
 *
 * 关键边界：等级到分值只是「画图用的刻度」，不重算任何风险。风险判定一律在后端规则引擎，
 * 前端只把后端给的等级映射到一个可画的分值上，绝不在这里改变谁高谁低的结论。
 */

export interface RadarAxisInput {
  key: string
  label: string
  level: string
  detail?: string
}

export interface RadarAxisLayout {
  key: string
  label: string
  level: string
  detail: string
  /** 该维度的分值（0-3），仅用于画图 */
  score: number
  /** 轴线端点（从圆心指向该维） */
  axisX: number
  axisY: number
  /** 数据顶点 */
  pointX: number
  pointY: number
  /** 维度标签位置与对齐方式 */
  labelX: number
  labelY: number
  anchor: 'start' | 'middle' | 'end'
}

export interface RadarRing {
  /** 网格环的 path d */
  path: string
  /** 该环代表的分值 */
  value: number
}

export interface RadarLayout {
  cx: number
  cy: number
  radius: number
  rings: RadarRing[]
  axes: RadarAxisLayout[]
  /** 数据多边形 path d */
  polygon: string
  /** 数据顶点（按轴顺序），供悬停命中 */
  vertices: { x: number; y: number; index: number }[]
}

/** 等级 → 分值。信息不足记 0（塌到圆心），低/中/高依次 1/2/3。 */
export const LEVEL_SCORE: Record<string, number> = {
  低: 1,
  中: 2,
  高: 3,
  信息不足: 0,
}

const MAX_SCORE = 3

function levelScore(level: string): number {
  return LEVEL_SCORE[level] ?? 0
}

const round = (value: number): number => Math.round(value * 1e3) / 1e3

/** 从正上方开始，顺时针均分。第一个维度落在 12 点方向。 */
function angleFor(index: number, count: number): number {
  return -Math.PI / 2 + (index * 2 * Math.PI) / count
}

function pointOn(cx: number, cy: number, radius: number, angle: number): { x: number; y: number } {
  return { x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) }
}

export function buildRadar(input: readonly RadarAxisInput[], size: { width: number; height: number }): RadarLayout {
  const width = Math.max(0, size.width)
  const height = Math.max(0, size.height)
  const cx = width / 2
  const cy = height / 2
  // 留出标签的位置：四周各让出一块，短边决定半径
  const padding = 48
  const radius = Math.max(0, Math.min(width, height) / 2 - padding)
  const count = input.length

  const empty: RadarLayout = { cx, cy, radius, rings: [], axes: [], polygon: '', vertices: [] }
  if (!count || radius <= 4) return empty

  // 网格环：三档，对应分值 1/2/3
  const rings: RadarRing[] = []
  for (let level = 1; level <= MAX_SCORE; level += 1) {
    const ringRadius = (radius * level) / MAX_SCORE
    const pts = Array.from({ length: count }, (_, index) => pointOn(cx, cy, ringRadius, angleFor(index, count)))
    const path = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${round(p.x)} ${round(p.y)}`).join(' ') + ' Z'
    rings.push({ path, value: level })
  }

  const axes: RadarAxisLayout[] = input.map((axis, index) => {
    const angle = angleFor(index, count)
    const score = Math.min(levelScore(axis.level), MAX_SCORE)
    const edge = pointOn(cx, cy, radius, angle)
    const vertex = pointOn(cx, cy, (radius * score) / MAX_SCORE, angle)
    // 标签再往外一点，并超出半径落位
    const label = pointOn(cx, cy, radius + 18, angle)
    // 依 cos 判断左右对齐，避免中间维度标签重叠
    const cos = Math.cos(angle)
    const anchor: 'start' | 'middle' | 'end' = cos > 0.3 ? 'start' : cos < -0.3 ? 'end' : 'middle'
    return {
      key: axis.key,
      label: axis.label,
      level: axis.level,
      detail: axis.detail || '',
      score,
      axisX: round(edge.x),
      axisY: round(edge.y),
      pointX: round(vertex.x),
      pointY: round(vertex.y),
      labelX: round(label.x),
      labelY: round(label.y),
      anchor,
    }
  })

  const polygon =
    axes.map((axis, i) => `${i === 0 ? 'M' : 'L'} ${axis.pointX} ${axis.pointY}`).join(' ') + ' Z'
  const vertices = axes.map((axis, index) => ({ x: axis.pointX, y: axis.pointY, index }))

  return { cx, cy, radius, rings, axes, polygon, vertices }
}

/** 鼠标位置离哪个维度顶点最近（用平方距离省一次开方）。空图返回 null。 */
export function nearestVertex(vertices: readonly { x: number; y: number }[], mouseX: number, mouseY: number): number | null {
  if (!vertices.length) return null
  let best = 0
  let bestDist = Infinity
  for (let index = 0; index < vertices.length; index += 1) {
    const dx = vertices[index].x - mouseX
    const dy = vertices[index].y - mouseY
    const dist = dx * dx + dy * dy
    if (dist < bestDist) {
      best = index
      bestDist = dist
    }
  }
  return best
}
