<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { chatApi, planApi } from '@/api'
import { streamMessage, streamMessageWithImages, streamResume } from '@/api/stream'
import type {
  ChatMessage,
  ConfirmationPayload,
  Conversation,
  HistoryCandidate,
  HistoryChoice,
  PendingRun,
  PlanPendingTask,
} from '@/api/types'
import AgentTracePanel from '@/components/AgentTracePanel.vue'
import AppIcon from '@/components/AppIcon.vue'
import AppLogo from '@/components/AppLogo.vue'
import ChangeCard, { type ChangeCardMeta } from '@/components/ChangeCard.vue'
import ConversationItem from '@/components/ConversationItem.vue'
import EmptyState from '@/components/EmptyState.vue'
import UserAvatar from '@/components/UserAvatar.vue'
import { useToastStore } from '@/stores/toast'
import { isAbortError } from '@/utils/abort'
import { type AgentTraceStep, applyNodeProgress, createInitialTrace, finalizeTrace } from '@/utils/agentTrace'
import { parseChatBlocks } from '@/utils/chatFormat'
import { weekdayLabel } from '@/utils/datetime'
import { shouldSubmitOnEnter } from '@/utils/keyboard'
import { categoryLabel, tasteClass } from '@/views/planLogic'

const toast = useToastStore()
const router = useRouter()
const conversations = ref<Conversation[]>([])
const activeId = ref('')
const messages = ref<ChatMessage[]>([])

/**
 * 气泡里只放真正的对话内容。
 *
 * message_type='confirm' 是后端在每次弹确认卡时顺手存进会话的卡片文案
 * （「计划需要你确认后才会生效」这类）。这些话由确认卡本身承载，
 * 再当普通气泡渲染一遍，用户就会看到同一句重复三四行——
 * 调一次计划就多一行。确认卡当前状态由 pending run 恢复，不靠这些消息。
 *
 * message_type='change_card' 不同：它是一条独立的修改记录，内容与 meta 都要展示，
 * 交给 ChangeCard 渲染，不能当普通气泡当纯文本吐出来
 */
const visibleMessages = computed(() => messages.value.filter((item) => item.message_type !== 'confirm'))
const input = ref('')
const sending = ref(false)
const progress = ref('')
type LoadingMode = 'chat' | 'plan_generate' | 'plan_modify' | 'assess' | 'confirm'
const loadingMode = ref<LoadingMode>('chat')

// 不同任务场景下的阶段提示，让等待过程符合当前动作逻辑
const LOADING_PRESETS: Record<Exclude<LoadingMode, 'chat' | 'confirm'>, { title: string; hints: string[] }> = {
  plan_modify: {
    title: '正在按你的要求修改计划',
    hints: ['正在定位需要修改的任务', '正在更新任务内容与时间安排', '正在核对其他任务保持不变'],
  },
  plan_generate: {
    title: '正在制定健康管理计划',
    hints: ['正在结合你的健康档案排程', '正在生成每日任务与三餐安排', '正在校验计划强度与合理性'],
  },
  assess: {
    title: '正在进行健康风险评估',
    hints: ['正在汇总体征与历史指标', '正在逐项评估风险维度', '正在整理个性化建议与报告'],
  },
}

const hintIndex = ref(0)
let hintTimer: ReturnType<typeof setInterval> | null = null

const activePreset = computed(() => {
  if (loadingMode.value === 'chat' || loadingMode.value === 'confirm') return null
  return LOADING_PRESETS[loadingMode.value]
})

const loaderTitle = computed(() => {
  if (activePreset.value) return activePreset.value.title
  return progress.value || '正在思考回复'
})

const loaderHint = computed(() => {
  const preset = activePreset.value
  if (!preset) return ''
  return preset.hints[hintIndex.value % preset.hints.length]
})

function startHintRotation(mode: Exclude<LoadingMode, 'chat' | 'confirm'>) {
  if (loadingMode.value === mode && hintTimer) return
  stopHintRotation()
  loadingMode.value = mode
  hintIndex.value = 0
  hintTimer = setInterval(() => {
    const preset = LOADING_PRESETS[mode]
    hintIndex.value = (hintIndex.value + 1) % preset.hints.length
  }, 1800)
}

function stopHintRotation() {
  if (hintTimer) {
    clearInterval(hintTimer)
    hintTimer = null
  }
  hintIndex.value = 0
}
const streamingText = ref('')
function localTodayIso() {
  const now = new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}
const planStartDate = ref(localTodayIso())
// 智能体协作轨迹：任务执行时自动展开并运行小圆圈加载动画，任务结束后自动折叠并停止动画。
// 每轮完成的轨迹按对应助手消息 id 分别保存，避免新一轮覆盖上一轮的历史步骤。
interface ArchivedTrace {
  steps: AgentTraceStep[]
  expanded: boolean
  failed?: boolean
  stopped?: boolean
  errorMessage?: string
}
const traceSteps = ref<AgentTraceStep[]>([])
const traceExpanded = ref(false)
const traceFailed = ref(false)
const traceErrorMessage = ref('')
const traceHistory = ref<Record<string, ArchivedTrace>>({})
const traceAfterHistory = ref<Record<string, ArchivedTrace>>({})
const unanchoredTrace = ref<ArchivedTrace | null>(null)
const sourcesExpanded = ref<Record<string, boolean>>({})
const confirmation = ref<ConfirmationPayload | null>(null)

interface ClarifyCardData {
  topic: string
  prompt: string
  options: string[]
  placeholder: string
}
const clarifySelected = ref<string[]>([])
const clarifyNote = ref('')
const clarifySubmittedFor = ref('')

function resetTrace() {
  manualStopping = false
  traceSteps.value = []
  traceExpanded.value = false
  traceFailed.value = false
  traceErrorMessage.value = ''
  traceHistory.value = {}
  traceAfterHistory.value = {}
  unanchoredTrace.value = null
  sourcesExpanded.value = {}
}

function toggleSources(messageId: string) {
  sourcesExpanded.value = {
    ...sourcesExpanded.value,
    [messageId]: !sourcesExpanded.value[messageId],
  }
}

function sourcesInlineText(item: ChatMessage): string {
  return sourcesOf(item)
    .map((title, idx) => `${title} [${idx + 1}]`)
    .join('   ·   ')
}

function toggleActiveTrace() {
  traceExpanded.value = !traceExpanded.value
}

function toggleHistoryTrace(messageId: string) {
  const entry = traceHistory.value[messageId]
  if (!entry) return
  traceHistory.value = {
    ...traceHistory.value,
    [messageId]: { ...entry, expanded: !entry.expanded },
  }
}

function toggleAfterHistoryTrace(messageId: string) {
  const entry = traceAfterHistory.value[messageId]
  if (!entry) return
  traceAfterHistory.value = {
    ...traceAfterHistory.value,
    [messageId]: { ...entry, expanded: !entry.expanded },
  }
}

function toggleUnanchoredTrace() {
  if (!unanchoredTrace.value) return
  unanchoredTrace.value = {
    ...unanchoredTrace.value,
    expanded: !unanchoredTrace.value.expanded,
  }
}

function archiveCompletedTrace(finished: AgentTraceStep[], failed: boolean, errorMessage: string, stopped = false) {
  if (!finished.length && !failed && !stopped) return
  const lastVisible = visibleMessages.value[visibleMessages.value.length - 1]
  // 只有当本轮确实落库了新的可见助手消息（位于末尾）时才挂在助手消息上方；
  // 否则（例如弹出确认卡或执行失败）挂在本轮用户消息下方，避免下一轮发新消息时被覆盖丢失
  if (!failed && lastVisible?.role === 'assistant' && !traceHistory.value[lastVisible.id]) {
    traceHistory.value = {
      ...traceHistory.value,
      [lastVisible.id]: { steps: finished, expanded: false, failed: false, stopped, errorMessage: '' },
    }
    unanchoredTrace.value = null
    return
  }
  const lastUser = [...visibleMessages.value].reverse().find((item) => item.role === 'user')
  if (lastUser?.id) {
    traceAfterHistory.value = {
      ...traceAfterHistory.value,
      [lastUser.id]: { steps: finished, expanded: false, failed, stopped, errorMessage },
    }
    unanchoredTrace.value = null
  } else {
    unanchoredTrace.value = { steps: finished, expanded: false, failed, stopped, errorMessage }
  }
}
// 既往史确认卡的逐条选择。key 是候选 id，value 是三选之一；
// 卡片出现时按「有建议就先按建议、没建议就按原话」预填，用户不改也能直接提交
const historyChoices = ref<Record<string, HistoryChoice>>({})
// 允许用户在确认卡上直接纠正「本人病史 / 家族病史」，避免 AI 识别归类偏差时只能放弃
const historyTypes = ref<Record<string, 'personal' | 'family'>>({})
const feedback = ref('')
const feedbackOpen = ref(false)
// 计划确认卡的任务详情。卡片原来只画摘要，21 项任务一条都看不到，用户对着
// 「要求修改」的输入框不知道从哪改起。展开时按 plan_id 拉待确认版本的完整任务，
// 按日期分组，就地展开每条的做法与完成标准
const detailOpen = ref(false)
const detailTasks = ref<PlanPendingTask[]>([])
const detailCautions = ref<string[]>([])
const detailBasis = ref<Array<{ title: string | null; version: string | null }>>([])
const detailLoading = ref(false)
const detailError = ref('')
// 展开到哪一条的「做法/完成标准」。key 是任务 id，只影响那一行的展开态
const openedTask = ref<Record<string, boolean>>({})
const scroller = ref<HTMLDivElement | null>(null)
const conversationDrawer = ref(false)
const conversationsCollapsed = ref(false)
// 待发送的图片。选中的是本地 File，预览用 createObjectURL，提交后要 revoke 防内存泄漏
const imageFiles = ref<File[]>([])
const imagePreviews = ref<string[]>([])
const imageInput = ref<HTMLInputElement | null>(null)

const activeTitle = computed(() => conversations.value.find((item) => item.id === activeId.value)?.title || '新的健康对话')
// 有文字或有图片就能发；只有图片、没文字也允许
const canSend = computed(() => (input.value.trim().length > 0 || imageFiles.value.length > 0) && !sending.value)

// 一次只有一个流在跑。切页、重发都要把上一个掐掉，否则晚到的 token 会拼进新消息里
let controller: AbortController | null = null
let destroyed = false
// 区分用户主动点「停止」与切页/新流顶替的被动 abort；runSeq 防止已停旧流的迟到收尾覆盖新流状态
let manualStopping = false
let runSeq = 0

function stopGeneration() {
  if (!sending.value) return
  manualStopping = true
  controller?.abort()
  sending.value = false
}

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
  clarifySelected.value = []
  clarifyNote.value = ''
  resetPlanDetail()
  resetTrace()
  conversationDrawer.value = false
  messages.value = await chatApi.messages(id)
  // 刷新页面后 SSE 里的确认卡片已经丢了。后端把 interrupt 的 approval_type/message/summary
  // 落在 waiting_user 运行的 meta 里，这里读回来重新画卡片，用户不用把整段描述再发一遍
  try {
    const detail = await chatApi.detail(id)
    const restored = confirmationFromPending(detail.pending)
    // 刷新后恢复的历史确认卡同样要预填选择，否则一提交就是空的
    if (restored) setConfirmation(restored)
  } catch {
    // 恢复失败不挡着看历史消息，用户仍可继续发新消息
  }
  await scrollToBottom()
}

function historyItems(): HistoryCandidate[] {
  return confirmation.value ? historyItemsOf(confirmation.value) : []
}

function setConfirmation(payload: ConfirmationPayload) {
  confirmation.value = payload
  resetPlanDetail()
  // 计划确认卡默认展开：用户要看着任务才知道该改哪里。顺手把详情拉回来，
  // 这样卡片一出现内容就是齐的，不用再点一次
  if (payload.approval_type === 'plan' && payload.plan_id) {
    detailOpen.value = true
    void loadPlanDetail(payload.plan_id)
  }
  if (payload.approval_type !== 'history') {
    historyChoices.value = {}
    historyTypes.value = {}
    return
  }
  // 预填：有规范名建议就先按建议，没有就按原话。用户不动也能直接提交，
  // 但每一条都摆在眼前，改不改由他自己点 —— 这正是不许 AI 擅自改写的落点
  const initial: Record<string, HistoryChoice> = {}
  const initialTypes: Record<string, 'personal' | 'family'> = {}
  for (const item of historyItemsOf(payload)) {
    initial[item.id] = item.suggested_code ? 'normalized' : 'verbatim'
    initialTypes[item.id] = item.history_type === 'family' ? 'family' : 'personal'
  }
  historyChoices.value = initial
  historyTypes.value = initialTypes
}

function historyItemsOf(payload: ConfirmationPayload): HistoryCandidate[] {
  const raw = (payload.summary || {}).items
  if (!Array.isArray(raw)) return []
  return raw
    .filter((item) => item && typeof item === 'object')
    .map((item) => item as HistoryCandidate)
    .filter((item) => typeof item.id === 'string' && item.id.length > 0)
}

const TIME_DIVIDER_GAP_MS = 3 * 60 * 1000

function shouldShowTimeDivider(index: number): boolean {
  const current = visibleMessages.value[index]
  if (!current?.created_at) return false
  if (index === 0) return true
  const prev = visibleMessages.value[index - 1]
  if (!prev?.created_at) return true
  const curMs = new Date(current.created_at).getTime()
  const prevMs = new Date(prev.created_at).getTime()
  if (Number.isNaN(curMs) || Number.isNaN(prevMs)) return false
  return curMs - prevMs >= TIME_DIVIDER_GAP_MS
}

function formatDividerTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  if (sameDay) return `${hh}:${mm}`
  const yyyy = date.getFullYear()
  const mo = String(date.getMonth() + 1).padStart(2, '0')
  const dd = String(date.getDate()).padStart(2, '0')
  return `${yyyy}年${mo}月${dd}日 ${hh}:${mm}`
}

function confirmationFromPending(pending: PendingRun | null): ConfirmationPayload | null {
  const meta = pending?.meta || {}
  const approvalType = meta.approval_type
  const known =
    approvalType === 'profile' || approvalType === 'plan' || approvalType === 'plan_draft' || approvalType === 'history'
  if (pending?.status !== 'waiting_user' || !known) {
    return null
  }
  const summary = meta.summary
  return {
    run_id: pending.run_id,
    approval_type: approvalType as ConfirmationPayload['approval_type'],
    message: typeof meta.message === 'string' ? meta.message : '',
    summary: summary && typeof summary === 'object' ? (summary as Record<string, unknown>) : {},
    assessment_id: typeof meta.assessment_id === 'string' ? meta.assessment_id : null,
    plan_id: typeof meta.plan_id === 'string' ? meta.plan_id : null,
    plan_version_id: typeof meta.plan_version_id === 'string' ? meta.plan_version_id : null,
  }
}

function isUnusedConversation(item: Conversation): boolean {
  const preview = (item.last_message || '').trim()
  const title = (item.title || '').trim()
  return !preview && (!title || title === '新的健康对话')
}

async function newConversation(force = false) {
  // 已有未使用的空白会话时不重复新建，直接切过去避免左侧堆出一串空会话
  if (!force && conversations.value.length) {
    if (activeId.value && !messages.value.length && !sending.value) {
      clearImages()
      input.value = ''
      toast.push('当前已是空白对话，直接输入即可', 'info')
      return
    }
    const existingUnused = conversations.value.find((item) => isUnusedConversation(item))
    if (existingUnused) {
      clearImages()
      input.value = ''
      await openConversation(existingUnused.id)
      toast.push('已切换到未使用的空白对话', 'info')
      return
    }
  }
  const created = await chatApi.create()
  activeId.value = created.id
  messages.value = []
  confirmation.value = null
  resetPlanDetail()
  resetTrace()
  conversationDrawer.value = false
  // 新建对话要把输入区的残留状态清干净：待发图片、输入草稿、进度与流式残留。
  // 之前不清，上一轮选好的图会跟着飘到新对话的发送窗口里。
  clearImages()
  input.value = ''
  progress.value = ''
  streamingText.value = ''
  await loadConversations()
}

async function deleteConversation(id: string) {
  if (!window.confirm('删除这个对话？对话内容不可恢复。')) return
  try {
    await chatApi.remove(id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
    return
  }
  toast.success('已删除对话')
  // 删的是当前打开的这条：清空右侧，避免继续停在一条已经不存在的会话上
  if (id === activeId.value) {
    activeId.value = ''
    messages.value = []
    confirmation.value = null
    resetPlanDetail()
    resetTrace()
    clearImages()
    input.value = ''
  }
  await loadConversations()
  if (!activeId.value && conversations.value.length) await openConversation(conversations.value[0].id)
  else if (!conversations.value.length) await newConversation(true)
}

async function clearAllConversations() {
  if (!window.confirm('清空全部对话？所有历史记录都会删除，不可恢复。')) return
  try {
    await chatApi.clear()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '清空失败')
    return
  }
  toast.success('已清空全部对话')
  activeId.value = ''
  messages.value = []
  confirmation.value = null
  resetPlanDetail()
  resetTrace()
  clearImages()
  input.value = ''
  await loadConversations()
  await newConversation(true)
}

function handleEvent(event: string, data: Record<string, unknown>) {
  if (event === 'node_progress') {
    const message = String(data.message || '正在处理')
    progress.value = message
    traceSteps.value = applyNodeProgress(traceSteps.value, data)
    if (message.includes('调整')) {
      startHintRotation('plan_modify')
    } else if (message.includes('制定') || message.includes('计划草稿') || message.includes('校验计划')) {
      // 修改计划恢复后也会经过 plan / validate_plan，保持 plan_modify 文案不跳回“制定”
      if (loadingMode.value !== 'plan_modify') startHintRotation('plan_generate')
    } else if (message.includes('评估') || message.includes('建议') || message.includes('报告')) {
      startHintRotation('assess')
    } else if (loadingMode.value !== 'plan_modify') {
      stopHintRotation()
      loadingMode.value = 'chat'
    }
    void scrollToBottom()
  } else if (event === 'token') {
    streamingText.value += String(data.content || '')
    scrollToBottom()
  } else if (event === 'confirmation_required') {
    setConfirmation(data as unknown as ConfirmationPayload)
    feedbackOpen.value = false
    feedback.value = ''
    scrollToBottom()
  } else if (event === 'run_error') {
    const errMsg = String(data.message || '执行失败')
    traceFailed.value = true
    traceErrorMessage.value = errMsg
    toast.error(errMsg)
    // 确认过期被拒、或执行本身失败，卡片都不能再留着让人反复点
    confirmation.value = null
    resetPlanDetail()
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
      const restored = confirmationFromPending(detail.pending)
    // 刷新后恢复的历史确认卡同样要预填选择，否则一提交就是空的
    if (restored) setConfirmation(restored)
    } catch {
      // 读不到 pending 就保持无卡片，不影响消息本身
    }
  }
  await scrollToBottom()
}

function pickImages() {
  imageInput.value?.click()
}

function onImagesPicked(event: Event) {
  const target = event.target as HTMLInputElement
  const picked = Array.from(target.files || [])
  for (const file of picked) {
    if (!file.type.startsWith('image/')) {
      toast.error('只能选图片文件')
      continue
    }
    if (file.size > 8 * 1024 * 1024) {
      toast.error(`${file.name} 超过 8MB 限制`)
      continue
    }
    imageFiles.value.push(file)
    imagePreviews.value.push(URL.createObjectURL(file))
  }
  // 清空 input，否则同一张图再选一次不触发 change
  target.value = ''
}

function removeImage(index: number) {
  const url = imagePreviews.value[index]
  if (url) URL.revokeObjectURL(url)
  imageFiles.value.splice(index, 1)
  imagePreviews.value.splice(index, 1)
}

function clearImages() {
  for (const url of imagePreviews.value) URL.revokeObjectURL(url)
  imageFiles.value = []
  imagePreviews.value = []
}

async function send() {
  if (!canSend.value) return
  const seq = ++runSeq
  manualStopping = false
  if (!activeId.value) await newConversation()
  const content = input.value.trim()
  clarifySelected.value = []
  clarifyNote.value = ''
  const files = imageFiles.value.slice()
  const previews = imagePreviews.value.slice()
  input.value = ''
  sending.value = true
  // 待确认时又发了新消息：旧卡片作废。后端会把那条 waiting_user run 标成 cancelled，
  // 前端若还留着卡片，点下去只会拿到「确认已过期」
  confirmation.value = null
  resetPlanDetail()
  feedbackOpen.value = false
  feedback.value = ''
  stopHintRotation()
  loadingMode.value = 'chat'
  progress.value = '正在理解你的问题'
  streamingText.value = ''
  unanchoredTrace.value = null
  traceFailed.value = false
  traceErrorMessage.value = ''
  traceSteps.value = createInitialTrace('send')
  traceExpanded.value = true
  messages.value.push({
    id: `local-${Date.now()}`,
    role: 'user',
    content: content || `（已发送 ${files.length} 张图片）`,
    message_type: 'text',
    meta: files.length ? { images: previews } : {},
    created_at: new Date().toISOString(),
  })
  // 预览图已交给消息气泡显示，清掉输入区的图片与 objectURL 之外的引用
  imageFiles.value = []
  imagePreviews.value = []
  await scrollToBottom()

  try {
    if (files.length) {
      await streamMessageWithImages(activeId.value, content, files, handleEvent, startStream())
    } else {
      await streamMessage(activeId.value, content, handleEvent, startStream())
    }
  } catch (error) {
    // 主动取消（点停止、离开页面）不弹提示也不回填原话，那是用户自己的动作
    if (!isAbortError(error) && !manualStopping) {
      const errMsg = error instanceof Error ? error.message : '发送失败'
      traceFailed.value = true
      traceErrorMessage.value = errMsg
      // 先把这段描述放回输入框再提示：一次网络失败不该让用户重打整段健康信息
      if (!input.value.trim()) input.value = content
      toast.error(errMsg)
    }
  } finally {
    if (seq !== runSeq) return
    const stoppedByUser = manualStopping
    manualStopping = false
    sending.value = false
    progress.value = ''
    const partialText = streamingText.value
    streamingText.value = ''
    const finished = finalizeTrace(traceSteps.value)
    const failed = stoppedByUser ? false : traceFailed.value
    const errMsg = stoppedByUser ? '' : traceErrorMessage.value
    // 先把已折叠的静态轨迹落到过渡位，避免 refreshMessages() 期间面板先消失再重现造成闪烁
    if (finished.length || failed || stoppedByUser) {
      unanchoredTrace.value = { steps: finished, expanded: false, failed, stopped: stoppedByUser, errorMessage: errMsg }
    }
    traceSteps.value = []
    traceExpanded.value = false
    traceFailed.value = false
    traceErrorMessage.value = ''
    stopHintRotation()
    loadingMode.value = 'chat'
    if (!destroyed) {
      await refreshMessages()
      if (stoppedByUser && partialText) {
        // 手动停止时后端不会落库半截回复，本地补一条可见助手消息避免已生成内容白白消失
        const lastVisible = visibleMessages.value[visibleMessages.value.length - 1]
        if (!(lastVisible?.role === 'assistant' && lastVisible.content.includes(partialText))) {
          messages.value.push({
            id: `local-stopped-${Date.now()}`,
            role: 'assistant',
            content: partialText,
            message_type: 'text',
            meta: {},
            created_at: new Date().toISOString(),
          })
        }
      }
      archiveCompletedTrace(finished, failed, errMsg, stoppedByUser)
    }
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
    // 已经展开输入框时不该再「展开一次」，提示用户先写要改什么
    if (feedbackOpen.value) {
      toast.error('先说说要改哪里')
      return
    }
    feedbackOpen.value = true
    // 要改就得先看得见要改什么，详情默认展开
    if (canShowDetail.value) detailOpen.value = true
    return
  }

  const seq = ++runSeq
  manualStopping = false
  sending.value = true
  if (decision === 'modify' && (target.approval_type === 'plan' || target.approval_type === 'plan_draft')) {
    progress.value = '正在按你的要求修改计划'
    startHintRotation('plan_modify')
  } else if (decision === 'approve' && target.approval_type === 'plan_draft') {
    progress.value = '正在制定健康管理计划'
    startHintRotation('plan_generate')
  } else if (decision === 'approve' && target.approval_type === 'profile') {
    progress.value = '正在进行健康风险评估'
    startHintRotation('assess')
  } else {
    stopHintRotation()
    loadingMode.value = 'confirm'
    progress.value = decision === 'reject' ? '正在取消本次操作' : '正在保存确认结果'
  }
  // 确认卡恢复属于同一轮提问的延续：接管本轮已落盘在用户消息下方的轨迹并移除旧卡片，
  // 保证一次提问即使经过多次确认卡中断，最终也只展示一张「已完成智能体协作」卡片。
  const lastUser = [...visibleMessages.value].reverse().find((item) => item.role === 'user')
  let priorSteps: AgentTraceStep[] = []
  if (lastUser?.id && traceAfterHistory.value[lastUser.id]) {
    priorSteps = traceAfterHistory.value[lastUser.id].steps
    const nextAfter = { ...traceAfterHistory.value }
    delete nextAfter[lastUser.id]
    traceAfterHistory.value = nextAfter
  } else if (unanchoredTrace.value?.steps.length) {
    priorSteps = unanchoredTrace.value.steps
  }
  unanchoredTrace.value = null
  traceFailed.value = false
  traceErrorMessage.value = ''
  traceSteps.value = createInitialTrace('resume', progress.value, priorSteps)
  traceExpanded.value = true
  await scrollToBottom()
  // 历史确认卡只走 approve 一条路：逐条三选由 choices 表达，
  // 「不记」就是那条的 drop，不需要再用整卡的 modify/reject
  const choices =
    target.approval_type === 'history'
      ? historyItems().map((item) => ({
          id: item.id,
          choice: historyChoices.value[item.id] || 'verbatim',
          history_type: historyTypes.value[item.id] || (item.history_type === 'family' ? 'family' : 'personal'),
        }))
      : undefined
  try {
    await streamResume(
      target.run_id,
      {
        approval_type: target.approval_type,
        decision,
        business_id: target.plan_id,
        version_id: target.plan_version_id,
        feedback: decision === 'modify' || (target.approval_type === 'history' && Boolean((target.summary as Record<string, unknown> | undefined)?.clarify_term)) ? feedback.value : null,
        start_date: target.approval_type === 'plan_draft' ? (planStartDate.value || null) : null,
        history_choices: choices,
      },
      handleEvent,
      startStream(),
    )
    if (decision === 'approve' || decision === 'reject') {
      confirmation.value = null
      resetPlanDetail()
    }
  } catch (error) {
    if (!isAbortError(error) && !manualStopping) {
      const errMsg = error instanceof Error ? error.message : '确认失败'
      traceFailed.value = true
      traceErrorMessage.value = errMsg
      toast.error(errMsg)
    }
  } finally {
    if (seq !== runSeq) return
    const stoppedByUser = manualStopping
    manualStopping = false
    sending.value = false
    progress.value = ''
    const partialText = streamingText.value
    streamingText.value = ''
    const finished = finalizeTrace(traceSteps.value)
    const failed = stoppedByUser ? false : traceFailed.value
    const errMsg = stoppedByUser ? '' : traceErrorMessage.value
    // 先把已折叠的静态轨迹落到过渡位，避免 refreshMessages() 期间面板先消失再重现造成闪烁
    if (finished.length || failed || stoppedByUser) {
      unanchoredTrace.value = { steps: finished, expanded: false, failed, stopped: stoppedByUser, errorMessage: errMsg }
    }
    traceSteps.value = []
    traceExpanded.value = false
    traceFailed.value = false
    traceErrorMessage.value = ''
    stopHintRotation()
    loadingMode.value = 'chat'
    if (!destroyed) {
      await refreshMessages()
      if (stoppedByUser && partialText) {
        const lastVisible = visibleMessages.value[visibleMessages.value.length - 1]
        if (!(lastVisible?.role === 'assistant' && lastVisible.content.includes(partialText))) {
          messages.value.push({
            id: `local-stopped-${Date.now()}`,
            role: 'assistant',
            content: partialText,
            message_type: 'text',
            meta: {},
            created_at: new Date().toISOString(),
          })
        }
      }
      archiveCompletedTrace(finished, failed, errMsg, stoppedByUser)
    }
  }
}

function sourcesOf(item: ChatMessage): string[] {
  const sources = item.meta?.sources
  if (!Array.isArray(sources)) return []
  const seen = new Set<string>()
  const unique: string[] = []
  for (const source of sources) {
    const title = String((source as Record<string, unknown>).title || '').trim()
    if (!title || seen.has(title)) continue
    seen.add(title)
    unique.push(title)
  }
  return unique
}

function imagesOf(item: ChatMessage): string[] {
  const images = item.meta?.images
  if (!Array.isArray(images)) return []
  return images.map((src) => String(src || '')).filter(Boolean)
}

/** 修改记录卡：meta 是后端写的结构化快照，类型在组件里收口 */
function clarifyCardOf(item: ChatMessage): ClarifyCardData | null {
  if (item.role !== 'assistant') return null
  const raw = item.meta?.clarify_card
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const record = raw as Record<string, unknown>
  const topic = typeof record.topic === 'string' ? record.topic.trim() : ''
  const options = Array.isArray(record.options)
    ? record.options
        .filter((opt): opt is string => typeof opt === 'string' && !!opt.trim())
        .map((opt) => opt.trim())
    : []
  if (!topic || !options.length) return null
  return {
    topic,
    prompt:
      typeof record.prompt === 'string' && record.prompt.trim()
        ? record.prompt
        : '点选符合你的情况，或直接补充细节：',
    options,
    placeholder:
      typeof record.placeholder === 'string' && record.placeholder
        ? record.placeholder
        : '也可以补充持续时间、近期血压/血糖或伴随表现',
  }
}

const lastVisibleAssistantId = computed(() => {
  for (let i = visibleMessages.value.length - 1; i >= 0; i -= 1) {
    const item = visibleMessages.value[i]
    if (item.role === 'assistant' && !changeCardOf(item) && !isPlanActivatedMessage(item)) return item.id
  }
  return ''
})

function shouldShowClarifyCard(item: ChatMessage): boolean {
  return (
    !!clarifyCardOf(item) &&
    item.id === lastVisibleAssistantId.value &&
    item.id !== clarifySubmittedFor.value &&
    !sending.value &&
    !confirmation.value
  )
}

const canSubmitClarify = computed(() => clarifySelected.value.length > 0 || clarifyNote.value.trim().length > 0)

function toggleClarifyOption(option: string) {
  const idx = clarifySelected.value.indexOf(option)
  if (idx >= 0) clarifySelected.value.splice(idx, 1)
  else clarifySelected.value.push(option)
}

async function submitClarifyCard(item: ChatMessage) {
  const card = clarifyCardOf(item)
  if (!card || !canSubmitClarify.value || sending.value) return
  const parts = [...clarifySelected.value]
  const note = clarifyNote.value.trim()
  if (note) parts.push(note)
  const composed = `关于我前面说的${card.topic}：${parts.join('；')}`
  clarifySelected.value = []
  clarifyNote.value = ''
  clarifySubmittedFor.value = item.id
  input.value = composed
  await send()
}

function changeCardOf(item: ChatMessage): ChangeCardMeta | null {
  if (item.message_type !== 'change_card') return null
  const meta = item.meta as unknown as ChangeCardMeta
  if (!meta || (meta.kind !== 'plan_change' && meta.kind !== 'answer_revision')) return null
  return meta
}

/** 计划生效收口消息：改成可视化卡片，方便用户一眼看到状态并直达计划页打卡 */
function isPlanActivatedMessage(item: ChatMessage): boolean {
  return item.role === 'assistant' && item.message_type !== 'change_card' && item.content.includes('计划已生效')
}

function goActivatedPlan() {
  for (let i = messages.value.length - 1; i >= 0; i -= 1) {
    const card = changeCardOf(messages.value[i])
    if (card?.kind === 'plan_change' && card.plan_id) {
      router.push({ path: '/plans', query: { plan: card.plan_id } })
      return
    }
  }
  router.push('/plans')
}

function formatTime(raw: string): string {
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

// 计划确认卡的任务详情只能从计划详情接口拿：确认卡 summary 里后端只放了
// 标题、周期、目标、任务数，没有任何一条任务。草稿在弹卡前已经落库
// （graph_service._enrich_interrupt），所以 plan_id 是有效的，直接读计划详情
// 分组头做 sticky，滚动时当前日期一直贴着顶部，长列表里不会看丢是哪一天
const detailGroups = computed(() => {
  const map = new Map<string, PlanPendingTask[]>()
  for (const task of detailTasks.value) {
    const list = map.get(task.scheduled_date) || []
    list.push(task)
    map.set(task.scheduled_date, list)
  }
  return Array.from(map.entries())
    .sort((left, right) => left[0].localeCompare(right[0]))
    .map(([date, tasks]) => ({ date, tasks }))
})

const detailDayCount = computed(() => detailGroups.value.length)

// 计划确认卡才需要详情；plan_draft 是第一轮问周期那张，计划还没生成
const canShowDetail = computed(() => {
  const current = confirmation.value
  return !!current && current.approval_type === 'plan' && !!current.plan_id
})

async function loadPlanDetail(planId: string) {
  detailLoading.value = true
  detailError.value = ''
  try {
    const plan = await planApi.detail(planId)
    // 待确认版本才是这张卡对应的内容。
    // 空版本意味着它已经在计划页被确认或放弃了，run 虽然还停在 waiting_user，
    // 这张卡其实已经过期——继续显示只会给一个点了报错的按钮
    const pending = plan.pending_version?.tasks || []
    if (!pending.length) {
      confirmation.value = null
      resetPlanDetail()
      toast.success('这份计划已经处理过了，可以在计划页查看')
      return
    }
    detailTasks.value = pending
    detailCautions.value = plan.cautions || []
    detailBasis.value = plan.basis || []
  } catch (error) {
    detailError.value = error instanceof Error ? error.message : '读取计划详情失败'
  } finally {
    detailLoading.value = false
  }
}

async function toggleDetail() {
  detailOpen.value = !detailOpen.value
  if (!detailOpen.value) return
  const planId = confirmation.value?.plan_id
  if (!planId) return
  // 展开过一次就复用，反复折叠不该反复打接口
  if (detailTasks.value.length && !detailError.value) return
  await loadPlanDetail(planId)
}

function resetPlanDetail() {
  detailOpen.value = false
  detailTasks.value = []
  detailCautions.value = []
  detailBasis.value = []
  detailError.value = ''
  detailLoading.value = false
  openedTask.value = {}
}

function toggleTask(id: string) {
  openedTask.value = { ...openedTask.value, [id]: !openedTask.value[id] }
}

async function removeDraftTask(taskId: string) {
  const current = confirmation.value
  if (!current?.plan_id || !current.plan_version_id) return
  if (!window.confirm('从这份待确认计划里删掉这条任务？')) return
  try {
    const plan = await planApi.removeDraftTask(current.plan_id, current.plan_version_id, taskId)
    detailTasks.value = plan.pending_version?.tasks || []
    // 摘要里的任务数同步减一，否则卡上说 21 项、列表只剩 20 条
    const summary = { ...(current.summary || {}) }
    summary.task_count = detailTasks.value.length
    confirmation.value = { ...current, summary }
    toast.success('已删除这条任务')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  }
}

function startModify() {
  feedbackOpen.value = true
  feedback.value = ''
  // 要改就得先看得见要改什么，详情默认展开并确保任务已经拉回来
  if (canShowDetail.value) {
    detailOpen.value = true
    const planId = confirmation.value?.plan_id
    if (planId && !detailTasks.value.length && !detailError.value) void loadPlanDetail(planId)
  }
  // 输入框与按钮组在卡片底部，展开详情后会被推到视口外，滚到底才看得见
  void scrollToBottom()
}

function cancelModify() {
  feedbackOpen.value = false
  feedback.value = ''
}

function goPlanPage() {
  const planId = confirmation.value?.plan_id
  if (!planId) return
  router.push({ path: '/plans', query: { plan: planId } })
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
    if (summary.systolic_bp && summary.diastolic_bp) {
      lines.push(`血压 ${summary.systolic_bp}/${summary.diastolic_bp} mmHg`)
    } else if (summary.systolic_bp) {
      lines.push(`收缩压 ${summary.systolic_bp} mmHg`)
    } else if (summary.diastolic_bp) {
      lines.push(`舒张压 ${summary.diastolic_bp} mmHg`)
    }
    const missing = (summary.missing_fields as string[]) || []
    if (missing.length) lines.push(`仍缺少 ${missing.join('、')}`)
    return lines
  }
  if (confirmation.value?.approval_type === 'plan_draft') {
    const durationText = summary.duration_label
      ? `${summary.duration_label}（${summary.duration_days ?? ''} 天）`
      : `${summary.duration_days ?? ''} 天`
    const lines = [
      `计划 ${summary.title ?? ''}`,
      `周期 ${summary.duration_label && Number(summary.duration_days) > 30 ? durationText : `${summary.duration_days ?? ''} 天`}`,
      `目标 ${summary.goal ?? ''}`,
    ]
    if (summary.duration_note) lines.push(String(summary.duration_note))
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
  if (!conversations.value.length) await newConversation(true)
})

onBeforeUnmount(() => {
  // 离开页面时把还开着的流掐掉，不然它会在后台读完再往已卸载的组件里塞数据
  destroyed = true
  manualStopping = false
  controller?.abort()
  // 轮播定时器也要清：不停的话会一直对着已卸载的组件改状态
  stopHintRotation()
})
</script>

<template>
  <div class="flex h-full min-h-0 gap-4">
    <!-- 折叠用宽度过渡，不再切换 grid 模板：整块高度由 section 撑满，收起时只把左栏宽压到 0，
         聊天区宽度平滑补齐，不会因为模板列数突变而跳动。内层固定 230px 防止动画中文本换行 -->
    <aside
      class="conversation-rail glass card-pad-sm hidden shrink-0 flex-col md:flex"
      :class="{ 'is-collapsed': conversationsCollapsed }"
      :aria-hidden="conversationsCollapsed"
      :inert="conversationsCollapsed"
    >
      <div class="flex h-full min-w-0 flex-col">
        <div class="mb-3 flex items-center justify-between gap-2">
          <span class="truncate text-[12px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">会话列表</span>
          <div class="flex items-center gap-1">
            <button
              v-if="conversations.length"
              class="btn btn-ghost !px-1.5 text-[11px]"
              type="button"
              title="清空全部对话"
              aria-label="清空全部对话"
              @click="clearAllConversations"
            >
              <AppIcon name="trash" :size="16" />
            </button>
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
        </div>
        <button class="btn btn-primary mb-3 w-full" @click="newConversation()">新建对话</button>
        <div class="conversation-list scroll-thin flex flex-1 flex-col gap-1 overflow-y-auto">
          <ConversationItem
            v-for="item in conversations"
            :key="item.id"
            :conversation="item"
            :active="item.id === activeId"
            @select="openConversation"
            @remove="deleteConversation"
          />
        </div>
      </div>
    </aside>

    <section class="glass flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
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
          v-if="!visibleMessages.length && !streamingText"
          title="描述你的基本情况"
          description="例如：我今年 39 岁，男，身高 175，体重 88 公斤，血压 150/95，每周运动 1 天"
        />

        <template v-for="(item, index) in visibleMessages" :key="item.id">
          <div v-if="shouldShowTimeDivider(index)" class="chat-time-divider" data-testid="chat-time-divider">
            <span>{{ formatDividerTime(item.created_at) }}</span>
          </div>

          <!-- 该轮任务结束后自动折叠的智能体协作摘要，贴在对应助手回复上方并按消息持久保留 -->
          <div
            v-if="traceHistory[item.id]"
            class="flex items-start justify-start gap-2"
          >
            <div class="w-[28px] shrink-0" aria-hidden="true" />
            <div class="min-w-0 max-w-[85%] flex-1 md:max-w-[50%]">
              <AgentTracePanel
                :steps="traceHistory[item.id].steps"
                :active="false"
                :expanded="traceHistory[item.id].expanded"
                :stopped="traceHistory[item.id].stopped"
                @toggle="toggleHistoryTrace(item.id)"
              />
            </div>
          </div>

          <div
            class="flex items-start gap-2"
            :class="item.role === 'user' ? 'justify-end' : 'justify-start'"
          >
          <div v-if="item.role !== 'user'" class="mt-0.5 shrink-0">
            <AppLogo :size="28" />
          </div>

          <!-- 修改记录卡：与所有 AI 回复/加载/确认卡统一为对话区一半宽度 -->
          <div v-if="changeCardOf(item)" class="min-w-0 max-w-[85%] flex-1 md:max-w-[50%]">
            <ChangeCard :meta="changeCardOf(item)!" :time="formatTime(item.created_at)" />
          </div>

          <!-- 计划已生效可视化卡片：与修改记录卡同宽，提供直达健康管理打卡入口 -->
          <div v-else-if="isPlanActivatedMessage(item)" class="plan-active-card min-w-0 max-w-[85%] flex-1 md:max-w-[50%]">
            <div class="plan-active-head">
              <span class="plan-active-icon" aria-hidden="true">
                <AppIcon name="check" :size="15" />
              </span>
              <div class="min-w-0 flex-1">
                <p class="plan-active-title">计划已生效</p>
                <p class="plan-active-sub">每日任务与打卡日程已同步到健康管理页</p>
              </div>
              <span class="plan-active-badge">执行中</span>
            </div>
            <div class="plan-active-body">
              <div class="plan-active-pill">
                <AppIcon name="calendar" :size="14" />
                <span>按日查看任务并完成打卡</span>
              </div>
            </div>
            <div class="plan-active-foot">
              <button class="btn btn-primary !px-3 !py-1.5 text-[12px]" type="button" @click="goActivatedPlan">
                前往健康管理打卡
                <AppIcon name="arrow-right" :size="13" />
              </button>
              <span class="plan-active-time">{{ formatTime(item.created_at) }}</span>
            </div>
          </div>

          <div
            v-else
            class="rounded-[14px] px-4 py-3 text-[13px] leading-relaxed"
            :class="item.role === 'user' ? 'whitespace-pre-wrap max-w-[75%] md:max-w-[50%]' : 'min-w-0 max-w-[85%] flex-1 break-words md:max-w-[50%]'"
            :style="
              item.role === 'user'
                ? { background: 'var(--color-primary)', color: 'var(--color-bg)' }
                : {
                    background: 'var(--color-bg-secondary)',
                    border: `1px solid ${item.message_type === 'emergency' ? 'rgba(217,67,67,0.45)' : 'var(--color-border)'}`,
                  }
            "
          >
            <template v-if="item.role === 'user'">{{ item.content }}</template>
            <div v-else class="flex flex-col gap-1.5">
              <template v-for="(block, blockIndex) in parseChatBlocks(item.content)" :key="blockIndex">
                <div v-if="block.type === 'list'" class="flex items-start gap-1.5 pl-1">
                  <span class="shrink-0" aria-hidden="true">•</span>
                  <span class="min-w-0 flex-1">
                    <template v-for="(seg, segIndex) in block.segments" :key="segIndex">
                      <strong v-if="seg.bold" class="font-semibold">{{ seg.text }}</strong>
                      <template v-else>{{ seg.text }}</template>
                    </template>
                  </span>
                </div>
                <p v-else class="m-0">
                  <template v-for="(seg, segIndex) in block.segments" :key="segIndex">
                    <strong v-if="seg.bold" class="font-semibold">{{ seg.text }}</strong>
                    <template v-else>{{ seg.text }}</template>
                  </template>
                </p>
              </template>
            </div>
            <div v-if="imagesOf(item).length" class="mt-2 flex flex-wrap gap-2">
              <img
                v-for="(src, i) in imagesOf(item)"
                :key="i"
                :src="src"
                alt="用户上传的图片"
                class="h-24 w-24 rounded-[8px] object-cover"
              />
            </div>
            <div
              v-if="sourcesOf(item).length"
              class="sources-box mt-2.5 border-t pt-2 text-[11px] leading-relaxed"
              :class="{ 'is-expanded': !!sourcesExpanded[item.id] }"
              data-testid="message-sources"
              :style="{ borderColor: 'var(--color-border)', color: 'var(--color-text-tertiary)' }"
            >
              <button
                class="sources-toggle flex w-full items-center justify-between gap-2 text-left"
                type="button"
                data-testid="sources-toggle"
                :aria-expanded="!!sourcesExpanded[item.id]"
                @click="toggleSources(item.id)"
              >
                <span class="font-medium" :style="{ color: 'var(--color-text-secondary)' }">
                  依据 · {{ sourcesOf(item).length }} 条
                </span>
                <span class="flex shrink-0 items-center gap-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ sourcesExpanded[item.id] ? '收起' : '展开' }}
                  <AppIcon
                    name="chevron-right"
                    :size="14"
                    class="transition-transform"
                    :class="{ 'rotate-90': !!sourcesExpanded[item.id] }"
                  />
                </span>
              </button>
              <div
                v-if="!sourcesExpanded[item.id]"
                class="sources-marquee"
                data-testid="sources-marquee"
                :title="sourcesInlineText(item)"
              >
                <div class="sources-marquee-track">
                  <span class="sources-marquee-text">{{ sourcesInlineText(item) }}</span>
                  <span class="sources-marquee-text" aria-hidden="true">{{ sourcesInlineText(item) }}</span>
                </div>
              </div>
              <ul v-else class="mt-1.5 flex flex-col gap-0.5" data-testid="sources-list">
                <li
                  v-for="(title, sIdx) in sourcesOf(item)"
                  :key="`${title}-${sIdx}`"
                  class="flex items-baseline gap-1.5"
                  data-testid="message-source-item"
                >
                  <span>{{ title }}</span>
                  <span class="shrink-0 font-mono text-[10px]" :style="{ color: 'var(--color-text-secondary)' }">[{{ sIdx + 1 }}]</span>
                </li>
              </ul>
            </div>
          </div>
          <div v-if="item.role === 'user'" class="mt-0.5 shrink-0">
            <UserAvatar :size="28" />
          </div>
          </div>

          <!-- 模糊主诉补充说明卡：只对最后一条可见助手消息展示，非阻塞，可直接忽略 -->
          <div
            v-if="shouldShowClarifyCard(item) && clarifyCardOf(item)"
            class="flex items-start justify-start gap-2"
          >
            <div class="w-[28px] shrink-0" aria-hidden="true" />
            <div
              class="min-w-0 max-w-[85%] flex-1 rounded-[14px] border px-4 py-3 md:max-w-[50%]"
              :style="{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }"
              data-testid="clarify-card"
            >
              <p class="m-0 text-[12px] font-medium">{{ clarifyCardOf(item)!.prompt }}</p>
              <div class="mt-2.5 flex flex-wrap gap-1.5">
                <button
                  v-for="option in clarifyCardOf(item)!.options"
                  :key="option"
                  type="button"
                  class="chip chip-btn"
                  :class="{ 'is-selected': clarifySelected.includes(option) }"
                  :aria-pressed="clarifySelected.includes(option)"
                  data-testid="clarify-option"
                  @click="toggleClarifyOption(option)"
                >
                  {{ option }}
                </button>
              </div>
              <input
                v-model="clarifyNote"
                type="text"
                class="field mt-2.5 h-9 w-full text-[12px]"
                :placeholder="clarifyCardOf(item)!.placeholder"
                data-testid="clarify-input"
                @keydown.enter.prevent="submitClarifyCard(item)"
              />
              <div class="mt-2.5 flex items-center justify-between gap-2">
                <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">可多选，也可只补充文字</span>
                <button
                  type="button"
                  class="btn btn-primary !px-3 !py-1.5 text-[12px]"
                  :disabled="!canSubmitClarify || sending"
                  data-testid="clarify-submit"
                  @click="submitClarifyCard(item)"
                >
                  补充并继续分析
                </button>
              </div>
            </div>
          </div>

          <!-- 无可见助手回复（如弹出确认卡或执行中断）时，将该轮轨迹挂在用户消息下方持久保留 -->
          <div
            v-if="item.role === 'user' && traceAfterHistory[item.id]"
            class="flex items-start justify-start gap-2"
          >
            <div class="w-[28px] shrink-0" aria-hidden="true" />
            <div class="min-w-0 max-w-[85%] flex-1 md:max-w-[50%]">
              <AgentTracePanel
                :steps="traceAfterHistory[item.id].steps"
                :active="false"
                :expanded="traceAfterHistory[item.id].expanded"
                :failed="traceAfterHistory[item.id].failed"
                :stopped="traceAfterHistory[item.id].stopped"
                :error-message="traceAfterHistory[item.id].errorMessage"
                @toggle="toggleAfterHistoryTrace(item.id)"
              />
            </div>
          </div>
        </template>

        <!-- 确认卡跟 AI 消息一起缩进，统一为对话区一半宽度 -->
        <div v-if="confirmation" class="flex items-start justify-start gap-2">
          <div class="mt-0.5 shrink-0">
            <AppLogo :size="28" />
          </div>
          <div class="glass-strong card-pad-sm min-w-0 max-w-[85%] flex-1 md:max-w-[50%]">
          <p class="text-[13px] font-medium">{{ confirmation.message }}</p>

          <!-- 既往史确认卡：支持歧义病名补齐输入，或逐条确认 -->
          <div
            v-if="confirmation.approval_type === 'history' && (confirmation.summary as Record<string, unknown> | undefined)?.clarify_term"
            class="mt-3 flex flex-col gap-2"
          >
            <input
              v-model="feedback"
              type="text"
              class="field w-full text-[12px]"
              :placeholder="String((confirmation.summary as Record<string, unknown> | undefined)?.placeholder || '请输入具体病名，例如：肾结石')"
            />
          </div>
          <ul v-else-if="confirmation.approval_type === 'history'" class="mt-3 flex flex-col gap-2">
            <li
              v-for="item in historyItems()"
              :key="item.id"
              class="rounded-[12px] p-2.5"
              :style="{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }"
            >
              <div class="flex flex-wrap items-center gap-1.5 text-[12px]">
                <button
                  type="button"
                  class="chip chip-muted cursor-pointer"
                  :disabled="sending"
                  title="点击切换本人病史 / 家族病史"
                  @click="historyTypes[item.id] = (historyTypes[item.id] || (item.history_type === 'family' ? 'family' : 'personal')) === 'family' ? 'personal' : 'family'"
                >
                  {{ (historyTypes[item.id] || (item.history_type === 'family' ? 'family' : 'personal')) === 'family' ? '家族病史' : '本人病史' }}
                </button>
                <span class="font-medium">{{ item.display_name || item.condition_label || item.suggested_label || item.condition_code }}</span>
                <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">点标签可切换本人/家族</span>
                <span v-if="item.action === 'remove'" :style="{ color: 'var(--color-danger)' }">已没有了，要移除</span>
              </div>
              <p v-if="item.suggested_label && item.condition_label" class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                规范名：{{ item.suggested_label }}
              </p>
              <div v-if="historyItems().length > 1 || item.suggested_code" class="mt-2 flex flex-wrap gap-1.5">
                <button
                  v-if="item.suggested_code"
                  type="button"
                  class="btn !px-2 !py-1 text-[11px]"
                  :class="historyChoices[item.id] === 'normalized' ? 'btn-primary' : 'btn-ghost'"
                  :disabled="sending"
                  @click="historyChoices[item.id] = 'normalized'"
                >
                  按规范名记
                </button>
                <button
                  type="button"
                  class="btn !px-2 !py-1 text-[11px]"
                  :class="historyChoices[item.id] === 'verbatim' ? 'btn-primary' : 'btn-ghost'"
                  :disabled="sending"
                  @click="historyChoices[item.id] = 'verbatim'"
                >
                  按原话记
                </button>
                <button
                  type="button"
                  class="btn !px-2 !py-1 text-[11px]"
                  :class="historyChoices[item.id] === 'drop' ? 'btn-primary' : 'btn-ghost'"
                  :disabled="sending"
                  @click="historyChoices[item.id] = 'drop'"
                >
                  不记
                </button>
              </div>
            </li>
          </ul>

          <!-- 计划草稿确认卡：第一轮问周期与开始日期用，计划还没生成，只有摘要 -->
          <div v-else-if="confirmation.approval_type === 'plan_draft'" class="mt-2 flex flex-col gap-2">
            <ul class="flex flex-col gap-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              <li v-for="line in summaryLines()" :key="line">{{ line }}</li>
            </ul>
            <label class="mt-1 flex items-center gap-2 text-[12px]" :style="{ color: 'var(--color-text-primary)' }">
              <span>你希望计划从哪一天开始：</span>
              <input
                v-model="planStartDate"
                type="date"
                class="rounded-[8px] border px-2 py-1 text-[12px]"
                :style="{ borderColor: 'var(--color-border)', background: 'var(--color-bg-primary)', color: 'var(--color-text-primary)' }"
              />
            </label>
          </div>

          <!-- 计划确认卡：摘要 + 可折叠的任务详情。
               摘要只有标题、周期、目标三行，用户看不到任何一条任务就没法提修改意见，
               所以默认展开，按日期分组列出全部任务 -->
          <div v-else-if="confirmation.approval_type === 'plan'" class="mt-2 flex flex-col gap-2">
            <ul class="flex flex-col gap-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              <li v-for="line in summaryLines()" :key="line">{{ line }}</li>
            </ul>

            <div v-if="canShowDetail" class="flex flex-col gap-2">
              <button
                class="flex w-full items-center justify-between gap-2 rounded-[8px] px-3 py-2 text-[12px]"
                :style="{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-primary)' }"
                type="button"
                :aria-expanded="detailOpen"
                @click="toggleDetail"
              >
                <span>
                  {{ detailOpen ? '收起计划详情' : '查看计划详情' }}
                  <span :style="{ color: 'var(--color-text-tertiary)' }">
                    · {{ detailTasks.length || Number(confirmation.summary?.task_count) || 0 }} 项任务
                  </span>
                </span>
                <span class="flex items-center gap-1" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ detailOpen ? '收起' : '展开' }}
                  <AppIcon name="chevron-right" :size="16" :class="detailOpen ? 'rotate-90' : ''" />
                </span>
              </button>

              <div v-if="detailOpen" class="plan-detail">
                <p v-if="detailLoading" class="px-3 py-4 text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  正在读取计划详情
                </p>
                <p v-else-if="detailError" class="px-3 py-4 text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ detailError }}
                </p>
                <template v-else>
                  <div v-for="group in detailGroups" :key="group.date">
                    <div class="plan-detail-day">
                      <span class="font-medium">{{ group.date }}</span>
                      <span>{{ weekdayLabel(group.date) }}</span>
                      <span class="ml-auto">{{ group.tasks.length }} 项</span>
                    </div>
                    <div v-for="task in group.tasks" :key="task.id" class="plan-detail-task">
                      <!-- 两行排：第一行时间 + 分类 + 时长 + 删除，第二行标题。
                           单行排时窄屏把标题挤到只剩几个字，看不出是哪一项 -->
                      <div class="flex items-center gap-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                        <span class="shrink-0">{{ task.scheduled_time || '任意' }}</span>
                        <span class="chip chip-muted shrink-0">{{ categoryLabel(task.category) }}</span>
                        <span v-if="task.duration_minutes" class="shrink-0">{{ task.duration_minutes }} 分钟</span>
                        <button
                          class="btn btn-ghost ml-auto shrink-0 !px-2 !py-0.5 text-[11px]"
                          type="button"
                          :style="{ color: 'var(--color-danger)' }"
                          @click="removeDraftTask(task.id)"
                        >
                          删除
                        </button>
                      </div>
                      <div class="mt-1 flex flex-wrap items-center gap-2">
                        <button
                          class="text-left text-[12px]"
                          type="button"
                          :aria-expanded="!!openedTask[task.id]"
                          @click="toggleTask(task.id)"
                        >
                          {{ task.title }}
                        </button>
                        <!-- 聊天卡上也要显示口味标签：用户在聊天里就该看出这道菜辣不辣，
                             不用专门跳到计划页去查 -->
                        <span v-if="task.taste" :class="tasteClass(task.taste)">{{ task.taste }}</span>
                      </div>
                      <div v-if="openedTask[task.id]" class="plan-detail-note">
                        <p><span :style="{ color: 'var(--color-text-primary)' }">完成标准：</span>{{ task.completion_criteria }}</p>
                        <p v-if="task.description" class="mt-1">
                          <span :style="{ color: 'var(--color-text-primary)' }">做法：</span>{{ task.description }}
                        </p>
                      </div>
                    </div>
                  </div>

                  <div v-if="detailTasks.length" class="plan-detail-foot">
                    <p v-if="detailCautions.length">
                      <span :style="{ color: 'var(--color-text-primary)' }">注意事项</span>
                      <span class="ml-2">{{ detailCautions.join('；') }}</span>
                    </p>
                    <p v-if="detailBasis.length" class="mt-1">
                      <span :style="{ color: 'var(--color-text-primary)' }">依据资料</span>
                      <span class="ml-2">
                        {{ detailBasis.map((src) => src.title || '资料').join(' · ') }}
                      </span>
                    </p>
                    <p class="mt-1">
                      共 {{ detailDayCount }} 天 {{ detailTasks.length }} 项，列表内可上下滚动
                    </p>
                  </div>
                </template>
              </div>

              <div class="flex flex-col gap-1 pt-1">
                <button
                  class="flex w-fit items-center gap-0.5 text-[11px] underline-offset-2 hover:underline"
                  type="button"
                  :style="{ color: 'var(--color-text-secondary)' }"
                  @click="goPlanPage"
                >
                  去计划页查看
                  <AppIcon name="chevron-right" :size="16" />
                </button>
                <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  要逐条改名或改期，去计划页操作；这里删的只是待确认版本里的任务
                </p>
              </div>
            </div>
          </div>

          <ul v-else class="mt-2 flex flex-col gap-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
            <li v-for="line in summaryLines()" :key="line">{{ line }}</li>
          </ul>

          <!-- 修改意见：贴着按钮组，避免输入框展开后把按钮挤出视口 -->
          <div v-if="feedbackOpen" class="mt-3">
            <textarea
              v-model="feedback"
              class="field h-16 w-full resize-none"
              placeholder="说明需要调整的地方，例如：每天只安排两项、晚餐换清淡些"
              @keydown.esc="cancelModify"
            />
            <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              写清楚要改什么，我会按这句话重排这一版计划
            </p>
          </div>

          <div v-if="confirmation.approval_type === 'history'" class="mt-3 flex flex-wrap gap-2">
            <button type="button" class="btn btn-primary" :disabled="sending" @click="resume('approve')">
              {{
                (confirmation.summary as Record<string, unknown> | undefined)?.clarify_term
                  ? '确认补充并记录'
                  : historyItems().length === 1 && !historyItems()[0]?.suggested_code
                    ? '记录到档案'
                    : '按上面的选择记录'
              }}
            </button>
            <button type="button" class="btn btn-ghost" :disabled="sending" @click="resume('reject')">
              {{
                (confirmation.summary as Record<string, unknown> | undefined)?.clarify_term ||
                (historyItems().length === 1 && !historyItems()[0]?.suggested_code)
                  ? '不记'
                  : '都不记'
              }}
            </button>
          </div>

          <div v-else class="mt-3 flex flex-wrap gap-2">
            <!-- 点了「要求修改」之后就不该再摆「确认启用计划」：用户已经表明要改，
                 那个按钮留在最左边最显眼，很容易反手点成直接确认 -->
            <template v-if="feedbackOpen">
              <button class="btn btn-primary" :disabled="sending || !feedback.trim()" @click="resume('modify')">
                {{ sending ? '提交中' : '确认修改' }}
              </button>
              <button class="btn btn-ghost" :disabled="sending" @click="cancelModify">不改了</button>
              <button class="btn btn-danger" :disabled="sending" @click="resume('reject')">放弃</button>
            </template>
            <template v-else>
              <button class="btn btn-primary" :disabled="sending" @click="resume('approve')">
                {{ confirmation.approval_type === 'profile' ? '信息正确，继续' : confirmation.approval_type === 'plan_draft' ? '按这个周期生成' : '确认启用计划' }}
              </button>
              <button class="btn btn-ghost" :disabled="sending" @click="startModify">
                {{ confirmation.approval_type === 'profile' ? '需要补充' : confirmation.approval_type === 'plan_draft' ? '换个周期或目标' : '要求修改' }}
              </button>
              <button class="btn btn-danger" :disabled="sending" @click="resume('reject')">放弃</button>
            </template>
          </div>
          </div>
        </div>

        <!-- 流式输出与智能体执行动画列表始终位于对话流最底部，任务结束后自动折叠 -->
        <div
          v-if="sending || streamingText || (!sending && unanchoredTrace)"
          class="flex items-start justify-start gap-2"
        >
          <div class="mt-0.5 shrink-0">
            <AppLogo :size="28" />
          </div>
          <div class="flex min-w-0 max-w-[85%] flex-1 flex-col gap-2 md:max-w-[50%]">
            <AgentTracePanel
              v-if="sending && traceSteps.length"
              :steps="traceSteps"
              :active="true"
              :expanded="traceExpanded"
              :title="loaderTitle"
              :hint="loaderHint"
              @toggle="toggleActiveTrace"
            />
            <AgentTracePanel
              v-else-if="!sending && unanchoredTrace"
              :steps="unanchoredTrace.steps"
              :active="false"
              :expanded="unanchoredTrace.expanded"
              :failed="unanchoredTrace.failed"
              :stopped="unanchoredTrace.stopped"
              :error-message="unanchoredTrace.errorMessage"
              @toggle="toggleUnanchoredTrace"
            />
            <div
              v-if="streamingText"
              class="break-words rounded-[14px] border px-4 py-3 text-[13px] leading-relaxed"
              :style="{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }"
            >
              <div class="flex flex-col gap-1.5">
                <template v-for="(block, blockIndex) in parseChatBlocks(streamingText)" :key="blockIndex">
                  <div v-if="block.type === 'list'" class="flex items-start gap-1.5 pl-1">
                    <span class="shrink-0" aria-hidden="true">•</span>
                    <span class="min-w-0 flex-1">
                      <template v-for="(seg, segIndex) in block.segments" :key="segIndex">
                        <strong v-if="seg.bold" class="font-semibold">{{ seg.text }}</strong>
                        <template v-else>{{ seg.text }}</template>
                      </template>
                    </span>
                  </div>
                  <p v-else class="m-0">
                    <template v-for="(seg, segIndex) in block.segments" :key="segIndex">
                      <strong v-if="seg.bold" class="font-semibold">{{ seg.text }}</strong>
                      <template v-else>{{ seg.text }}</template>
                    </template>
                  </p>
                </template>
              </div>
            </div>
          </div>
        </div>
      </div>

      <footer class="border-t px-4 py-3" :style="{ borderColor: 'var(--color-border)' }">
        <div v-if="imagePreviews.length" class="mb-2 flex flex-wrap gap-2">
          <div v-for="(src, i) in imagePreviews" :key="src" class="relative">
            <img :src="src" alt="待发送图片" class="h-16 w-16 rounded-[8px] object-cover" />
            <button
              class="absolute -right-1 -top-1 flex h-5 w-5 items-center justify-center rounded-full text-[11px]"
              type="button"
              aria-label="移除图片"
              :style="{ background: 'var(--color-danger)', color: '#fff' }"
              @click="removeImage(i)"
            >
              ×
            </button>
          </div>
        </div>
        <div class="flex items-center gap-2">
          <input
            ref="imageInput"
            type="file"
            accept="image/jpeg,image/png,image/webp"
            multiple
            class="hidden"
            @change="onImagesPicked"
          />
          <button
            class="btn btn-ghost shrink-0 !px-2"
            type="button"
            :disabled="sending"
            aria-label="添加图片"
            title="添加图片"
            @click="pickImages"
          >
            <AppIcon name="image" :size="18" />
          </button>
          <textarea
            v-model="input"
            rows="1"
            class="field chat-input max-h-[120px] resize-none"
            placeholder="描述症状或问题，可带图"
            :disabled="sending"
            @keydown="onKeydown"
          />
          <button
            v-if="sending"
            class="btn btn-primary"
            type="button"
            data-testid="stop-button"
            aria-label="停止生成"
            @click="stopGeneration"
          >
            停止
          </button>
          <button v-else class="btn btn-primary" data-testid="send-button" :disabled="!canSend" @click="send">
            发送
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
            <div class="flex items-center gap-1">
              <button
                v-if="conversations.length"
                class="btn btn-ghost !px-2 text-[11px]"
                aria-label="清空全部对话"
                @click="clearAllConversations"
              >
                <AppIcon name="trash" :size="16" />
              </button>
              <button class="btn btn-ghost !px-2" aria-label="关闭会话列表" @click="conversationDrawer = false">
                <AppIcon name="close" />
              </button>
            </div>
          </div>
          <button class="btn btn-primary mb-3 w-full" @click="newConversation()">新建对话</button>
          <div class="scroll-thin flex flex-1 flex-col gap-1 overflow-y-auto">
            <ConversationItem
              v-for="item in conversations"
              :key="item.id"
              :conversation="item"
              :active="item.id === activeId"
              @select="openConversation"
              @remove="deleteConversation"
            />
          </div>
        </div>
      </div>
    </transition>
  </div>
</template>

<style scoped>
/* 折叠只改宽度并裁切内容，动画过程中文字不重排、不换行。
   栏间距交给父级 flex 的 gap，这里不再额外加 margin，否则两份间距叠一起 */
.conversation-rail {
  width: 230px;
  overflow: hidden;
  transition:
    width 220ms ease,
    opacity 150ms ease,
    padding 220ms ease;
}

.conversation-rail.is-collapsed {
  width: 0;
  padding-left: 0;
  padding-right: 0;
  border-width: 0;
  opacity: 0;
  visibility: hidden;
  pointer-events: none;
}

/* 会话项占满可用宽度并留出一条滚动条的位置，避免贴边溢出到卡片圆角外。
   条目自身的样式（选中态、删除按钮的显隐）在 ConversationItem 里，
   scoped 样式穿透不进子组件，重复写在这里只会变成死规则。 */
.conversation-list {
  margin-right: -6px;
  padding-right: 6px;
}

/* 加载状态卡：柔和脉动点 + 阶段文案 + 细进度条，与上方卡片同宽且始终落在旧卡片下方 */
.loader-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: var(--color-card-surface);
  border-color: var(--color-card-border);
  box-shadow: 0 1px 2px var(--color-shadow);
}

.loader-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.loader-pulse {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  flex-shrink: 0;
  background: var(--color-primary);
  box-shadow: 0 0 0 0 color-mix(in srgb, var(--color-primary) 35%, transparent);
  animation: loader-pulse-ring 1.6s ease-out infinite;
}

@keyframes loader-pulse-ring {
  0% {
    transform: scale(0.92);
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--color-primary) 38%, transparent);
  }
  70% {
    transform: scale(1);
    box-shadow: 0 0 0 6px color-mix(in srgb, var(--color-primary) 0%, transparent);
  }
  100% {
    transform: scale(0.92);
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--color-primary) 0%, transparent);
  }
}

.loader-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--color-text-primary);
}

.loader-hint {
  margin: 0;
  padding-left: 16px;
  font-size: 12px;
  color: var(--color-text-secondary);
  min-height: 18px;
}

.loader-track {
  height: 3px;
  border-radius: 999px;
  background: var(--color-bg-secondary);
  overflow: hidden;
}

.loader-bar {
  display: block;
  height: 100%;
  width: 36%;
  border-radius: 999px;
  background: linear-gradient(
    90deg,
    transparent,
    color-mix(in srgb, var(--color-primary) 85%, transparent),
    transparent
  );
  animation: loader-slide 1.5s ease-in-out infinite;
}

@keyframes loader-slide {
  0% {
    transform: translateX(-110%);
  }
  100% {
    transform: translateX(340%);
  }
}

@media (prefers-reduced-motion: reduce) {
  .loader-pulse,
  .loader-bar {
    animation: none;
  }
}

/* 计划详情：按日期分组的任务清单。列表自己滚，30 天最多 90 条也不会把卡片
   撑到把输入框顶出去；滚动条沿用全局隐藏规则 */
.plan-detail {
  max-height: 320px;
  overflow-y: auto;
  scrollbar-width: none;
  border: 1px solid var(--color-border);
  border-radius: 8px;
}

.plan-detail::-webkit-scrollbar {
  width: 0;
  height: 0;
}

.plan-detail-day {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  font-size: 11px;
  color: var(--color-text-tertiary);
  background: var(--color-bg-secondary);
  position: sticky;
  top: 0;
  z-index: 1;
}

.plan-detail-task {
  padding: 8px 10px;
  border-top: 1px solid var(--color-border);
}

.plan-detail-note {
  margin: 6px 0 0;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 11px;
  line-height: 1.7;
  color: var(--color-text-secondary);
  background: var(--color-bg-secondary);
}

.plan-detail-foot {
  padding: 8px 10px;
  border-top: 1px solid var(--color-border);
  font-size: 11px;
  line-height: 1.7;
  color: var(--color-text-tertiary);
}

/* 计划已生效可视化卡片：与 ChangeCard 同宽同级，突出完成状态与打卡入口 */
.plan-active-card {
  border: 1px solid color-mix(in srgb, var(--color-success) 32%, var(--color-card-border));
  border-radius: var(--radius-sub);
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--color-success) 6%, var(--color-card-surface)) 0%,
    var(--color-card-surface) 58%
  );
  padding: 13px 14px 11px;
  box-shadow: 0 2px 8px color-mix(in srgb, var(--color-success) 8%, var(--color-shadow));
}

.plan-active-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.plan-active-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 9px;
  flex-shrink: 0;
  background: color-mix(in srgb, var(--color-success) 15%, transparent);
  color: var(--color-success);
}

.plan-active-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.plan-active-sub {
  margin: 2px 0 0;
  font-size: 11px;
  color: var(--color-text-secondary);
}

.plan-active-badge {
  flex-shrink: 0;
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--color-success) 14%, transparent);
  color: var(--color-success);
}

.plan-active-body {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--color-bg-secondary);
}

.plan-active-pill {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.plan-active-foot {
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px solid var(--color-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.plan-active-time {
  font-size: 11px;
  color: var(--color-text-tertiary);
}

/* 同一会话间隔 3 分钟以上显示时间分割线 */
.chat-time-divider {
  display: flex;
  justify-content: center;
  margin: 4px 0;
}

.chat-time-divider span {
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--color-bg-secondary);
  font-size: 11px;
  line-height: 1.5;
  color: var(--color-text-tertiary);
}

/* 底部聊天输入框：单行时占位符与两侧按钮精确垂直居中，多行仍可自动撑开 */
textarea.chat-input {
  height: 40px;
  min-height: 40px;
  padding: 10px 14px;
  line-height: 18px;
}

/* 依据折叠与悬停单行跑马灯预览：默认收起节省空间，鼠标悬停展开单行平滑滚动预览 */
.sources-toggle {
  cursor: pointer;
}

.sources-marquee {
  max-height: 0;
  opacity: 0;
  overflow: hidden;
  white-space: nowrap;
  pointer-events: none;
  transition: max-height 180ms ease, opacity 180ms ease, margin-top 180ms ease;
  mask-image: linear-gradient(90deg, transparent 0, #000 12px, #000 calc(100% - 12px), transparent 100%);
  -webkit-mask-image: linear-gradient(90deg, transparent 0, #000 12px, #000 calc(100% - 12px), transparent 100%);
}

.sources-box:not(.is-expanded):hover .sources-marquee,
.sources-box:not(.is-expanded):focus-within .sources-marquee {
  max-height: 24px;
  opacity: 1;
  margin-top: 4px;
}

.sources-marquee-track {
  display: inline-flex;
  align-items: center;
  width: max-content;
  gap: 28px;
  animation: sources-marquee-scroll 14s linear infinite;
  animation-play-state: paused;
}

.sources-box:not(.is-expanded):hover .sources-marquee-track,
.sources-box:not(.is-expanded):focus-within .sources-marquee-track {
  animation-play-state: running;
}

.sources-marquee-text {
  display: inline-block;
  font-size: 11px;
  color: var(--color-text-secondary);
}

@keyframes sources-marquee-scroll {
  0% {
    transform: translateX(0);
  }
  100% {
    transform: translateX(-50%);
  }
}

@media (prefers-reduced-motion: reduce) {
  .sources-marquee-track {
    animation: none;
  }
}
</style>
