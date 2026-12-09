<script setup lang="ts">
import { computed } from 'vue'

// 运行质量按天的堆叠柱：成功在下、失败在上。用 div 画而不是 SVG：
// 只有几根柱子，div 的高度百分比就够，还能直接用 title 给出当天明细。
const props = defineProps<{
  days: { date: string; success: number; failed: number }[]
}>()

const max = computed(() => Math.max(1, ...props.days.map((item) => item.success + item.failed)))

function heightOf(value: number): string {
  return `${(value / max.value) * 100}%`
}

function shortDate(value: string): string {
  const parts = value.split('-')
  return parts.length === 3 ? `${Number(parts[1])}/${Number(parts[2])}` : value
}
</script>

<template>
  <div>
    <div class="flex h-[132px] items-end gap-1.5">
      <div
        v-for="item in days"
        :key="item.date"
        class="flex h-full min-w-0 flex-1 flex-col justify-end"
        :title="`${item.date} 成功 ${item.success}，失败 ${item.failed}`"
      >
        <div
          v-if="item.failed"
          class="w-full rounded-t-[3px]"
          :style="{ height: heightOf(item.failed), background: 'var(--color-danger)' }"
        />
        <div
          class="w-full"
          :class="item.failed ? '' : 'rounded-t-[3px]'"
          :style="{ height: heightOf(item.success), background: 'var(--color-success)' }"
        />
      </div>
    </div>
    <div class="mt-1.5 flex gap-1.5">
      <span
        v-for="item in days"
        :key="`label-${item.date}`"
        class="min-w-0 flex-1 text-center text-[11px]"
        :style="{ color: 'var(--color-text-tertiary)' }"
      >
        {{ shortDate(item.date) }}
      </span>
    </div>
    <div class="mt-2 flex items-center gap-4 text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
      <span class="flex items-center gap-1.5">
        <span class="h-2 w-2 rounded-sm" :style="{ background: 'var(--color-success)' }" />成功
      </span>
      <span class="flex items-center gap-1.5">
        <span class="h-2 w-2 rounded-sm" :style="{ background: 'var(--color-danger)' }" />失败
      </span>
    </div>
  </div>
</template>
