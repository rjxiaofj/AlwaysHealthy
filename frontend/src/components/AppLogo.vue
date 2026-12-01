<script setup lang="ts">
withDefaults(defineProps<{ size?: number }>(), { size: 36 })

// 新 logo 是透明底的浅色系 PNG，深浅主题下都清晰，不再按主题切换资源
// public 资源必须走运行时绑定：静态 src 会被 Vite 当模块导入，测试环境无法解析
const logoUrl = '/logo.png'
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