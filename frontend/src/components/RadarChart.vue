<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue'

import { buildRadar, nearestVertex, type RadarAxisInput } from '@/components/radarGeometry'

// 五维风险雷达图：手写 SVG。禁 echarts（规则写死），且这里只要「多边形 + 网格 + 悬停」三样。
// 等级只是画图刻度，风险高低由后端决定，前端不改判定。
const props = defineProps<{ dimensions: RadarAxisInput[] }>()

// 高度不写死，按容器宽算：宽高比约 1.4:1，最矮 220px，避免窄屏被压成一条线
const RATIO = 1.4
const MIN_HEIGHT = 220
const holder = ref<HTMLDivElement | null>(null)
const width = ref(0)
const height = ref(280)
const active = ref<number | null>(null)
const fillId = `radar-fill-${useId()}`

let observer: ResizeObserver | null = null

onMounted(() => {
  const element = holder.value
  if (!element) return
  width.value = element.clientWidth
  height.value = Math.max(MIN_HEIGHT, Math.round(element.clientWidth / RATIO))
  observer = new ResizeObserver((entries) => {
    const next = entries[0]?.contentRect.width ?? 0
    if (next > 0) {
      width.value = next
      height.value = Math.max(MIN_HEIGHT, Math.round(next / RATIO))
    }
  })
  observer.observe(element)
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
})

// 尺寸没测到之前不画。原来 width || 420 拿 420 当兜底，390 宽的手机上
// 会先按 420 画出图形，直接把容器撑破，页面右侧被裁掉
const measured = computed(() => width.value > 0)

const layout = computed(() =>
  buildRadar(props.dimensions, { width: width.value, height: height.value }),
)
const hovered = computed(() => (active.value === null ? null : layout.value.axes[active.value] ?? null))

// 提示框贴着顶点，靠边时拉回容器内，顶部不够高就翻到下方
const tooltipStyle = computed(() => {
  const axis = hovered.value
  if (!axis) return {}
  const half = 80
  const left = Math.min(Math.max(axis.pointX, half), Math.max(layout.value.cx * 2 - half, half))
  const above = axis.pointY >= 70
  return {
    left: `${left}px`,
    top: `${axis.pointY + (above ? -12 : 12)}px`,
    transform: above ? 'translate(-50%, -100%)' : 'translate(-50%, 0)',
  }
})

function handleMove(event: PointerEvent) {
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  active.value = nearestVertex(layout.value.vertices, event.clientX - rect.left, event.clientY - rect.top)
}
</script>

<template>
  <div
    ref="holder"
    class="relative w-full"
    :style="{ height: `${height}px` }"
    @pointermove="handleMove"
    @pointerleave="active = null"
  >
    <svg
      v-if="measured && layout.axes.length"
      class="block mx-auto max-w-full"
      :width="layout.cx * 2"
      :height="height"
      :viewBox="`0 0 ${layout.cx * 2} ${height}`"
      preserveAspectRatio="xMidYMid meet"
      role="img"
      aria-label="五维风险雷达图"
    >
      <defs>
        <linearGradient :id="fillId" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="currentColor" stop-opacity="0.34" />
          <stop offset="100%" stop-color="currentColor" stop-opacity="0.08" />
        </linearGradient>
      </defs>

      <!-- 网格环 -->
      <path v-for="ring in layout.rings" :key="`ring-${ring.value}`" class="radar-ring" :d="ring.path" />

      <!-- 轴线 -->
      <line
        v-for="axis in layout.axes"
        :key="`axis-${axis.key}`"
        class="radar-axis-line"
        :x1="layout.cx"
        :y1="layout.cy"
        :x2="axis.axisX"
        :y2="axis.axisY"
      />

      <!-- 数据多边形 -->
      <path :d="layout.polygon" :fill="`url(#${fillId})`" class="radar-area" />
      <path :d="layout.polygon" class="radar-outline" />

      <!-- 顶点 -->
      <circle
        v-for="(axis, index) in layout.axes"
        :key="`pt-${axis.key}`"
        class="radar-dot"
        :class="{ 'is-active': active === index }"
        :cx="axis.pointX"
        :cy="axis.pointY"
        :r="active === index ? 5 : 3.4"
      />

      <!-- 维度标签 -->
      <text
        v-for="axis in layout.axes"
        :key="`label-${axis.key}`"
        class="radar-label"
        :x="axis.labelX"
        :y="axis.labelY"
        :text-anchor="axis.anchor"
        dominant-baseline="middle"
      >
        {{ axis.label }}
      </text>
    </svg>

    <p v-else class="absolute inset-0 flex items-center justify-center text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
      暂无可画的维度数据
    </p>

    <div v-if="hovered" class="chart-tooltip" :style="tooltipStyle">
      <p class="chart-tooltip-title">{{ hovered.label }}</p>
      <p class="chart-tooltip-value">
        风险 {{ hovered.level }}<span class="chart-tooltip-unit">· {{ hovered.score }}/3 档</span>
      </p>
      <p v-if="hovered.detail" class="chart-tooltip-detail">{{ hovered.detail }}</p>
    </div>
  </div>
</template>

<style scoped>
div {
  color: var(--color-text-primary);
}

.radar-ring {
  fill: none;
  stroke: var(--color-border);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.radar-axis-line {
  stroke: var(--color-border);
  stroke-width: 1;
}

.radar-area {
  stroke: none;
}

.radar-outline {
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linejoin: round;
}

.radar-dot {
  fill: currentColor;
  transition: r 120ms ease;
}

.radar-label {
  fill: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 500;
}

.chart-tooltip {
  position: absolute;
  transform: translate(-50%, -100%);
  padding: 6px 10px;
  border-radius: 10px;
  border: 1px solid var(--color-border);
  background: var(--color-surface-glass-strong);
  
  box-shadow: 0 8px 22px var(--color-shadow);
  pointer-events: none;
  white-space: nowrap;
  max-width: 220px;
}

.chart-tooltip-title {
  font-size: 11px;
  color: var(--color-text-tertiary);
}

.chart-tooltip-value {
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.chart-tooltip-unit {
  margin-left: 4px;
  font-size: 11px;
  font-weight: 400;
  color: var(--color-text-secondary);
}

.chart-tooltip-detail {
  margin-top: 2px;
  font-size: 11px;
  color: var(--color-text-secondary);
  white-space: normal;
}
</style>
