import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * 可拖拽浮窗的位置逻辑。
 *
 * 两个浮窗（用户端待办提醒、管理端待办）都要「拖到任意位置并记住」，区别只在存储键
 * 和点击后去哪。位置存 localStorage 的绝对像素，切页面、刷新都还在原处。
 *
 * 三个容易踩的坑：
 * 1. 拖拽松手后浏览器还会补发一次 click，会把「拖」当成「点」。
 *    用 suppressClickUntil 吞掉紧跟着的那一次 click。
 * 2. 绝对像素换小屏后会落到视口外，挂载、窗口尺寸变化、尺寸变化时都要夹回可视区。
 * 3. 元素尺寸会变（圆形变椭圆、展开成大面板），宽度变了右边缘可能顶出屏幕，
 *    所以调用方要在尺寸变化后调 clampNow()。
 */
export function useDraggableFloat(storageKey: string) {
  const EDGE = 8
  const DRAG_THRESHOLD = 4
  // 拖动结束后浏览器补发的 click 可能延迟几十毫秒，300ms 窗口足够且用户来不及点第二次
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

  /** 把坐标夹进可视区，边距 EDGE */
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
      const raw = localStorage.getItem(storageKey)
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
        localStorage.setItem(storageKey, JSON.stringify(pos.value))
      } catch {
        // 隐私模式写不进去也不影响本次会话的位置
      }
    }
  }

  /** 业务点击前先问一句：这次 click 是不是拖动补发的那一次 */
  function isClickSuppressed(): boolean {
    return Date.now() < suppressClickUntil
  }

  /** 尺寸变化（展开面板等）后调一次，把浮窗重新夹回可视区 */
  async function clampNow() {
    if (!pos.value) return
    await nextTick()
    pos.value = clamp(pos.value.x, pos.value.y)
  }

  const floatStyle = computed(() =>
    pos.value ? { left: `${pos.value.x}px`, top: `${pos.value.y}px`, right: 'auto' } : undefined,
  )

  function handleResize() {
    if (pos.value) pos.value = clamp(pos.value.x, pos.value.y)
  }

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

  onBeforeUnmount(() => {
    window.removeEventListener('resize', handleResize)
    window.removeEventListener('pointermove', onPointerMove)
    window.removeEventListener('pointerup', onPointerUp)
    window.removeEventListener('pointercancel', onPointerUp)
  })

  return { root, pos, dragging, floatStyle, onPointerDown, isClickSuppressed, clampNow }
}
