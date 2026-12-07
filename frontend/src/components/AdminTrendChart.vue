<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

// 管理看板的多线趋势图。四条线共用一份日期轴，点图例可以临时藏起某条线：
// 登录失败与咨询运行的量级差很多，叠在一起看时小值那条会被压平，
// 藏掉大值线才能看清它的形状。藏起来的线不参与 y 轴取值，避免为了它把刻度拉高。
const props = defineProps<{
  series: { name: string; color: string; points: { date: string; count: number }[] }[]
}>()

const HEIGHT = 232
const PAD = { left: 36, right: 14, top: 16, bottom: 26 }

const holder = ref<HTMLDivElement | null>(null)
const width = ref(0)
const active = ref<number | null>(null)
const hidden = ref<Set<string>>(new Set())
let observer: ResizeObserver | null = null

onMounted(() => {
  const element = holder.value
  if (!element) return
  width.value = element.clientWidth
  observer = new ResizeObserver((entries) => {
    const next = entries[0]?.contentRect.width ?? 0
    if (next > 0) width.value = next
  })
  observer.observe(element)
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
})

const labels = computed(() => props.series[0]?.points.map((point) => point.date) ?? [])

const visible = computed(() => props.series.filter((item) => !hidden.value.has(item.name)))

// 至少给 4 的刻度：全是 0 或只有一两个点时不至于整张图贴着底边
const yMax = computed(() => {
  const peak = Math.max(
    0,
    ...visible.value.flatMap((item) => item.points.map((point) => point.count)),
  )
  const nice = peak <= 4 ? 4 : Math.ceil(peak / 4) * 4
  return nice
})

const plotW = computed(() => Math.max(120, (width.value || 480) - PAD.left - PAD.right))
const plotH = HEIGHT - PAD.top - PAD.bottom
const baseY = PAD.top + plotH

function xOf(index: number): number {
  const count = labels.value.length
  if (count <= 1) return PAD.left + plotW.value / 2
  return PAD.left + (plotW.value * index) / (count - 1)
}

const gridLines = computed(() =>
  Array.from({ length: 5 }, (_, index) => {
    const value = Math.round((yMax.value * index) / 4)
    return { value, y: baseY - (plotH * index) / 4 }
  }),
)

function yOf(count: number): number {
  return baseY - (plotH * count) / yMax.value
}

const paths = computed(() =>
  visible.value.map((item) => ({
    ...item,
    d: item.points
      .map((point, index) => `${index === 0 ? 'M' : 'L'}${xOf(index)},${yOf(point.count)}`)
      .join(' '),
  })),
)

// x 轴标签在 30 天时不能全画，挤成一团；按可用宽度决定隔几个画一个
const labelStep = computed(() => {
  const count = labels.value.length
  if (count <= 8) return 1
  const budget = Math.max(3, Math.floor(plotW.value / 64))
  return Math.ceil(count / budget)
})

const hoveredIndex = computed(() => active.value)
const tooltipLeft = computed(() => {
  if (active.value === null) return 0
  const x = xOf(active.value)
  return Math.min(Math.max(x, 84), Math.max(plotW.value + PAD.left - 84, 84))
})

function handleMove(event: PointerEvent) {
  const count = labels.value.length
  if (!count) return
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const x = event.clientX - rect.left
  const step = count > 1 ? plotW.value / (count - 1) : plotW.value
  const index = Math.round((x - PAD.left) / (step || 1))
  active.value = Math.min(count - 1, Math.max(0, index))
}

function shortDate(value: string): string {
  const parts = value.split('-')
  return parts.length === 3 ? `${Number(parts[1])}/${Number(parts[2])}` : value
}

function toggle(name: string) {
  const next = new Set(hidden.value)
  // 全部藏掉就等于空白图，留最后一条可见
  if (next.has(name)) next.delete(name)
  else if (visible.value.length > 1) next.add(name)
  hidden.value = next
}
</script>

<template>
  <div>
    <div class="mb-3 flex flex-wrap items-center gap-2">
      <button
        v-for="item in series"
        :key="item.name"
        type="button"
        class="flex items-center gap-1.5 rounded-full px-2 py-1 text-[11px] transition-opacity"
        :class="hidden.has(item.name) ? 'opacity-40' : ''"
        :aria-pressed="!hidden.has(item.name)"
        :title="hidden.has(item.name) ? `显示${item.name}` : `隐藏${item.name}`"
        @click="toggle(item.name)"
      >
        <span class="h-2 w-2 rounded-full" :style="{ background: item.color }" />
        <span :style="{ color: 'var(--color-text-secondary)' }">{{ item.name }}</span>
      </button>
    </div>

    <div
      ref="holder"
      class="relative w-full"
      :style="{ height: `${HEIGHT}px` }"
      @pointermove="handleMove"
      @pointerleave="active = null"
    >
      <svg
        v-if="labels.length"
        class="block"
        :width="width || 480"
        :height="HEIGHT"
        role="img"
        :aria-label="`近 ${labels.length} 天趋势`"
      >
        <g>
          <line
            v-for="line in gridLines"
            :key="`grid-${line.value}`"
            class="chart-grid"
            :x1="PAD.left"
            :x2="PAD.left + plotW"
            :y1="line.y"
            :y2="line.y"
          />
          <text
            v-for="line in gridLines"
            :key="`tick-${line.value}`"
            class="chart-label"
            :x="PAD.left - 8"
            :y="line.y + 4"
            text-anchor="end"
          >
            {{ line.value }}
          </text>
        </g>

        <template v-for="(label, index) in labels" :key="`x-${label}`">
          <text
            v-if="index % labelStep === 0 || index === labels.length - 1"
            class="chart-label"
            :x="xOf(index)"
            :y="HEIGHT - 8"
            text-anchor="middle"
          >
            {{ shortDate(label) }}
          </text>
        </template>

        <line
          v-if="hoveredIndex !== null"
          class="chart-guide"
          :x1="xOf(hoveredIndex)"
          :x2="xOf(hoveredIndex)"
          :y1="PAD.top"
          :y2="baseY"
        />

        <g v-for="item in paths" :key="item.name">
          <path class="chart-line" :d="item.d" :style="{ stroke: item.color }" />
          <circle
            v-for="(point, index) in item.points"
            :key="`${item.name}-${point.date}`"
            class="chart-dot"
            :style="{ fill: item.color }"
            :cx="xOf(index)"
            :cy="yOf(point.count)"
            :r="hoveredIndex === index ? 4 : 2.4"
          />
        </g>
      </svg>

      <p
        v-else
        class="absolute inset-0 flex items-center justify-center text-[12px]"
        :style="{ color: 'var(--color-text-tertiary)' }"
      >
        暂无数据
      </p>

      <div
        v-if="hoveredIndex !== null && labels[hoveredIndex]"
        class="chart-tooltip"
        :style="{ left: `${tooltipLeft}px`, top: '4px' }"
      >
        <p class="chart-tooltip-title">{{ labels[hoveredIndex] }}</p>
        <p v-for="item in series" :key="item.name" class="chart-tooltip-row" :class="{ 'opacity-40': hidden.has(item.name) }">
          <span :style="{ color: item.color }">{{ item.name }}</span>
          <span class="tabular-nums">{{ item.points[hoveredIndex]?.count ?? 0 }}</span>
        </p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.chart-grid {
  stroke: var(--color-border);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.chart-line {
  fill: none;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.chart-guide {
  stroke: var(--color-border);
  stroke-width: 1;
}

.chart-dot {
  transition: r 120ms ease;
}

.chart-label {
  fill: var(--color-text-tertiary);
  font-size: 11px;
}

.chart-tooltip {
  position: absolute;
  transform: translateX(-50%);
  padding: 6px 10px;
  border-radius: 10px;
  border: 1px solid var(--color-border);
  background: var(--color-surface-glass-strong);
  backdrop-filter: blur(12px);
  box-shadow: 0 8px 22px var(--color-shadow);
  pointer-events: none;
  white-space: nowrap;
}

.chart-tooltip-title {
  font-size: 11px;
  color: var(--color-text-tertiary);
}

.chart-tooltip-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  color: var(--color-text-primary);
}
</style>
