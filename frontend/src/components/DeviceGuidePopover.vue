<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import AppIcon from '@/components/AppIcon.vue'

/**
 * 设备接入引导浮层。
 *
 * 四类来源各有一套步骤，当前步高亮、每步一个「下一步」。
 * 复用账号浮窗的遮罩与定位口径：点外面或按 Esc 关闭，不自己算锚点位置。
 */
type GuideKey = 'huawei' | 'xiaomi' | 'bluetooth' | 'file'

interface GuideStep {
  title: string
  detail: string
}

const props = defineProps<{
  provider: GuideKey
  /** 最后一步按钮的文案。没有它就意味着这一步只能读、不能做 */
  actionLabel?: string
}>()
const emit = defineEmits<{ close: []; action: [] }>()

const GUIDES: Record<GuideKey, { title: string; steps: GuideStep[] }> = {
  huawei: {
    title: '华为手表接入',
    steps: [
      { title: '点绑定按钮', detail: '在「华为手表」标签下点「绑定华为手表」，会跳到华为账号页' },
      { title: '登录并同意授权', detail: '用华为账号扫码或登录，同意 Health Kit 读取步数' },
      { title: '回跳同步', detail: '授权完成回到本页，点「同步步数」拉取最近数据' },
    ],
  },
  xiaomi: {
    title: '小米运动健康接入',
    steps: [
      { title: '等接入开通', detail: '小米通道还在开通中，开通后这一栏会出现授权按钮' },
      { title: '授权小米账号', detail: '点「授权小米账号」，登录同意后回到本页同步' },
    ],
  },
  bluetooth: {
    title: '蓝牙设备接入',
    steps: [
      { title: '检测浏览器能力', detail: '确认 navigator.bluetooth 可用，且页面是 https 或 localhost' },
      { title: '选择设备', detail: '在浏览器弹窗里选中蓝牙心率设备' },
      { title: '读一次', detail: '连接后读一次心率，读数会先记为待确认' },
    ],
  },
  file: {
    title: '文件导入',
    steps: [
      { title: '上传报告', detail: '在个人中心上传体检报告或化验单' },
      { title: '回来确认', detail: '解析结果逐条确认后写入，这里只显示已落成台账的来源' },
    ],
  },
}

const rendered = computed(() => GUIDES[props.provider])
const step = ref(0)

const root = ref<HTMLElement | null>(null)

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
})
</script>

<template>
  <div ref="root" class="device-guide" role="dialog" aria-label="设备接入引导">
    <div class="flex items-center justify-between gap-2">
      <p class="text-[13px] font-medium">{{ rendered.title }}</p>
      <button class="btn btn-ghost !px-2" type="button" aria-label="关闭引导" @click="emit('close')">
        <AppIcon name="close" :size="16" />
      </button>
    </div>

    <ol class="mt-3 flex flex-col gap-2">
      <li
        v-for="(item, index) in rendered.steps"
        :key="item.title"
        class="rounded-[12px] px-2.5 py-2"
        :style="{
          background: index === step ? 'color-mix(in srgb, var(--color-primary) 10%, transparent)' : 'transparent',
          border: index === step ? '1px solid color-mix(in srgb, var(--color-primary) 35%, transparent)' : '1px solid transparent',
        }"
      >
        <div class="flex items-center gap-2">
          <span
            class="flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[11px]"
            :style="{
              background: index === step ? 'var(--color-primary)' : 'var(--color-bg-secondary)',
              color: index === step ? 'var(--color-bg)' : 'var(--color-text-secondary)',
            }"
          >
            {{ index + 1 }}
          </span>
          <span class="text-[12px] font-medium">{{ item.title }}</span>
        </div>
        <p class="mt-1 pl-6 text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">{{ item.detail }}</p>
      </li>
    </ol>

    <div class="mt-3 flex items-center justify-between gap-2">
      <button class="btn btn-ghost !px-3 !py-1 text-[11px]" type="button" :disabled="step === 0" @click="step -= 1">
        上一步
      </button>
      <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        {{ step + 1 }} / {{ rendered.steps.length }}
      </span>
      <!-- 末步不再是禁用的「下一步」。它要么给出真正能点的动作，
           要么明说现在还不能做——禁用一个按钮最让人摸不着头脑 -->
      <button
        v-if="step < rendered.steps.length - 1"
        class="btn btn-primary !px-3 !py-1 text-[11px]"
        type="button"
        @click="step += 1"
      >
        下一步
      </button>
      <button
        v-else-if="actionLabel"
        class="btn btn-primary !px-3 !py-1 text-[11px]"
        type="button"
        @click="emit('action')"
      >
        {{ actionLabel }}
      </button>
      <span v-else class="text-[11px] px-1" :style="{ color: 'var(--color-text-tertiary)' }">
        暂不可操作
      </span>
    </div>
  </div>
</template>

<style scoped>
/* 浮窗挂在触发按钮下方。触发按钮贴卡片右边缘，所以浮窗向右对齐按钮的右边界，
   这样它朝左展开、不会顶出卡片。窄屏时宽度压到视口内 */
.device-guide {
  position: absolute;
  right: 0;
  top: calc(100% + 8px);
  z-index: 50;
  width: 260px;
  max-width: calc(100vw - 3rem);
  padding: 12px;
  border-radius: 16px;
  background: var(--color-card-surface);
  border: 1px solid var(--color-border);
  box-shadow: 0 12px 32px var(--color-shadow);
}
</style>