<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

// 昵称/长文本跑马灯：超出容器才滚动，不超出保持静止。测量宽度用 scrollWidth 与
// clientWidth 比，挂 is-overflow 再启动 tokens.css 里的 keyframes。
const props = withDefaults(defineProps<{ text?: string | null; duration?: number }>(), {
  text: '',
  duration: 8,
})

const root = ref<HTMLElement | null>(null)
const inner = ref<HTMLElement | null>(null)
const overflow = ref(false)
const shift = ref('0%')
let observer: ResizeObserver | null = null

function measure() {
  const host = root.value
  const content = inner.value
  if (!host || !content) return
  const distance = content.scrollWidth - host.clientWidth
  if (distance > 1) {
    overflow.value = true
    // 从右端滚到左端，位移刚好覆盖溢出距离，避免出现空白间隙
    shift.value = `-${distance}px`
  } else {
    overflow.value = false
    shift.value = '0px'
  }
}

onMounted(async () => {
  await nextTick()
  measure()
  observer = new ResizeObserver(() => measure())
  if (root.value) observer.observe(root.value)
  if (inner.value) observer.observe(inner.value)
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
})

watch(() => props.text, () => nextTick().then(measure))
</script>

<template>
  <div
    ref="root"
    class="marquee"
    :class="{ 'is-overflow': overflow }"
    :style="{ '--marquee-shift': shift, '--marquee-duration': `${duration}s` }"
    :title="text || ''"
  >
    <span ref="inner">{{ text }}</span>
  </div>
</template>
