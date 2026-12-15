<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { profileApi, reportApi } from '@/api'
import { tokens } from '@/api/client'
import type { FileItem, ReportRecordDetail } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'
import { downloadBlob } from '@/utils/download'

/**
 * 报告记录详情：一条记录就是一个归档袋。
 *
 * 上传先完成全部原件落盘，再统一触发 AI 识别与综合分析。
 * 图片缩略图与弹窗预览均走带 Authorization 头的 Blob 拉取，严禁在 URL 中携带 JWT。
 */
const toast = useToastStore()
const route = useRoute()
const router = useRouter()
const record = ref<ReportRecordDetail | null>(null)
const loading = ref(true)
const loadError = ref('')
const uploading = ref(false)
const dragging = ref(false)
const busy = ref('')
const editing = ref(false)
const editForm = ref({ title: '', record_date: '', note: '' })
const saving = ref(false)
const orphans = ref<FileItem[]>([])
const picking = ref(false)
// 进度提示：批量识别或综合分析时显示当前步骤；parsingFileId 驱动单文件局部遮罩层
const analyzing = ref(false)
const analyzeStage = ref('')
const parsingFileId = ref('')
const autoTriggered = ref(false)
let unmounted = false

// 鉴权拉取的文件预览 Blob URL（按 file.id 缓存），卸载与重载时统一 revoke 防内存泄漏
const previewUrls = ref<Record<string, string>>({})
const previewFailed = ref<Record<string, boolean>>({})
// 灯箱预览状态
const previewItem = ref<FileItem | null>(null)
const previewLoading = ref(false)
const previewZoom = ref(1)

const recordId = computed(() => String(route.params.id))

// 这条记录的分析快照。后端算一次存一次，页面只读，不会重算
const analysis = computed(() => record.value?.ai_analysis || null)
// 过滤冗长的「报告完整内容清单」小节，历史分析也只呈现核心摘要与注意事项
const visibleSections = computed(() =>
  (analysis.value?.sections || []).filter((section) => !String(section.heading || '').includes('完整内容清单')),
)
// 已识别的文件数与待识别文件数
const parsedCount = computed(() => (record.value?.files || []).filter((item) => item.parse_status === 'parsed').length)
const unparsedCount = computed(() =>
  (record.value?.files || []).filter(
    (item) => item.parse_status === 'pending' || item.parse_status === 'failed' || item.parse_status === 'unsupported',
  ).length,
)
const imageFiles = computed(() => (record.value?.files || []).filter((item) => isImage(item.mime_type)))
const previewImageIndex = computed(() => {
  if (!previewItem.value || !isImage(previewItem.value.mime_type)) return -1
  return imageFiles.value.findIndex((item) => item.id === previewItem.value?.id)
})
const currentPreviewUrl = computed(() => (previewItem.value ? previewUrls.value[previewItem.value.id] || '' : ''))

const PARSE_LABELS: Record<string, string> = {
  parsed: '已识别',
  unsupported: '无法识别',
  failed: '识别失败',
  pending: '待识别',
  parsing: '识别中',
}

function parseText(status: string) {
  return PARSE_LABELS[status] || status
}

function parseTone(status: string) {
  if (status === 'parsed') return 'chip-active'
  if (status === 'failed') return 'level-high'
  return 'chip-muted'
}

function sizeText(size: number) {
  return size > 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${Math.round(size / 1024)} KB`
}

function isImage(mime: string) {
  return mime.startsWith('image/')
}

function canPreview(item: FileItem) {
  return item.mime_type === 'application/pdf' || isImage(item.mime_type)
}

function revokeAllPreviews() {
  for (const url of Object.values(previewUrls.value)) {
    URL.revokeObjectURL(url)
  }
  previewUrls.value = {}
  previewFailed.value = {}
}

async function ensurePreviewUrl(item: FileItem): Promise<string> {
  if (previewUrls.value[item.id]) return previewUrls.value[item.id]
  const blob = await reportApi.filePreviewBlob(item.id)
  const url = URL.createObjectURL(blob)
  previewUrls.value = { ...previewUrls.value, [item.id]: url }
  return url
}

async function loadImageThumbnails(files: FileItem[]) {
  const validIds = new Set(files.map((item) => item.id))
  for (const [id, url] of Object.entries(previewUrls.value)) {
    if (!validIds.has(id)) {
      URL.revokeObjectURL(url)
      const next = { ...previewUrls.value }
      delete next[id]
      previewUrls.value = next
    }
  }
  const images = files.filter((item) => isImage(item.mime_type) && !previewUrls.value[item.id])
  await Promise.all(
    images.map(async (item) => {
      try {
        await ensurePreviewUrl(item)
      } catch {
        previewFailed.value = { ...previewFailed.value, [item.id]: true }
      }
    }),
  )
}

async function load(triggerAuto = false, targetId = recordId.value): Promise<ReportRecordDetail | null> {
  if (!targetId || targetId === 'undefined') return null
  loading.value = true
  loadError.value = ''
  let loaded: ReportRecordDetail | null = null
  try {
    loaded = await reportApi.recordDetail(targetId)
    if (!unmounted) {
      record.value = loaded
      void loadImageThumbnails(loaded.files || [])
    }
  } catch (error) {
    // 读失败不能落到空状态，否则看起来像记录被删了
    if (!unmounted) {
      record.value = null
      loadError.value = error instanceof Error ? error.message : '读取记录失败'
    }
  } finally {
    if (!unmounted) loading.value = false
  }
  // 进入页面时如存在已上传但尚未识别的文件，自动在后台逐张识别并生成综合报告
  if (
    !unmounted &&
    triggerAuto &&
    !autoTriggered.value &&
    loaded &&
    loaded.files.some((item) => item.parse_status === 'pending')
  ) {
    autoTriggered.value = true
    void runAnalysis(loaded.id, loaded)
  }
  return loaded
}

async function loadOrphans() {
  // 已有但还没归档的文件，允许直接挂进这条记录，不必重复上传
  const files = await profileApi.files().catch(() => [])
  const attached = new Set((record.value?.files || []).map((item) => item.id))
  orphans.value = files.filter((item) => !attached.has(item.id) && !item.report_record_id)
}

async function openPicker() {
  picking.value = true
  await loadOrphans()
}

async function attach(file: FileItem) {
  busy.value = `attach-${file.id}`
  try {
    record.value = await reportApi.attachRecordFile(recordId.value, file.id)
    void loadImageThumbnails(record.value.files || [])
    toast.success('文件已归档到这条记录')
    picking.value = false
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '归档失败')
  } finally {
    busy.value = ''
  }
}

async function uploadFiles(files: FileList | File[]) {
  const list = Array.from(files)
  const targetRecordId = record.value?.id || recordId.value
  if (!list.length || !targetRecordId || targetRecordId === 'undefined') return
  uploading.value = true
  let done = 0
  let failed = 0
  let latest: ReportRecordDetail | null = null
  try {
    for (const file of list) {
      // 第一步：先完成全部原件上传落盘，不阻塞在单张解析上
      try {
        await reportApi.uploadRecordFile(targetRecordId, file)
        done += 1
      } catch (error) {
        failed += 1
        toast.error(`${file.name}：${error instanceof Error ? error.message : '上传失败'}`)
      }
    }
    if (done) {
      toast.success(
        failed
          ? `已上传 ${done} 份，${failed} 份失败，正在启动 AI 自动分析`
          : `已上传 ${done} 份文件，正在启动 AI 自动分析`,
      )
    }
  } finally {
    uploading.value = false
    latest = await load(false, targetRecordId)
  }

  // 第二步：全部文件上传完毕后，自动统一执行 AI 识别与综合分析
  if (done > 0 && latest?.files.length) {
    await runAnalysis(targetRecordId, latest)
  }
}

function onFileInput(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.files?.length) void uploadFiles(input.files)
  input.value = ''
}

function onDrop(event: DragEvent) {
  dragging.value = false
  if (event.dataTransfer?.files?.length) void uploadFiles(event.dataTransfer.files)
}

async function downloadFile(item: FileItem) {
  busy.value = `download-${item.id}`
  try {
    const response = await fetch(reportApi.fileDownloadUrl(item.id), {
      headers: { Authorization: `Bearer ${tokens.access}` },
    })
    if (!response.ok) throw new Error('下载失败')
    downloadBlob(await response.blob(), item.original_filename)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '下载失败')
  } finally {
    busy.value = ''
  }
}

async function previewFile(item: FileItem) {
  if (!canPreview(item)) return
  previewItem.value = item
  previewZoom.value = 1
  if (previewUrls.value[item.id]) return
  previewLoading.value = true
  try {
    await ensurePreviewUrl(item)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '加载预览失败')
    previewItem.value = null
  } finally {
    previewLoading.value = false
  }
}

function closePreview() {
  previewItem.value = null
  previewZoom.value = 1
}

function stepPreview(delta: number) {
  const idx = previewImageIndex.value
  if (idx < 0 || imageFiles.value.length <= 1) return
  const next = imageFiles.value[(idx + delta + imageFiles.value.length) % imageFiles.value.length]
  if (next) void previewFile(next)
}

function adjustZoom(delta: number) {
  previewZoom.value = Math.min(3, Math.max(0.5, Number((previewZoom.value + delta).toFixed(2))))
}

function openPreviewInNewTab() {
  if (!currentPreviewUrl.value) return
  window.open(currentPreviewUrl.value, '_blank', 'noopener,noreferrer')
}

function onKeydown(event: KeyboardEvent) {
  if (!previewItem.value) return
  if (event.key === 'Escape') closePreview()
  else if (event.key === 'ArrowLeft') stepPreview(-1)
  else if (event.key === 'ArrowRight') stepPreview(1)
}

async function runAnalysis(explicitRecordId?: string, explicitRecord?: ReportRecordDetail | null) {
  const currentRecord = explicitRecord ?? record.value
  const targetRecordId =
    (typeof explicitRecordId === 'string' ? explicitRecordId : '') || currentRecord?.id || recordId.value
  if (!targetRecordId || targetRecordId === 'undefined' || !currentRecord?.files.length || analyzing.value) return
  analyzing.value = true
  try {
    // 第一阶段：先把所有待识别/识别失败/未识别的文件逐张识别完，期间锁定 targetRecordId 防止切页导致 route.params.id 失效
    const toParse = (currentRecord.files || []).filter(
      (item) => item.parse_status === 'pending' || item.parse_status === 'failed' || item.parse_status === 'unsupported',
    )
    for (let i = 0; i < toParse.length; i += 1) {
      const item = toParse[i]
      parsingFileId.value = item.id
      analyzeStage.value = `正在识别文件 ${i + 1}/${toParse.length}：${item.original_filename}`
      try {
        await reportApi.parseRecordFile(targetRecordId, item.id)
      } catch (error) {
        toast.error(`${item.original_filename}：${error instanceof Error ? error.message : '识别失败'}`)
      }
    }
    parsingFileId.value = ''

    // 第二阶段：全部文件识别完成后，再拉取最新状态并生成整条记录的综合分析
    const latest = toParse.length ? await load(false, targetRecordId) : currentRecord
    const hasParsed = (latest?.files || []).some((item) => item.parse_status === 'parsed')
    if (!hasParsed) {
      toast.error('当前没有可识别出内容的文件，无法生成综合分析')
      return
    }
    analyzeStage.value = 'AI 正在汇总全部报告内容并生成综合解读...'
    await reportApi.analyzeRecord(targetRecordId)
    toast.success('AI 已完成全部文件分析')
    if (!unmounted) {
      await load(false, targetRecordId)
    }
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '生成分析失败')
  } finally {
    parsingFileId.value = ''
    analyzing.value = false
    analyzeStage.value = ''
  }
}

async function clearAnalysis() {
  if (!window.confirm('清除这份分析？文件与识别结果都会保留，下次可以重新生成。')) return
  analyzing.value = true
  try {
    await reportApi.clearRecordAnalysis(recordId.value)
    toast.success('分析已清除')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '清除失败')
  } finally {
    analyzing.value = false
  }
}

async function detach(item: FileItem) {
  if (!window.confirm(`把「${item.original_filename}」移出这条记录？文件本身会保留，可以再归档到别的记录。`)) return
  busy.value = `detach-${item.id}`
  try {
    await reportApi.detachRecordFile(recordId.value, item.id)
    toast.success('文件已移出记录')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '移出失败')
  } finally {
    busy.value = ''
  }
}

async function deleteFile(item: FileItem) {
  if (!window.confirm(`彻底删除「${item.original_filename}」？删除后无法恢复。`)) return
  busy.value = `delete-${item.id}`
  try {
    await profileApi.deleteFile(item.id)
    toast.success('文件已删除')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    busy.value = ''
  }
}

function startEdit() {
  if (!record.value) return
  editForm.value = {
    title: record.value.title,
    record_date: record.value.record_date || '',
    note: record.value.note || '',
  }
  editing.value = true
}

async function saveEdit() {
  if (!record.value) return
  if (!editForm.value.title.trim()) {
    toast.error('标题不能为空')
    return
  }
  saving.value = true
  try {
    record.value = await reportApi.updateRecord(record.value.id, {
      title: editForm.value.title.trim(),
      record_date: editForm.value.record_date || null,
      note: editForm.value.note.trim() || null,
    })
    editing.value = false
    toast.success('记录已更新')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function removeRecord() {
  if (!record.value) return
  if (!window.confirm(`删除「${record.value.title}」？记录下的文件会一起删除，已写入指标表的数值不受影响。`)) return
  busy.value = 'delete-record'
  try {
    await reportApi.deleteRecord(record.value.id)
    toast.success('报告记录已删除')
    router.push('/reports')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    busy.value = ''
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown)
  void load(true)
})

onBeforeUnmount(() => {
  unmounted = true
  document.removeEventListener('keydown', onKeydown)
  revokeAllPreviews()
})
</script>

<template>
  <div class="flex flex-col gap-4">
    <!-- 顶部只保留记录本身的元信息与编辑/删除操作，避免与下方 AI 分析按钮重复 -->
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <template v-if="!editing">
            <div class="flex items-center gap-2.5">
              <RouterLink
                to="/reports"
                class="back-icon-btn"
                aria-label="返回报告中心"
                title="返回报告中心"
              >
                <AppIcon name="chevron-left" :size="18" />
              </RouterLink>
              <h1 class="page-title truncate">{{ record?.title || '报告记录' }}</h1>
            </div>
            <p class="page-subtitle pl-[38px]">
              <span v-if="record?.record_date">检查日期 {{ record.record_date }} · </span>
              {{ record?.file_count || 0 }} 份文件 · {{ record?.parse_summary || '' }}
            </p>
            <p v-if="record?.note" class="mt-1 pl-[38px] text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">{{ record.note }}</p>
          </template>
          <div v-else class="flex max-w-[520px] flex-col gap-2">
            <div class="flex items-center gap-2">
              <RouterLink
                to="/reports"
                class="back-icon-btn"
                aria-label="返回报告中心"
                title="返回报告中心"
              >
                <AppIcon name="chevron-left" :size="18" />
              </RouterLink>
              <span class="text-[13px] font-medium">编辑报告记录</span>
            </div>
            <input v-model="editForm.title" class="field" maxlength="128" placeholder="记录标题" />
            <input v-model="editForm.record_date" class="field" type="date" />
            <textarea v-model="editForm.note" class="field h-16 resize-none" maxlength="500" placeholder="备注，可留空" />
            <div class="flex gap-2">
              <button class="btn btn-primary !py-1 text-[12px]" type="button" :disabled="saving" @click="saveEdit">{{ saving ? '保存中' : '保存' }}</button>
              <button class="btn btn-ghost !py-1 text-[12px]" type="button" @click="editing = false">取消</button>
            </div>
          </div>
        </div>
        <div v-if="!editing && record" class="flex flex-wrap items-center gap-2">
          <button class="btn btn-ghost" type="button" @click="startEdit">编辑信息</button>
          <button
            class="btn btn-ghost"
            type="button"
            :style="{ color: 'var(--color-danger)' }"
            :disabled="busy === 'delete-record'"
            @click="removeRecord"
          >
            删除记录
          </button>
        </div>
      </div>
    </section>

    <section v-if="loading" class="glass card-pad text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</section>
    <section v-else-if="loadError" class="glass card-pad">
      <EmptyState title="记录读取失败" :description="loadError" action="重试" @action="load()" />
    </section>

    <template v-else-if="record">
      <!-- AI 综合分析：全页唯一触发入口，按状态呈现清晰的操作层级 -->
      <section class="glass card-pad">
        <div class="card-head">
          <div>
            <h2 class="card-title">AI 综合分析</h2>
            <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              <template v-if="analysis && !analyzing">
                已综合 {{ analysis.metric_count || 0 }} 项指标 · {{ analysis.profile_field_count || 0 }} 项档案字段
                <template v-if="analysis.generated_at">· 更新于 {{ new Date(analysis.generated_at).toLocaleString('zh-CN') }}</template>
              </template>
              <template v-else>
                自动识别记录内的检查单与图片，汇总关键指标与重点关注项
              </template>
            </p>
          </div>
          <!-- 仅在已有分析结果时显示次级管理动作，避免未分析时与下方引导卡片重复出按钮 -->
          <div v-if="analysis && !analyzing" class="flex flex-wrap items-center gap-2">
            <button
              class="btn btn-ghost !px-3 !py-1 text-[11px]"
              type="button"
              data-testid="ai-analyze-button"
              :disabled="analyzing || uploading"
              @click="runAnalysis()"
            >
              {{ unparsedCount ? `补充分析（${unparsedCount} 份新资料）` : '重新分析' }}
            </button>
            <button
              class="btn btn-ghost !px-2.5 !py-1 text-[11px]"
              type="button"
              :disabled="analyzing"
              @click="clearAnalysis"
            >
              清除
            </button>
          </div>
        </div>

        <div v-if="analyzing" class="analysis-loading rounded-[14px] border p-4" role="status" aria-live="polite">
          <div class="flex items-center gap-2.5 text-[13px] font-medium">
            <span class="analysis-spinner" aria-hidden="true" />
            <span>{{ analyzeStage || 'AI 正在统一分析全部体检资料...' }}</span>
          </div>
          <div class="mt-3 flex flex-col gap-2" aria-hidden="true">
            <span class="analysis-bar w-3/4" />
            <span class="analysis-bar w-full" />
            <span class="analysis-bar w-2/3" />
          </div>
        </div>

        <p v-else-if="!record.files.length" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
          先在下方上传体检报告或化验单图片，上传完毕后会自动启动 AI 综合分析。
        </p>

        <template v-else-if="analysis">
          <div class="analysis-scroll" data-testid="ai-analysis-scroll">
            <p class="analysis-summary">{{ analysis.summary || '分析已完成，具体内容见下方要点。' }}</p>
            <div v-for="(section, index) in visibleSections" :key="index" class="analysis-section">
              <p class="analysis-heading">{{ section.heading }}</p>
              <p v-for="(paragraph, pIndex) in section.paragraphs" :key="`p-${pIndex}`" class="analysis-paragraph">{{ paragraph }}</p>
              <ul v-if="section.items.length" class="analysis-items">
                <li v-for="(item, iIndex) in section.items" :key="`i-${iIndex}`">{{ item }}</li>
              </ul>
            </div>
            <p v-if="!visibleSections.length && analysis.raw" class="analysis-paragraph">{{ analysis.raw }}</p>
          </div>
          <p class="analysis-foot">
            分析只依据本记录已识别的数据，不构成诊断或处方；指标异常请携原件就医。
          </p>
        </template>

        <div v-else class="analysis-cta">
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <p class="text-[13px] font-medium">已归档 {{ record.files.length }} 份体检资料，可生成 AI 综合解读</p>
              <span v-if="parsedCount" class="chip chip-active">{{ parsedCount }} 份已识别</span>
              <span v-if="unparsedCount" class="chip chip-muted">{{ unparsedCount }} 份待识别</span>
            </div>
            <p class="mt-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              点击右侧按钮即可一次性识别未解析文件并汇总全部指标，无需逐张操作。
            </p>
          </div>
          <button
            class="btn btn-primary shrink-0"
            type="button"
            data-testid="ai-analyze-button"
            :disabled="analyzing || uploading"
            @click="runAnalysis()"
          >
            开始 AI 分析
          </button>
        </div>
      </section>

      <!-- 原始资料：图文卡片列表 + 点击缩略图即时灯箱预览 -->
      <section class="glass card-pad">
        <div class="card-head">
          <div>
            <h2 class="card-title">原始资料（{{ record.files.length }}）</h2>
            <p v-if="imageFiles.length" class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              点击图片缩略图或「预览」可放大查看，支持左右切换
            </p>
          </div>
          <div class="flex items-center gap-2">
            <button class="btn btn-ghost !px-3 !py-1 text-[11px]" type="button" @click="openPicker">从已有资料归档</button>
            <label class="btn btn-primary !px-3 !py-1 text-[11px] cursor-pointer" :class="{ 'opacity-50': uploading }">
              {{ uploading ? '上传中' : '上传文件' }}
              <input class="hidden" type="file" multiple accept=".pdf,.docx,.pptx,.xlsx,.jpg,.jpeg,.png,.webp" :disabled="uploading" @change="onFileInput" />
            </label>
          </div>
        </div>

        <div
          class="drop-zone flex flex-col items-center justify-center gap-1 rounded-[16px] border border-dashed py-5 text-center"
          :class="{ 'is-dragging': dragging }"
          @dragover.prevent="dragging = true"
          @dragleave.prevent="dragging = false"
          @drop.prevent="onDrop"
        >
          <p class="text-[12px]">把多份体检文件拖到这里或点右上角上传，全部传完后自动执行 AI 分析</p>
          <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            支持 PDF、Word(docx)、PPT(pptx)、Excel(xlsx)、JPG、PNG、WEBP，单个不超过 10MB
          </p>
        </div>

        <div v-if="picking" class="mt-3 rounded-[14px] border p-3" :style="{ borderColor: 'var(--color-border)' }">
          <div class="flex items-center justify-between">
            <span class="text-[12px] font-medium">选择已有资料</span>
            <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" @click="picking = false">收起</button>
          </div>
          <p v-if="!orphans.length" class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            没有未归档的资料，直接上传即可
          </p>
          <ul v-else class="mt-2 flex flex-col gap-1">
            <li v-for="item in orphans" :key="item.id" class="flex items-center justify-between gap-2 text-[12px]">
              <span class="truncate">{{ item.original_filename }} <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">· {{ sizeText(item.file_size) }} · {{ parseText(item.parse_status) }}</span></span>
              <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :disabled="busy === `attach-${item.id}`" @click="attach(item)">归档</button>
            </li>
          </ul>
        </div>

        <EmptyState
          v-if="!record.files.length"
          class="mt-3"
          title="这条记录还没有文件"
          description="上传体检单、影像报告或医生给的资料，识别结果会留在文件上"
        />
        <ul v-else class="mt-3 flex flex-col gap-2.5">
          <li
            v-for="item in record.files"
            :key="item.id"
            class="file-row tile relative flex flex-wrap items-center justify-between gap-3 overflow-hidden"
            :class="{ 'is-reading': parsingFileId === item.id }"
          >
            <div class="flex min-w-0 items-center gap-3">
              <button
                v-if="canPreview(item)"
                type="button"
                class="thumb-box group relative flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-[10px] border"
                :style="{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }"
                :aria-label="`预览 ${item.original_filename}`"
                @click="previewFile(item)"
              >
                <img
                  v-if="isImage(item.mime_type) && previewUrls[item.id]"
                  :src="previewUrls[item.id]"
                  :alt="item.original_filename"
                  class="h-full w-full object-cover transition-transform duration-200 group-hover:scale-105"
                />
                <span
                  v-else-if="isImage(item.mime_type) && !previewFailed[item.id]"
                  class="thumb-shimmer h-full w-full"
                  aria-hidden="true"
                />
                <AppIcon v-else name="book" :size="20" />
                <span class="thumb-hover">预览</span>
              </button>
              <div
                v-else
                class="flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-[10px] border"
                :style="{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }"
              >
                <AppIcon name="book" :size="20" />
              </div>

              <div class="min-w-0">
                <p class="truncate text-[13px] font-medium">{{ item.original_filename }}</p>
                <p class="mt-1 flex flex-wrap items-center gap-1.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  <span>{{ sizeText(item.file_size) }}</span>
                  <span class="chip !px-1.5 !py-0 text-[10px]" :class="parseTone(item.parse_status)">
                    {{ parsingFileId === item.id ? '识别中' : parseText(item.parse_status) }}
                  </span>
                  <span>{{ new Date(item.created_at).toLocaleDateString('zh-CN') }}</span>
                </p>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-1.5">
              <button v-if="canPreview(item)" class="btn btn-ghost !px-2.5 !py-1 text-[11px]" type="button" @click="previewFile(item)">
                预览
              </button>
              <button class="btn btn-ghost !px-2.5 !py-1 text-[11px]" type="button" :disabled="busy === `download-${item.id}`" @click="downloadFile(item)">
                {{ busy === `download-${item.id}` ? '下载中' : '下载' }}
              </button>
              <button class="btn btn-ghost !px-2.5 !py-1 text-[11px]" type="button" :disabled="busy === `detach-${item.id}`" @click="detach(item)">移出</button>
              <button
                class="btn btn-ghost !px-2.5 !py-1 text-[11px]"
                type="button"
                :style="{ color: 'var(--color-danger)' }"
                :disabled="busy === `delete-${item.id}`"
                @click="deleteFile(item)"
              >
                删除
              </button>
            </div>

            <!-- AI 正在读取当前文件时的局部遮罩层：直观显示正在扫描这张报告图片/文件 -->
            <div v-if="parsingFileId === item.id" class="file-reading-mask" role="status" aria-live="polite">
              <span class="file-scan-sweep" aria-hidden="true" />
              <div class="file-reading-pill">
                <span class="analysis-spinner" aria-hidden="true" />
                <span>AI 正在读取这份资料...</span>
              </div>
            </div>
          </li>
        </ul>
      </section>
    </template>

    <!-- 页内灯箱预览弹窗：支持图片缩放、左右切换与 PDF 内嵌预览 -->
    <transition name="fade">
      <div
        v-if="previewItem"
        class="lightbox fixed inset-0 z-50 flex flex-col bg-black/75 backdrop-blur-sm"
        role="dialog"
        aria-modal="true"
        :aria-label="`预览 ${previewItem.original_filename}`"
        @click.self="closePreview"
      >
        <header class="flex items-center justify-between gap-3 px-5 py-3 text-white">
          <div class="min-w-0">
            <p class="truncate text-[13px] font-medium">{{ previewItem.original_filename }}</p>
            <p class="text-[11px] text-white/70">
              {{ sizeText(previewItem.file_size) }}
              <template v-if="previewImageIndex >= 0"> · 第 {{ previewImageIndex + 1 }} / {{ imageFiles.length }} 张</template>
            </p>
          </div>
          <div class="flex items-center gap-2">
            <template v-if="isImage(previewItem.mime_type)">
              <button class="lightbox-btn" type="button" aria-label="缩小" @click="adjustZoom(-0.25)">-</button>
              <span class="min-w-[44px] text-center text-[11px] text-white/85">{{ Math.round(previewZoom * 100) }}%</span>
              <button class="lightbox-btn" type="button" aria-label="放大" @click="adjustZoom(0.25)">+</button>
              <button class="lightbox-btn" type="button" @click="previewZoom = 1">还原</button>
            </template>
            <button v-else class="lightbox-btn" type="button" @click="openPreviewInNewTab">新窗口打开</button>
            <button class="lightbox-btn" type="button" @click="downloadFile(previewItem)">下载</button>
            <button class="lightbox-btn" type="button" aria-label="关闭预览" @click="closePreview">关闭</button>
          </div>
        </header>

        <div class="relative flex min-h-0 flex-1 items-center justify-center overflow-auto p-4" @click.self="closePreview">
          <button
            v-if="previewImageIndex >= 0 && imageFiles.length > 1"
            class="lightbox-nav left-4"
            type="button"
            aria-label="上一张"
            @click="stepPreview(-1)"
          >
            <AppIcon name="chevron-left" :size="20" />
          </button>

          <p v-if="previewLoading" class="text-[13px] text-white/80">正在加载预览...</p>
          <img
            v-else-if="isImage(previewItem.mime_type) && currentPreviewUrl"
            :src="currentPreviewUrl"
            :alt="previewItem.original_filename"
            class="max-h-full max-w-full rounded-[10px] object-contain shadow-2xl transition-transform duration-150"
            :style="{ transform: `scale(${previewZoom})` }"
          />
          <iframe
            v-else-if="currentPreviewUrl"
            :src="currentPreviewUrl"
            :title="previewItem.original_filename"
            class="h-full w-full max-w-[960px] rounded-[12px] bg-white shadow-2xl"
          />

          <button
            v-if="previewImageIndex >= 0 && imageFiles.length > 1"
            class="lightbox-nav right-4"
            type="button"
            aria-label="下一张"
            @click="stepPreview(1)"
          >
            <AppIcon name="chevron-right" :size="20" />
          </button>
        </div>
      </div>
    </transition>
  </div>
</template>

<style scoped>
.analysis-cta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px;
  border-radius: 14px;
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
}

@media (min-width: 640px) {
  .analysis-cta {
    flex-direction: row;
    align-items: center;
  }
}

.analysis-loading {
  border-color: var(--color-border);
  background: var(--color-bg-secondary);
}

.analysis-spinner {
  width: 15px;
  height: 15px;
  flex-shrink: 0;
  border-radius: 999px;
  border: 2px solid color-mix(in srgb, var(--color-primary) 22%, transparent);
  border-top-color: var(--color-primary);
  animation: analysis-spin 0.85s linear infinite;
}

.analysis-bar {
  display: block;
  height: 8px;
  border-radius: 999px;
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--color-text-tertiary) 16%, transparent) 25%,
    color-mix(in srgb, var(--color-text-tertiary) 32%, transparent) 50%,
    color-mix(in srgb, var(--color-text-tertiary) 16%, transparent) 75%
  );
  background-size: 200% 100%;
  animation: analysis-shimmer 1.4s ease-in-out infinite;
}

.thumb-shimmer {
  display: block;
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--color-text-tertiary) 10%, transparent) 25%,
    color-mix(in srgb, var(--color-text-tertiary) 22%, transparent) 50%,
    color-mix(in srgb, var(--color-text-tertiary) 10%, transparent) 75%
  );
  background-size: 200% 100%;
  animation: analysis-shimmer 1.4s ease-in-out infinite;
}

.thumb-box {
  cursor: pointer;
}

.thumb-hover {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 500;
  color: #fff;
  background: rgba(0, 0, 0, 0.45);
  opacity: 0;
  transition: opacity 150ms ease;
}

.thumb-box:hover .thumb-hover,
.thumb-box:focus-visible .thumb-hover {
  opacity: 1;
}

.file-row {
  transition: border-color 150ms ease, background-color 150ms ease;
}

.file-row:hover {
  border-color: color-mix(in srgb, var(--color-primary) 26%, var(--color-border));
}

.file-row.is-reading {
  border-color: color-mix(in srgb, var(--color-primary) 45%, var(--color-border));
}

.back-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  border-radius: 999px;
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
  color: var(--color-text-primary);
  transition: background-color 140ms ease, border-color 140ms ease;
}

.back-icon-btn:hover {
  border-color: color-mix(in srgb, var(--color-primary) 40%, var(--color-border));
  background: color-mix(in srgb, var(--color-primary) 8%, var(--color-bg-secondary));
}

.file-reading-mask {
  position: absolute;
  inset: 0;
  z-index: 3;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--color-card-surface) 78%, transparent);
  backdrop-filter: blur(2px);
}

.file-scan-sweep {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    90deg,
    transparent 0%,
    color-mix(in srgb, var(--color-primary) 16%, transparent) 50%,
    transparent 100%
  );
  animation: file-scan-move 1.6s ease-in-out infinite;
}

.file-reading-pill {
  position: relative;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--color-primary) 30%, var(--color-border));
  background: var(--color-card-surface);
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-primary);
  box-shadow: 0 4px 12px var(--color-shadow);
}

@keyframes file-scan-move {
  0% {
    transform: translateX(-100%);
  }
  100% {
    transform: translateX(100%);
  }
}

.lightbox-btn {
  padding: 5px 10px;
  border-radius: 8px;
  font-size: 12px;
  color: #fff;
  background: rgba(255, 255, 255, 0.14);
  transition: background-color 140ms ease;
}

.lightbox-btn:hover {
  background: rgba(255, 255, 255, 0.26);
}

.lightbox-nav {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  border-radius: 999px;
  color: #fff;
  background: rgba(255, 255, 255, 0.16);
  transition: background-color 140ms ease;
}

.lightbox-nav:hover {
  background: rgba(255, 255, 255, 0.3);
}

@keyframes analysis-spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes analysis-shimmer {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}

.drop-zone {
  border-color: var(--color-border);
  background: color-mix(in srgb, var(--color-primary) 2%, transparent);
  transition:
    border-color 140ms ease,
    background 140ms ease;
}

.drop-zone.is-dragging {
  border-color: var(--color-primary);
  background: color-mix(in srgb, var(--color-primary) 7%, transparent);
}

/* 识别结果面板：接在文件行下方，整行宽度，和上方 file 行共用一条分隔 */
.extracted-panel {
  flex-basis: 100%;
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: var(--radius-sub);
  background: var(--color-bg-secondary);
}

/* AI 分析正文：固定最大高度可上下滑动，避免长内容把下方原始资料顶出首屏 */
.analysis-scroll {
  max-height: 360px;
  overflow-y: auto;
  padding-right: 6px;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--color-text-tertiary) 35%, transparent) transparent;
}

.analysis-scroll::-webkit-scrollbar {
  width: 6px;
}

.analysis-scroll::-webkit-scrollbar-track {
  background: transparent;
}

.analysis-scroll::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--color-text-tertiary) 32%, transparent);
}

.analysis-scroll::-webkit-scrollbar-thumb:hover {
  background: color-mix(in srgb, var(--color-text-tertiary) 52%, transparent);
}

.analysis-summary {
  margin: 0;
  padding: 12px 14px;
  border-radius: var(--radius-sub);
  background: var(--color-bg-secondary);
  font-size: 13px;
  font-weight: 500;
  line-height: 1.75;
  color: var(--color-text-primary);
}

.analysis-section {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--color-border);
}

.analysis-section:first-of-type {
  border-top: 0;
}

.analysis-heading {
  margin: 0 0 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.analysis-paragraph {
  margin: 0 0 6px;
  font-size: 12.5px;
  line-height: 1.8;
  color: var(--color-text-secondary);
}

.analysis-items {
  margin: 4px 0 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.8;
  color: var(--color-text-secondary);
  list-style-type: disc;
}

.analysis-items li + li {
  margin-top: 4px;
}

.analysis-foot {
  margin: 12px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--color-text-tertiary);
}
</style>
