<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import AvatarUploader from '@/components/AvatarUploader.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

// 账号设置：头像 + 昵称。用户端与管理端共用同一组件，布局与交互保持一致，
// 只是外层卡片标题不同。改完即时回写 auth.user，侧栏头像与昵称同步刷新
const auth = useAuthStore()
const toast = useToastStore()

const draft = ref('')
const busy = ref(false)

watch(
  () => auth.user?.nickname,
  (value) => {
    draft.value = value ?? ''
  },
  { immediate: true },
)

const dirty = computed(() => (draft.value.trim() || '') !== (auth.user?.nickname ?? ''))
const willFallback = computed(() => !draft.value.trim())

async function save() {
  busy.value = true
  try {
    await auth.updateNickname(draft.value.trim())
    toast.success('昵称已更新')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '昵称更新失败')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="grid gap-4 lg:grid-cols-2">
    <div class="flex flex-col gap-3">
      <p class="text-[13px] font-medium">头像</p>
      <AvatarUploader />
    </div>

    <div class="flex flex-col gap-2">
      <p class="text-[13px] font-medium">昵称</p>
      <input
        v-model="draft"
        class="field"
        maxlength="32"
        placeholder="设置显示昵称"
        aria-label="昵称"
        @keyup.enter="dirty && save()"
      />
      <p class="text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
        昵称只影响头像旁的展示名，不改登录用户名与权限。
        <template v-if="willFallback">留空则显示登录名「{{ auth.user?.username }}」。</template>
      </p>
      <div class="mt-1 flex gap-2">
        <button class="btn btn-primary" type="button" :disabled="busy || !dirty" @click="save">
          {{ busy ? '保存中' : '保存昵称' }}
        </button>
        <button class="btn btn-ghost" type="button" :disabled="busy || !dirty" @click="draft = auth.user?.nickname ?? ''">重置</button>
      </div>
    </div>
  </div>
</template>
