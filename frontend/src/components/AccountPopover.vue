<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

import { authApi } from '@/api'
import UserAvatar from '@/components/UserAvatar.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

/**
 * 左下角头像点开的账号浮窗。
 *
 * 管理端不再单独占一个「账号设置」页面：改头像、改昵称都是低频操作，
 * 为它单开一页既占菜单位也更难找。这里收进浮窗，随点随改，关掉即走。
 *
 * 头像裁剪没有复用 AvatarUploader：那套带 192px 的裁剪画布与缩放滑杆，
 * 塞进浮窗会把它撑成一张大卡片。浮窗里用紧凑版——选图后直接给圆形预览 + 缩放。
 */
const auth = useAuthStore()
const toast = useToastStore()
const emit = defineEmits<{ close: [] }>()

const root = ref<HTMLElement | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const canvas = ref<HTMLCanvasElement | null>(null)
const hasImage = ref(false)
const uploading = ref(false)
const zoom = ref(1)
let image: HTMLImageElement | null = null
let objectUrl = ''

const draft = ref(auth.user?.nickname ?? '')
const savingName = ref(false)
const dirty = computed(() => (draft.value.trim() || '') !== (auth.user?.nickname ?? ''))

function clearImage() {
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  objectUrl = ''
  image = null
  hasImage.value = false
  zoom.value = 1
}

/** 圆形预览画在 canvas 上：浮窗尺寸小，用 <img> 加 CSS 裁剪看不出最终效果 */
function draw(target: HTMLCanvasElement, size: number) {
  if (!image) return
  const context = target.getContext('2d')
  if (!context) return
  target.width = size
  target.height = size
  const scale = Math.max(size / image.naturalWidth, size / image.naturalHeight) * zoom.value
  const width = image.naturalWidth * scale
  const height = image.naturalHeight * scale
  context.clearRect(0, 0, size, size)
  context.drawImage(image, (size - width) / 2, (size - height) / 2, width, height)
}

async function pickImage(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
    toast.error('头像只允许 JPG、PNG、WEBP 图片')
    return
  }
  if (file.size > 10 * 1024 * 1024) {
    toast.error('原始图片不能超过 10MB')
    return
  }
  clearImage()
  objectUrl = URL.createObjectURL(file)
  const next = new Image()
  next.onload = async () => {
    image = next
    hasImage.value = true
    await nextTick()
    if (canvas.value) draw(canvas.value, 200)
  }
  next.onerror = () => {
    clearImage()
    toast.error('图片无法读取，请换一张')
  }
  next.src = objectUrl
}

function redraw() {
  if (canvas.value) draw(canvas.value, 200)
}

async function saveAvatar() {
  if (!image) return
  uploading.value = true
  try {
    const output = document.createElement('canvas')
    draw(output, 512)
    const blob = await new Promise<Blob>((resolve, reject) => {
      output.toBlob((result) => (result ? resolve(result) : reject(new Error('头像裁剪失败'))), 'image/jpeg', 0.9)
    })
    auth.setUser(await authApi.uploadAvatar(blob))
    clearImage()
    toast.success('头像已更新')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '头像上传失败')
  } finally {
    uploading.value = false
  }
}

async function saveNickname() {
  if (!dirty.value) return
  savingName.value = true
  try {
    await auth.updateNickname(draft.value.trim())
    toast.success('昵称已更新')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '昵称更新失败')
  } finally {
    savingName.value = false
  }
}

// 点浮窗外面关掉。用 pointerdown 而不是 click：click 要等 mouseup，
// 在浮窗里拖选文字后松手落在外面，会被误判成「点了外面」
function onOutside(event: Event) {
  if (root.value && !root.value.contains(event.target as Node)) emit('close')
}

function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => {
  document.addEventListener('pointerdown', onOutside)
  document.addEventListener('keydown', onKey)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onOutside)
  document.removeEventListener('keydown', onKey)
  clearImage()
})
</script>

<template>
  <div ref="root" class="account-pop" role="dialog" aria-label="账号设置" data-testid="account-pop">
    <div class="flex items-center gap-3">
      <UserAvatar :size="44" />
      <div class="min-w-0 flex-1">
        <p class="truncate text-[13px] font-medium">{{ auth.displayName || '管理员' }}</p>
        <p class="truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          {{ auth.user?.username }} · 管理员
        </p>
      </div>
      <button class="btn btn-ghost !px-2" type="button" aria-label="关闭" @click="emit('close')">×</button>
    </div>

    <div class="mt-3 border-t pt-3" :style="{ borderColor: 'var(--color-border)' }">
      <p class="text-[12px] font-medium">头像</p>

      <div v-if="hasImage" class="mt-2 flex flex-col gap-2">
        <canvas ref="canvas" class="mx-auto h-[88px] w-[88px] rounded-full border" :style="{ borderColor: 'var(--color-border)' }" aria-label="头像预览" />
        <label class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          缩放 {{ zoom.toFixed(1) }} 倍
          <input v-model.number="zoom" class="mt-1 w-full" type="range" min="1" max="3" step="0.1" aria-label="头像缩放" @input="redraw" />
        </label>
        <div class="flex gap-2">
          <button class="btn btn-primary !py-1.5 !text-[12px]" type="button" :disabled="uploading" @click="saveAvatar">
            {{ uploading ? '上传中' : '保存头像' }}
          </button>
          <button class="btn btn-ghost !py-1.5 !text-[12px]" type="button" :disabled="uploading" @click="clearImage">取消</button>
        </div>
      </div>
      <button
        v-else
        class="btn btn-ghost mt-2 w-full !py-1.5 !text-[12px]"
        type="button"
        :disabled="uploading"
        @click="fileInput?.click()"
      >
        更换头像
      </button>
      <input ref="fileInput" class="hidden" type="file" accept=".jpg,.jpeg,.png,.webp" data-testid="pop-avatar-file" @change="pickImage" />
    </div>

    <div class="mt-3 border-t pt-3" :style="{ borderColor: 'var(--color-border)' }">
      <p class="text-[12px] font-medium">昵称</p>
      <input
        v-model="draft"
        class="field mt-2 !py-1.5 !text-[12px]"
        maxlength="32"
        placeholder="设置显示昵称"
        aria-label="昵称"
        @keyup.enter="saveNickname"
      />
      <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        只改展示名，不影响登录用户名。
      </p>
      <button
        class="btn btn-primary mt-2 w-full !py-1.5 !text-[12px]"
        type="button"
        :disabled="savingName || !dirty"
        @click="saveNickname"
      >
        {{ savingName ? '保存中' : '保存昵称' }}
      </button>
    </div>
  </div>
</template>

<style scoped>
/* 浮窗挂在触发按钮上方。之前用 right:0 + 固定宽度往左展开，而侧栏底栏里
   头像按钮那格只有约 110px 宽，208px 的浮窗向左一冲就顶出侧边栏、被浏览器
   视口切掉——截图里「更换头像」「保存昵称」左半边全丢就是这个原因。
   现在改用固定宽度 + left:0 向右展开，浮窗从侧栏内容左缘起算，
   最右落在侧栏的右侧内边距里，整块都留在侧栏内，不再出界。
   background 原来写 --color-bg-elevated，tokens.css 里没有这个变量，
   浮窗根本是透明底，内容直接叠在侧栏菜单上；改用真实卡片面 */
.account-pop {
  position: absolute;
  left: 0;
  bottom: calc(100% + 8px);
  z-index: 50;
  width: 200px;
  max-width: calc(100vw - 3rem);
  padding: 12px;
  border-radius: 16px;
  background: var(--color-card-surface);
  border: 1px solid var(--color-border);
  box-shadow: 0 12px 32px var(--color-shadow);
}
</style>