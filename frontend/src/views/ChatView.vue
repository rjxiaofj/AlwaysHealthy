<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

import { chatApi } from '@/api'
import { streamMessage, streamResume } from '@/api/stream'
import type { ChatMessage, ConfirmationPayload, Conversation, PendingRun } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import AppLogo from '@/components/AppLogo.vue'
import EmptyState from '@/components/EmptyState.vue'
import UserAvatar from '@/components/UserAvatar.vue'
import { useToastStore } from '@/stores/toast'
import { isAbortError } from '@/utils/abort'
import { shouldSubmitOnEnter } from '@/utils/keyboard'

const toast = useToastStore()
const conversations = ref<Conversation[]>([])
const activeId = ref('')
const messages = ref<ChatMessage[]>([])
const input = ref('')
const sending = ref(false)
const progress = ref('')
const streamingText = ref('')
const confirmation = ref<ConfirmationPayload | null>(null)
const feedback = ref('')
const feedbackOpen = ref(false)
const scroller = ref<HTMLDivElement | null>(null)
const conversationDrawer = ref(false)
const conversationsCollapsed = ref(false)

const activeTitle = computed(() => conversations.value.find((item) => item.id === activeId.value)?.title || '新的健康对话')
const canSend = computed(() => input.value.trim().length > 0 && !sending.value)

// 一次只有一个流在跑。切页、重发都要把上一个掐掉，否则晚到的 token 会拼进新消息里
let controller: AbortController | null = null
let destroyed = false

function startStream(): AbortSignal {
  controller?.abort()
  controller = new AbortController()
  return controller.signal
}

async function scrollToBottom() {
  await nextTick()
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight, behavior: 'smooth' })
}

async function loadConversations() {
  conversations.value = await chatApi.list()
  if (!activeId.value && conversations.value.length) {
    await openConversation(conversations.value[0].id)
  }
}

async function openConversation(id: string) {
  activeId.value = id
  confirmation.value = null
  conversationDrawer.value = false
  messages.value = await chatApi.messages(id)
  // 刷新页面后 SSE 里的确认卡片已经丢了。后端把 interrupt 的 approval_type/message/summary
  // 落在 waiting_user 运行的 meta 里，这里读回来重新画卡片，用户不用把整段描述再发一遍
  try {
    const detail = await chatApi.detail(id)
    confirmation.value = confirmationFromPending(detail.pending)
  } catch {
    // 恢复失败不挡着看历史消息，用户仍可继续发新消息
  }
  await scrollToBottom()
}

function confirmationFromPending(pending: PendingRun | null): ConfirmationPayload | null {
  const meta = pending?.meta || {}
  const approvalType = meta.approval_type
  if (pending?.status !== 'waiting_user' || (approvalType !== 'profile' && approvalType !== 'plan')) {
    return null
  }
  const summary = meta.summary
  return {
    run_id: pending.run_id,
    approval_type: approvalType,
    message: typeof meta.message === 'string' ? meta.message : '',
    summary: summary && typeof summary === 'object' ? (summary as Record<string, unknown>) : {},
    assessment_id: typeof meta.assessment_id === 'string' ? meta.assessment_id : null,
    plan_id: typeof meta.plan_id === 'string' ? meta.plan_id : null,
    plan_version_id: typeof meta.plan_version_id === 'string' ? meta.plan_version_id : null,
  }
}

async function newConversation() {
  const created = await chatApi.create()
  activeId.value = created.id
  messages.value = []
  confirmation.value = null
  conversationDrawer.value = false
  await loadConversations()
}

function handleEvent(event: string, data: Record<string, unknown>) {
  if (event === 'node_progress') {
    progress.value = String(data.message || '正在处理')
  } else if (event === 'token') {
    streamingText.value += String(data.content || '')
    scrollToBottom()
  } else if (event === 'confirmation_required') {
    confirmation.value = data as unknown as ConfirmationPayload
    feedbackOpen.value = false
    feedback.value = ''
    scrollToBottom()
  } else if (event === 'run_error') {
    toast.error(String(data.message || '执行失败'))
    // 确认过期被拒、或执行本身失败，卡片都不能再留着让人反复点
    confirmation.value = null
    feedbackOpen.value = false
  }
}

async function refreshMessages() {
  if (!activeId.value) return
  messages.value = await chatApi.messages(activeId.value)
  await loadConversations()
  if (!confirmation.value) {
    try {
      const detail = await chatApi.detail(activeId.value)
      confirmation.value = confirmationFromPending(detail.pending)
    } catch {
      // 读不到 pending 就保持无卡片，不影响消息本身
    }
  }
  await scrollToBottom()
}

async function send() {
  if (!canSend.value) return
  if (!activeId.value) await newConversation()
  const content = input.value.trim()
  input.value = ''
  sending.value = true
  // 待确认时又发了新消息：旧卡片作废。后端会把那条 waiting_user run 标成 cancelled，
  // 前端若还留着卡片，点下去只会拿到「确认已过期」
  confirmation.value = null
  feedbackOpen.value = false
  feedback.value = ''
  progress.value = '正在连接'
  streamingText.value = ''
  messages.value.push({
    id: `local-${Date.now()}`,
    role: 'user',
    content,
    message_type: 'text',
    meta: {},
    created_at: new Date().toISOString(),
  })
  await scrollToBottom()

  try {
    await streamMessage(activeId.value, content, handleEvent, startStream())
  } catch (error) {
    // 主动取消（离开页面、又发了一条）不弹提示，那是用户自己的动作
    if (!isAbortError(error)) {
      // 先把这段描述放回输入框再提示：一次网络失败不该让用户重打整段健康信息
      if (!input.value.trim()) input.value = content
      toast.error(error instanceof Error ? error.message : '发送失败')
    }
  } finally {
    sending.value = false
    progress.value = ''
    streamingText.value = ''
    if (!destroyed) await refreshMessages()
  }
}

function onKeydown(event: KeyboardEvent) {
  if (!shouldSubmitOnEnter(event)) return
  // 拦默认行为放在判断之后：组字时的回车要留给输入法
  event.preventDefault()
  send()
}

async function resume(decision: 'approve' | 'modify' | 'reject') {
  if (!confirmation.value) return
  const target = confirmation.value
  if (decision === 'modify' && !feedback.value.trim()) {
    feedbackOpen.value = true
    return
  }

  sending.value = true
  progress.value = '正在恢复工作流'
  try {
    await streamResume(
      target.run_id,
      {
        approval_type: target.approval_type,
        decision,
        business_id: target.plan_id,
        version_id: target.plan_version_id,
        feedback: decision === 'modify' ? feedback.value : null,
      },
      handleEvent,
      startStream(),
    )
    if (decision === 'approve' || decision === 'reject') confirmation.value = null
  } catch (error) {
    if (!isAbortError(error)) toast.error(error instanceof Error ? error.message : '确认失败')
  } finally {
    sending.value = false
    progress.value = ''
    streamingText.value = ''
    if (!destroyed) await refreshMessages()
  }
}

function sourcesOf(item: ChatMessage): string[] {
  const sources = item.meta?.sources
  if (!Array.isArray(sources)) return []
  return sources.map((source) => String((source as Record<string, unknown>).title || '')).filter(Boolean)
}

function summaryLines(): string[] {
  const summary = confirmation.value?.summary || {}
  if (confirmation.value?.approval_type === 'profile') {
    const lines = [
      `年龄 ${summary.age ?? '未提供'}`,
      `性别 ${summary.sex === 'male' ? '男' : summary.sex === 'female' ? '女' : '未提供'}`,
      `身高 ${summary.height_cm ? `${summary.height_cm} cm` : '未提供'}`,
      `体重 ${summary.weight_kg ? `${summary.weight_kg} kg` : '未提供'}`,
      `BMI ${summary.bmi ?? '未计算'}`,
    ]
    if (summary.waist_cm) lines.push(`腰围 ${summary.waist_cm} cm`)
    if (summary.systolic_bp) lines.push(`血压 ${summary.systolic_bp}/${summary.diastolic_bp} mmHg`)
    const missing = (summary.missing_fields as string[]) || []
    if (missing.length) lines.push(`仍缺少 ${missing.join('、')}`)
    return lines
  }
  return [
    `计划 ${summary.title ?? ''}`,
    `周期 ${summary.duration_days ?? ''} 天，共 ${summary.task_count ?? 0} 项任务`,
    `目标 ${summary.goal ?? ''}`,
  ]
}

onMounted(async () => {
  await loadConversations()
  if (!conversations.value.length) await newConversation()
})

onBeforeUnmount(() => {
  // 离开页面时把还开着的流掐掉，不然它会在后台读完再往已卸载的组件里塞数据
  destroyed = true
  controller?.abort()
})
</script>

<template>
  <div class="flex h-full min-h-0">
    <!-- 折叠用宽度过渡，不再切换 grid 模板：整块高度由 section 撑满，收起时只把左栏宽压到 0，
         聊天区宽度平滑补齐，不会因为模板列数突变而跳动。内层固定 230px 防止动画中文本换行 -->
    <aside
      class="conversation-rail glass card-pad-sm hidden shrink-0 flex-col md:flex"
      :class="{ 'is-collapsed': conversationsCollapsed }"
      :aria-hidden="conversationsCollapsed"
    >
      <div class="flex h-full min-w-0 flex-col">
        <div class="mb-3 flex items-center justify-between gap-2">
          <span class="truncate text-[12px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">会话列表</span>
          <button
            class="rail-toggle btn btn-ghost !px-1.5"
            type="button"
            title="收起会话列表"
            aria-label="收起会话列表"
            @click="conversationsCollapsed = true"
          >
            <AppIcon name="chevron-left" :size="16" />
          </button>
        </div>
        <button class="btn btn-primary mb-3 w-full" @click="newConversation">新建对话</button>
        <div class="conversation-list scroll-thin flex-1 overflow-y-auto">
          <button
            v-for="item in conversations"
            :key="item.id"
            class="conversation-item mb-1 w-full rounded-[14px] px-3 py-2 text-left text-[12px]"
            :class="{ 'is-selected': item.id === activeId }"
            @click="openConversation(item.id)"
          >
            <p class="truncate font-medium">{{ item.title }}</p>
            <p class="truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ item.last_message || '暂无消息' }}
            </p>
          </button>
        </div>
      </div>
    </aside>

    <section class="glass-strong flex min-h-0 min-w-0 flex-1 flex-col">
      <header class="flex items-center justify-between gap-3 border-b px-5 py-3" :style="{ borderColor: 'var(--color-border)' }">
        <div class="flex min-w-0 items-center gap-2">
          <button
            v-if="conversationsCollapsed"
            class="btn btn-ghost hidden !px-2 md:inline-flex"
            title="展开会话列表"
            aria-label="展开会话列表"
            @click="conversationsCollapsed = false"
          >
            <AppIcon name="chevron-right" />
          </button>
          <button class="btn btn-ghost !px-2 md:hidden" aria-label="打开会话列表" @click="conversationDrawer = true">
            <AppIcon name="menu" />
          </button>
          <div class="min-w-0">
            <p class="truncate text-[13px] font-medium">{{ activeTitle }}</p>
            <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              紧急症状会被优先识别，普通建议不会覆盖紧急提示
            </p>
          </div>
        </div>
        <span v-if="progress" class="chip chip-muted shrink-0">{{ progress }}</span>
      </header>

      <div ref="scroller" class="scroll-thin flex-1 space-y-4 overflow-y-auto px-5 py-5">
        <EmptyState
          v-if="!messages.length && !streamingText"
          title="描述你的基本情况"
          description="例如：我今年 39 岁，男，身高 175，体重 88 公斤，血压 150/95，每周运动 1 天"
        />

        <div
          v-for="item in messages"
          :key="item.id"
          class="flex items-start gap-2"
          :class="item.role === 'user' ? 'justify-end' : 'justify-start'"
        >
          <div v-if="item.role !== 'user'" class="mt-0.5 shrink-0">
            <AppLogo :size="28" />
          </div>
          <div
            class="max-w-[76%] whitespace-pre-wrap rounded-[18px] px-4 py-3 text-[13px] leading-relaxed"
            :style="
              item.role === 'user'
                ? { background: 'var(--color-primary)', color: 'var(--color-bg)' }
                : {
                    background: 'var(--color-surface-glass)',
                    border: `1px solid ${item.message_type === 'emergency' ? 'rgba(217,67,67,0.45)' : 'var(--color-border)'}`,
                  }
            "
          >
            {{ item.content }}
            <div v-if="sourcesOf(item).length" class="mt-2 border-t pt-2 text-[11px]" :style="{ borderColor: 'var(--color-border)', color: 'var(--color-text-tertiary)' }">
              依据：{{ sourcesOf(item).join('、') }}
            </div>
          </div>
          <div v-if="item.role === 'user'" class="mt-0.5 shrink-0">
            <UserAvatar :size="28" />
          </div>
        </div>

        <div v-if="streamingText || (sending && !streamingText)" class="flex items-start justify-start gap-2">
          <div class="mt-0.5 shrink-0">
            <AppLogo :size="28" />
          </div>
          <div
            class="max-w-[76%] whitespace-pre-wrap rounded-[18px] border px-4 py-3 text-[13px] leading-relaxed"
            :style="{ background: 'var(--color-surface-glass)', borderColor: 'var(--color-border)' }"
          >
            <span v-if="streamingText">{{ streamingText }}</span>
            <span v-else class="typing-dots" role="status" aria-label="智能助手正在思考">
              <span /><span /><span />
            </span>
          </div>
        </div>

        <div v-if="confirmation" class="glass-strong card-pad-sm">
          <p class="text-[13px] font-medium">{{ confirmation.message }}</p>
          <ul class="mt-2 flex flex-col gap-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
            <li v-for="line in summaryLines()" :key="line">{{ line }}</li>
          </ul>

          <textarea
            v-if="feedbackOpen"
            v-model="feedback"
            class="field mt-3 h-20 resize-none"
            placeholder="说明需要调整的地方"
          />

          <div class="mt-3 flex flex-wrap gap-2">
            <button class="btn btn-primary" :disabled="sending" @click="resume('approve')">
              {{ confirmation.approval_type === 'profile' ? '信息正确，继续' : '确认启用计划' }}
            </button>
            <button class="btn btn-ghost" :disabled="sending" @click="feedbackOpen ? resume('modify') : (feedbackOpen = true)">
              {{ confirmation.approval_type === 'profile' ? '需要补充' : '要求修改' }}
            </button>
            <button class="btn btn-danger" :disabled="sending" @click="resume('reject')">放弃</button>
          </div>
        </div>
      </div>

      <footer class="border-t px-4 py-3" :style="{ borderColor: 'var(--color-border)' }">
        <div class="flex items-end gap-2">
          <textarea
            v-model="input"
            rows="1"
            class="field max-h-[120px] resize-none"
            placeholder="输入健康描述或问题，Enter 发送，Shift + Enter 换行"
            :disabled="sending"
            @keydown="onKeydown"
          />
          <button class="btn btn-primary" :disabled="!canSend" @click="send">
            {{ sending ? '处理中' : '发送' }}
          </button>
        </div>
      </footer>
    </section>

    <transition name="fade">
      <div v-if="conversationDrawer" class="fixed inset-0 z-40 md:hidden">
        <div class="absolute inset-0 bg-black/20" @click="conversationDrawer = false" />
        <div class="glass-strong card-pad-sm absolute bottom-3 left-3 top-3 flex w-[250px] flex-col">
          <div class="mb-3 flex items-center justify-between">
            <span class="text-[13px] font-semibold">会话列表</span>
            <button class="btn btn-ghost !px-2" aria-label="关闭会话列表" @click="conversationDrawer = false">
              <AppIcon name="close" />
            </button>
          </div>
          <button class="btn btn-primary mb-3 w-full" @click="newConversation">新建对话</button>
          <div class="scroll-thin flex-1 overflow-y-auto">
            <button
              v-for="item in conversations"
              :key="item.id"
              class="conversation-item mb-1 w-full rounded-[14px] px-3 py-2 text-left text-[12px]"
              :class="{ 'is-selected': item.id === activeId }"
              @click="openConversation(item.id)"
            >
              <p class="truncate font-medium">{{ item.title }}</p>
              <p class="truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ item.last_message || '暂无消息' }}
              </p>
            </button>
          </div>
        </div>
      </div>
    </transition>
  </div>
</template>

<style scoped>
/* 折叠只改宽度并裁切内容，动画过程中文字不重排、不换行 */
.conversation-rail {
  width: 230px;
  margin-right: 1rem;
  overflow: hidden;
  transition:
    width 220ms ease,
    margin-right 220ms ease,
    opacity 150ms ease,
    padding 220ms ease;
}

.conversation-rail.is-collapsed {
  width: 0;
  margin-right: 0;
  padding-left: 0;
  padding-right: 0;
  border-width: 0;
  opacity: 0;
}

/* 会话项占满可用宽度并留出一条滚动条的位置，避免贴边溢出到卡片圆角外 */
.conversation-list {
  margin-right: -6px;
  padding-right: 6px;
}

.conversation-list .conversation-item {
  display: block;
  box-sizing: border-box;
  border: 1px solid transparent;
  color: var(--color-text-primary);
  cursor: pointer;
  transition:
    background 140ms ease,
    border-color 140ms ease;
}

.conversation-list .conversation-item:hover {
  background: var(--color-surface-active);
}

.conversation-list .conversation-item.is-selected {
  background: var(--color-surface-active);
  border-color: var(--color-border);
}

.typing-dots {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 18px;
}

.typing-dots span {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--color-text-tertiary);
  animation: chat-thinking 1.2s infinite ease-in-out;
}

.typing-dots span:nth-child(2) {
  animation-delay: 0.15s;
}

.typing-dots span:nth-child(3) {
  animation-delay: 0.3s;
}

@keyframes chat-thinking {
  0%,
  80%,
  100% {
    opacity: 0.25;
    transform: translateY(0);
  }
  40% {
    opacity: 1;
    transform: translateY(-3px);
  }
}

@media (prefers-reduced-motion: reduce) {
  .typing-dots span {
    animation: none;
    opacity: 0.6;
  }
}
</style>
