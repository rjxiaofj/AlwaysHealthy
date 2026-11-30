<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref } from 'vue'

import { authApi } from '@/api'
import type { UserInfo } from '@/api/types'
import UserAvatar from '@/components/UserAvatar.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const emit = defineEmits<{ saved: [user: UserInfo] }>()
const auth = useAuthStore()
const toast = useToastStore()
const canvas = ref<HTMLCanvasElement | null>(null)
const hasImage = ref(false)
const busy = ref(false)
const zoom = ref(1)
let image: HTMLImageElement | null = null
let objectUrl = ''

function clearImage() {
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  objectUrl = ''
  image = null
  hasImage.value = false
  zoom.value = 1
}

function draw(target: HTMLCanvasElement, size: number) {
  if (!image) return
  const context = target.getContext('2d')
  if (!context) throw new Error('当前浏览器不支持头像裁剪')
  target.width = size
  target.height = size
  const scale = Math.max(size / image.naturalWidth, size / image.naturalHeight) * zoom.value
  const width = image.naturalWidth * scale
  const height = image.naturalHeight * scale
  context.clearRect(0, 0, size, size)
  context.drawImage(image, (size - width) / 2, (size - height) / 2, width, height)
}

async function selectImage(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
    toast.error('头像只允许 JPG、PNG、WEBP 图片')
    input.value = ''
    return
  }
  if (file.size > 10 * 1024 * 1024) {
    toast.error('原始图片不能超过 10MB')
    input.value = ''
    return
  }
  clearImage()
  objectUrl = URL.createObjectURL(file)
  const nextImage = new Image()
  nextImage.onload = async () => {
    image = nextImage
    hasImage.value = true
    await nextTick()
    if (canvas.value) draw(canvas.value, 256)
  }
  nextImage.onerror = () => {
    clearImage()
    toast.error('图片无法读取，请换一张')
  }
  nextImage.src = objectUrl
  input.value = ''
}

function redraw() {
  if (canvas.value) draw(canvas.value, 256)
}

async function save() {
  if (!image) return
  busy.value = true
  try {
    const output = document.createElement('canvas')
    draw(output, 512)
    const blob = await new Promise<Blob>((resolve, reject) => {
      output.toBlob((result) => (result ? resolve(result) : reject(new Error('头像裁剪失败'))), 'image/jpeg', 0.9)
    })
    const updated = await authApi.uploadAvatar(blob)
    auth.user = updated
    emit('saved', updated)
    clearImage()
    toast.success('头像已更新')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '头像上传失败')
  } finally {
    busy.value = false
  }
}

onBeforeUnmount(clearImage)
</script>

<template>
  <div class="flex flex-col gap-4">
    <div class="flex items-center gap-3">
      <UserAvatar :size="64" />
      <div class="min-w-0">
        <p class="text-[13px] font-medium">{{ auth.user?.username || '我的头像' }}</p>
        <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          头像只本人可见，上传后显示在侧边栏底部
        </p>
      </div>
    </div>

    <label class="btn btn-ghost w-fit cursor-pointer" :class="{ 'pointer-events-none opacity-60': busy }">
      选择图片
      <input class="hidden" type="file" accept=".jpg,.jpeg,.png,.webp" :disabled="busy" data-testid="avatar-file" @change="selectImage" />
    </label>

    <div v-if="hasImage" class="flex flex-col gap-3 rounded-[16px] border p-3" :style="{ borderColor: 'var(--color-border)' }">
      <canvas ref="canvas" class="mx-auto h-48 w-48 rounded-full border" :style="{ borderColor: 'var(--color-border)' }" aria-label="头像裁剪预览" />
      <label class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">
        中心裁剪 · 缩放 {{ zoom.toFixed(1) }} 倍
        <input v-model.number="zoom" class="mt-2 w-full" type="range" min="1" max="3" step="0.1" aria-label="头像缩放" @input="redraw" />
      </label>
      <div class="flex gap-2">
        <button class="btn btn-primary" type="button" :disabled="busy" @click="save">{{ busy ? '上传中' : '保存头像' }}</button>
        <button class="btn btn-ghost" type="button" :disabled="busy" @click="clearImage">取消</button>
      </div>
    </div>
    <p v-else class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
      支持 JPG、PNG、WEBP，选择后可预览中心裁剪并调整缩放。
    </p>
  </div>
</template>
