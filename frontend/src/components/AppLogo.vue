<script setup lang="ts">
import { computed } from 'vue'

import { useThemeStore } from '@/stores/theme'

withDefaults(defineProps<{ size?: number }>(), { size: 36 })

// public 资源保留运行时 URL，静态 src 会被 Vite 当模块导入，测试环境无法解析
const theme = useThemeStore()
const logoUrl = computed(() => (theme.mode === 'dark' ? '/logo-dark.svg' : '/logo.svg'))
</script>

<template>
  <img
    :src="logoUrl"
    alt="AlwaysHealthy"
    class="block shrink-0 select-none"
    :style="{ width: `${size}px`, height: `${size}px` }"
    draggable="false"
    data-testid="app-logo"
  />
</template>
