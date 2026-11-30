<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { authApi } from '@/api'
import { useAuthStore } from '@/stores/auth'

const props = withDefaults(defineProps<{ size?: number }>(), { size: 36 })
const auth = useAuthStore()
const source = ref('')
const initial = computed(() => auth.user?.username.trim().charAt(0).toUpperCase() || '健')
let objectUrl = ''
let generation = 0

function clearObjectUrl() {
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  objectUrl = ''
}

watch(
  () => [auth.user?.avatar_url, auth.user?.avatar_updated_at],
  async () => {
    const current = ++generation
    clearObjectUrl()
    source.value = ''
    const url = auth.user?.avatar_url
    if (!url) return
    const version = auth.user?.avatar_updated_at
    const separator = url.includes('?') ? '&' : '?'
    try {
      const blob = await authApi.avatar(version ? `${url}${separator}v=${encodeURIComponent(version)}` : url)
      if (current !== generation) return
      objectUrl = URL.createObjectURL(blob)
      source.value = objectUrl
    } catch {
      // 头像读取失败只退回首字，不能让整个布局或个人中心空白
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  generation += 1
  clearObjectUrl()
})
</script>

<template>
  <span
    class="inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full font-semibold"
    :style="{
      width: `${props.size}px`,
      height: `${props.size}px`,
      background: 'var(--color-bg-secondary)',
      color: 'var(--color-primary)',
      fontSize: `${Math.max(12, props.size * 0.38)}px`,
    }"
    data-testid="user-avatar"
  >
    <img v-if="source" :src="source" :alt="`${auth.user?.username || '用户'}的头像`" class="h-full w-full object-cover" />
    <span v-else aria-hidden="true">{{ initial }}</span>
  </span>
</template>
