<script setup lang="ts">
import { computed } from 'vue'

import type { Conversation } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'

/**
 * 会话列表的一项。
 * 拆成组件是因为侧栏与移动端抽屉各渲染一遍同一份结构，两处都写会在改样式时漏改一边。
 * 只负责「一条会话长什么样」，选中与删除都交回父层。
 */
const props = defineProps<{ conversation: Conversation; active: boolean }>()
const emit = defineEmits<{ select: [id: string]; remove: [id: string] }>()

const hasNew = computed(() => props.conversation.status === 'active' && !!props.conversation.last_message)
const previewText = computed(() => (props.conversation.last_message || '').replace(/\*\*/g, '').trim() || '暂无消息')
</script>

<template>
  <div
    class="conversation-item group flex w-full items-center gap-2 rounded-[14px] px-2 py-2 text-left"
    :class="{ 'is-selected': active }"
    role="button"
    tabindex="0"
    @click="emit('select', conversation.id)"
    @keydown.enter="emit('select', conversation.id)"
  >
    <span class="min-w-0 flex-1">
      <span class="flex items-center gap-1.5">
        <span class="truncate text-[12px] font-medium">{{ conversation.title }}</span>
        <span
          v-if="hasNew"
          class="h-1.5 w-1.5 shrink-0 rounded-full"
          :style="{ background: 'var(--color-primary)' }"
          aria-label="有消息"
        />
      </span>
      <span class="mt-0.5 block truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        {{ previewText }}
      </span>
    </span>

    <button
      class="conversation-del btn btn-ghost shrink-0 !px-1.5 !py-0.5"
      type="button"
      title="删除对话"
      :aria-label="`删除对话 ${conversation.title}`"
      @click.stop="emit('remove', conversation.id)"
    >
      <AppIcon name="trash" :size="16" />
    </button>
  </div>
</template>

<style scoped>
.conversation-item {
  transition: background 140ms ease;
}

.conversation-item:hover {
  background: var(--color-surface-active);
}

/* 选中态只加深背景，不再用 border-color 描一圈，免得和卡片本身的描边叠成两道框 */
.conversation-item.is-selected {
  background: color-mix(in srgb, var(--color-primary) 12%, transparent);
}

/* 删除按钮只在悬停或聚焦时露出来，平时让标题占满宽度 */
.conversation-del {
  opacity: 0;
  transition: opacity 140ms ease;
}

.conversation-item:hover .conversation-del,
.conversation-item:focus-within .conversation-del {
  opacity: 1;
}
</style>