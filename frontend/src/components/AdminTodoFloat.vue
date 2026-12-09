<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { adminApi } from '@/api'
import type { AdminTodo } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import { useDraggableFloat } from '@/utils/useDraggableFloat'

/**
 * 管理端待办浮窗。
 *
 * 默认只显示一个圆形按钮，点开才是列表：管理员多数时候只是想知道「有没有事」，
 * 常驻一张大卡片会一直挡着下面的图。位置可拖、可记忆，和用户端提醒浮窗同一套实现。
 *
 * 三块内容都是「现在要动手」的事：未处置事件、近 24 小时失败运行、配置风险。
 * 数量由后端算，前端不重复统计。
 */
const router = useRouter()
const open = ref(false)
const data = ref<AdminTodo | null>(null)
const failed = ref(false)
const loading = ref(false)
const { root, dragging, floatStyle, onPointerDown, isClickSuppressed, clampNow } =
  useDraggableFloat('ah_admin_todo_float_pos')

const total = computed(() => data.value?.total ?? 0)

// 展开面板的定位：左上角贴着按钮，往下展开。按钮本身是 44 高
const panelStyle = computed(() => (floatStyle.value ? floatStyle.value : undefined))

async function load() {
  loading.value = true
  failed.value = false
  try {
    data.value = await adminApi.todo()
  } catch {
    // 浮窗是辅助信息，读失败只在自己面板里说，不弹全屏提示打断管理员手上的事
    failed.value = true
  } finally {
    loading.value = false
  }
}

async function toggle() {
  if (isClickSuppressed()) return
  open.value = !open.value
  if (open.value) {
    await clampNow()
    void load()
  }
}

function go(to: string) {
  open.value = false
  router.push(to)
}

watch(open, () => {
  void clampNow()
})

onMounted(() => {
  // 首屏先取一次，让管理员不用点开就知道有几件事
  void load()
})
</script>

<template>
  <div ref="root" class="fixed right-5 top-4 z-30 lg:right-7 lg:top-[120px]" :style="floatStyle" data-testid="admin-todo-float">
    <button
      type="button"
      class="glass-strong flex h-11 touch-none items-center justify-center gap-2 rounded-full px-4 shadow-lg"
      :class="dragging ? 'cursor-grabbing' : 'cursor-grab'"
      :aria-expanded="open"
      :aria-label="total ? `管理待办，${total} 项，可拖动` : '管理待办，暂无待办，可拖动'"
      title="点击查看待办，按住可拖动"
      @pointerdown="onPointerDown"
      @click="toggle"
    >
      <AppIcon name="list" :size="18" />
      <span class="whitespace-nowrap text-[12px] font-medium">
        待办
        <span v-if="total" :style="{ color: 'var(--color-danger)' }">{{ total }}</span>
        <span v-else :style="{ color: 'var(--color-text-tertiary)' }">0</span>
      </span>
    </button>

    <transition name="fade">
      <div
        v-if="open"
        class="glass-strong absolute right-0 top-[52px] w-[320px] max-w-[calc(100vw-24px)] rounded-[14px] p-3 shadow-xl"
        :style="panelStyle"
      >
        <div class="flex items-center justify-between px-1 pb-2">
          <span class="text-[12px] font-medium">需要处理</span>
          <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" @click="open = false">收起</button>
        </div>

        <p v-if="loading" class="px-1 py-3 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">读取中</p>
        <p v-else-if="failed" class="px-1 py-3 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
          待办读取失败，稍后再试
        </p>

        <template v-else-if="data">
          <p v-if="!data.total" class="px-1 py-3 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
            目前没有需要处理的事项
          </p>
          <div v-else class="scroll-thin flex max-h-[380px] flex-col gap-3 overflow-y-auto">
            <section v-if="data.incidents.total">
              <div class="flex items-center justify-between px-1">
                <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">未处置安全事件</span>
                <button class="text-[11px]" type="button" @click="go('/admin/incidents')">全部 {{ data.incidents.total }}</button>
              </div>
              <button
                v-for="item in data.incidents.items"
                :key="item.id"
                type="button"
                class="mt-1 flex w-full flex-col gap-0.5 rounded-xl px-2 py-1.5 text-left hover:bg-black/5"
                @click="go('/admin/incidents')"
              >
                <span class="text-[12px]">{{ item.title }}</span>
                <span class="truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ item.detail || '无描述' }}
                </span>
              </button>
            </section>

            <section v-if="data.failed_runs.total">
              <div class="flex items-center justify-between px-1">
                <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">近 24 小时失败运行</span>
                <button class="text-[11px]" type="button" @click="go('/admin/runtime')">全部 {{ data.failed_runs.total }}</button>
              </div>
              <button
                v-for="item in data.failed_runs.items"
                :key="item.id"
                type="button"
                class="mt-1 flex w-full flex-col gap-0.5 rounded-xl px-2 py-1.5 text-left hover:bg-black/5"
                @click="go('/admin/runtime')"
              >
                <span class="text-[12px]">{{ item.title }}</span>
                <span class="truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ item.detail }}</span>
              </button>
            </section>

            <section v-if="data.config_risks.length">
              <div class="px-1">
                <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">配置风险</span>
              </div>
              <button
                v-for="item in data.config_risks"
                :key="item.key"
                type="button"
                class="mt-1 flex w-full items-start justify-between gap-2 rounded-xl px-2 py-1.5 text-left hover:bg-black/5"
                @click="go(item.to)"
              >
                <span class="min-w-0">
                  <span class="block text-[12px]">{{ item.label }}</span>
                  <span class="block text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ item.detail }}</span>
                </span>
                <AppIcon name="chevron-right" :size="16" class="mt-0.5 shrink-0" />
              </button>
            </section>
          </div>
        </template>
      </div>
    </transition>
  </div>
</template>
