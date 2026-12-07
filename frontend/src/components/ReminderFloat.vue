<script setup lang="ts">
import { watch } from 'vue'
import { useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import { useDraggableFloat } from '@/utils/useDraggableFloat'

/**
 * 待办提醒浮窗。
 *
 * 拖拽与位置记忆的实现在 useDraggableFloat：默认贴右上角，一旦拖动就改成绝对像素坐标存进
 * localStorage，切页面、刷新、重新登录都还在原处。这里只负责「点一下去待办页」和
 * 「未读数把圆形撑成椭圆后重新夹回屏幕」。
 */
const props = defineProps<{ unread: number }>()

const router = useRouter()
const { root, dragging, floatStyle, onPointerDown, isClickSuppressed, clampNow } =
  useDraggableFloat('ah_reminder_float_pos')

function onClick() {
  if (isClickSuppressed()) return
  router.push('/reminders')
}

// 未读数从 0 变 1 时浮窗会从圆形撑成椭圆，右边缘可能顶出屏幕
watch(
  () => props.unread,
  () => {
    void clampNow()
  },
)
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
