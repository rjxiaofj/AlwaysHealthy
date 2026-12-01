<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import EmptyState from '@/components/EmptyState.vue'
import { useReminderStore } from '@/stores/reminders'
import { useToastStore } from '@/stores/toast'

const store = useReminderStore()
const toast = useToastStore()
const filter = ref<'unread' | 'all'>('unread')
const busy = ref('')
const allBusy = ref(false)

const typeLabels: Record<string, string> = {
  task_due: '今日任务',
  task_overdue: '未记录任务',
  plan_end: '周期收尾',
}

const shown = computed(() => (filter.value === 'unread' ? store.items.filter((item) => !item.read_at) : store.items))

function formatTime(value: string) {
  return new Date(value).toLocaleString('zh-CN')
}

function linkOf(item: { notification_type: string; related_object_id: string | null }) {
  // 任务提醒的 related_object_id 是任务 id，计划页按计划选中，拿不到任务归属；
  // 计划级提醒直接带 plan_id，能落到对应计划
  if (item.related_object_id && item.notification_type !== 'task_due') {
    return { path: '/plans', query: { plan: item.related_object_id } }
  }
  return { path: '/plans' }
}

async function markRead(id: string) {
  busy.value = id
  try {
    await store.read(id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '标记失败')
  } finally {
    busy.value = ''
  }
}

async function markAllRead() {
  if (!store.unread) return
  allBusy.value = true
  try {
    const updated = await store.readAll()
    toast.success(updated ? `已标记 ${updated} 条为已读` : '没有待标记的提醒')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '标记失败')
  } finally {
    allBusy.value = false
  }
}

onMounted(() => store.load().catch(() => toast.error('提醒加载失败')))
</script>

<template>
  <div class="flex flex-col gap-4">
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <h1 class="page-title">提醒中心</h1>
          <p class="page-subtitle">
            提醒在你访问页面时按需生成，平台不会在后台推送通知。已读记录保留在这里。
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button class="chip chip-btn" :class="{ 'is-selected': filter === 'unread' }" :aria-pressed="filter === 'unread'" @click="filter = 'unread'">
            未读 {{ store.unread }}
          </button>
          <button class="chip chip-btn" :class="{ 'is-selected': filter === 'all' }" :aria-pressed="filter === 'all'" @click="filter = 'all'">
            全部 {{ store.items.length }}
          </button>
          <button class="btn btn-ghost !px-3 !py-1 text-[11px]" :disabled="allBusy || !store.unread" @click="markAllRead">
            {{ allBusy ? '处理中' : '全部已读' }}
          </button>
        </div>
      </div>
    </section>

    <section class="glass card-pad">
      <EmptyState v-if="!shown.length" :title="filter === 'unread' ? '没有未读提醒' : '还没有提醒'" />
      <ul v-else class="flex flex-col gap-2">
        <li
          v-for="item in shown"
          :key="item.id"
          class="tile flex flex-wrap items-start justify-between gap-3"
        >
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="chip" :class="item.read_at ? '' : 'chip-muted'">
                {{ typeLabels[item.notification_type] || item.notification_type }}
              </span>
              <span class="text-[13px] font-medium">{{ item.title }}</span>
              <span v-if="!item.read_at" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">未读</span>
            </div>
            <p class="mt-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">{{ item.content }}</p>
            <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ formatTime(item.created_at) }}</p>
          </div>
          <div class="flex shrink-0 items-center gap-2">
            <RouterLink :to="linkOf(item)" class="btn btn-ghost !px-3 !py-1 text-[11px]">去处理</RouterLink>
            <button
              v-if="!item.read_at"
              class="btn btn-ghost !px-3 !py-1 text-[11px]"
              :disabled="busy === item.id"
              @click="markRead(item.id)"
            >
              标为已读
            </button>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>
