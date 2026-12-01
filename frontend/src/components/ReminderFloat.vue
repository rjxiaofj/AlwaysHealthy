<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'

/**
 * 待办提醒浮窗。
 *
 * 用户要求能拖到任意位置并且记住位置：默认贴在右上角，一旦拖动就改成
 * 绝对像素坐标（left/top）存进 localStorage，切页面、刷新、重新登录都还在原处。
 *
 * 两个容易踩的坑：
 * 1. 拖拽松手后浏览器还会补发一次 click，会把「拖」当成「点」跳去待办页。
 *    这里用 suppressClick 吞掉紧跟着的那一次 click。
 * 2. 位置是绝对像素，换小屏或旋转屏幕后可能落在视口外。挂载、窗口尺寸变化、
 *    未读数变化（宽度从圆形变成椭圆）时都要重新夹回可视区，留 8px 边距。
 */
const props = defineProps<{ unread: number }>()

const router = useRouter()

const STORAGE_KEY = 'ah_reminder_float_pos'
const EDGE = 8
const DRAG_THRESHOLD = 4
// 拖动结束后浏览器会补发一次 click（部分环境还会延迟几十毫秒）。
// 用一个稍大于补发延迟的时间窗把这些 click 全部吞掉，
// 否则「拖完松手」会顺手跳去待办页。300ms 内用户也来不及刻意点第二次。
const SUPPRESS_CLICK_MS = 300

const root = ref<HTMLElement | null>(null)
const pos = ref<{ x: number; y: number } | null>(null)
const dragging = ref(false)

let startX = 0
let startY = 0
let originX = 0
let originY = 0
let moved = false
let suppressClickUntil = 0

/** 把坐标夹进可视区。元素宽高按当前实际渲染尺寸算，圆形与带数字的椭圆都适用 */
function clamp(x: number, y: number) {
  const el = root.value
  const width = el?.offsetWidth || 44
  const height = el?.offsetHeight || 44
  const maxX = Math.max(EDGE, window.innerWidth - width - EDGE)
  const maxY = Math.max(EDGE, window.innerHeight - height - EDGE)
  return {
    x: Math.min(Math.max(EDGE, x), maxX),
    y: Math.min(Math.max(EDGE, y), maxY),
  }
}

function readStored() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as { x?: unknown; y?: unknown }
    if (typeof parsed.x !== 'number' || typeof parsed.y !== 'number') return null
    if (!Number.isFinite(parsed.x) || !Number.isFinite(parsed.y)) return null
    return { x: parsed.x, y: parsed.y }
  } catch {
    // 存储被禁用或内容损坏时退回默认位置，不能因为读不到位置就白屏
    return null
  }
}

/** 拖动开始前把默认的 right/top 换算成 left/top，避免两种定位混用导致跳动 */
function freezeOrigin() {
  const el = root.value
  if (!el) return false
  const rect = el.getBoundingClientRect()
  if (!rect.width || !rect.height) return false
  originX = rect.left
  originY = rect.top
  return true
}

function onPointerDown(event: PointerEvent) {
  if (event.button !== undefined && event.button !== 0) return
  if (!freezeOrigin()) return
  startX = event.clientX
  startY = event.clientY
  moved = false
  dragging.value = true
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
  window.addEventListener('pointercancel', onPointerUp)
}

function onPointerMove(event: PointerEvent) {
  const dx = event.clientX - startX
  const dy = event.clientY - startY
  if (!moved) {
    // 手指轻微抖动不算拖动，否则每次点击都会把浮窗挪一点点
    if (Math.hypot(dx, dy) < DRAG_THRESHOLD) return
    moved = true
  }
  event.preventDefault()
  pos.value = clamp(originX + dx, originY + dy)
}

function onPointerUp() {
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  window.removeEventListener('pointercancel', onPointerUp)
  dragging.value = false
  if (!moved) return

  suppressClickUntil = Date.now() + SUPPRESS_CLICK_MS

  if (pos.value) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(pos.value))
    } catch {
      // 隐私模式写不进去也不影响本次会话的位置
    }
  }
}

function onClick() {
  if (Date.now() < suppressClickUntil) return
  router.push('/reminders')
}

const floatStyle = computed(() =>
  pos.value ? { left: `${pos.value.x}px`, top: `${pos.value.y}px`, right: 'auto' } : undefined,
)

onMounted(async () => {
  const stored = readStored()
  if (stored) {
    pos.value = stored
    // 等一帧拿到真实宽高再夹一次，防止上次是在大屏存的、这次在小屏打开
    await nextTick()
    pos.value = clamp(stored.x, stored.y)
  }
  window.addEventListener('resize', handleResize)
})

function handleResize() {
  if (pos.value) pos.value = clamp(pos.value.x, pos.value.y)
}

// 未读数从 0 变 1 时浮窗会从圆形撑成椭圆，右边缘可能顶出屏幕
watch(
  () => props.unread,
  async () => {
    if (!pos.value) return
    await nextTick()
    pos.value = clamp(pos.value.x, pos.value.y)
  },
)

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  window.removeEventListener('pointercancel', onPointerUp)
})
</script>

<template>
  <button
    ref="root"
    type="button"
    class="glass-strong fixed right-5 top-4 z-30 flex h-11 touch-none items-center justify-center gap-2 shadow-lg transition-[width,padding] lg:right-7 lg:top-[120px]"
    :class="[
      unread ? 'rounded-full px-4' : 'w-11 rounded-full',
      dragging ? 'cursor-grabbing' : 'cursor-grab',
    ]"
    :style="floatStyle"
    :aria-label="unread ? `待办提醒，${unread} 条未读，可拖动` : '待办提醒，无未读，可拖动'"
    title="点击查看待办，按住可拖动"
    data-testid="reminder-float"
    @pointerdown="onPointerDown"
    @click="onClick"
  >
    <AppIcon name="bell" :size="19" />
    <span v-if="unread" class="whitespace-nowrap text-[12px] font-medium">
      待办 <span :style="{ color: 'var(--color-danger)' }">{{ unread }}</span>
    </span>
  </button>
</template>
