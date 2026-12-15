<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { profileApi, reportApi } from '@/api'
import { tokens } from '@/api/client'
import type { FileItem, ReportRecordDetail } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'
import { downloadBlob } from '@/utils/download'

/**
 * 报告记录详情：一条记录就是一次完整的体检归档。
 * 上传多份文件时先快速完成全部上传，全部上传结束后自动触发整条记录的 AI 综合分析；
 * 未分析或需要重跑时，通过统一的「AI 分析」按钮一键全部分析，无需逐张点识别。
 * 这里只做归档与客观汇总，不把指标直接写进指标表，写指标仍走指标趋势页的确认流程。
 */
const toast = useToastStore()
const route = useRoute()
const router = useRouter()
const record = ref<ReportRecordDetail | null>(null)
const loading = ref(true)
const loadError = ref('')
const uploading = ref(false)
const uploadProgress = ref('')
const analyzing = ref(false)
const dragging = ref(false)
const busy = ref('')
const editing = ref(false)
const editForm = ref({ title: '', record_date: '', note: '' })
const saving = ref(false)
const orphans = ref<FileItem[]>([])
const picking = ref(false)

const recordId = computed(() => String(route.params.id))

const PARSE_LABELS: Record<string, string> = {
  parsed: '已识别',
  unsupported: '无法识别',
  failed: '识别失败',
  pending: '待分析',
}

const hasPendingFiles = computed(() =>
  (record.value?.files || []).some((item) => item.parse_status === 'pending' || item.parse_status === 'failed'),
)

const analysisStale = computed(() => {
  const current = record.value
  if (!current || !current.files.length) return false
  if (!current.analysis) return true
  return hasPendingFiles.value || current.analysis.file_count !== current.files.length
})

const analysisButtonLabel = computed(() => {
  if (analyzing.value) return 'AI 分析中'
  if (!record.value?.analysis || analysisStale.value) return 'AI 分析'
  return '重新 AI 分析'
})

function parseText(status: string) {
  return PARSE_LABELS[status] || status
}

function sizeText(size: number) {
  return size > 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${Math.round(size / 1024)} KB`
}

function isImage(mime: string) {
  return mime.startsWith('image/')
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    record.value = await reportApi.recordDetail(recordId.value)
  } catch (error) {
    // 读失败不能落到空状态，否则看起来像记录被删了
    record.value = null
    loadError.value = error instanceof Error ? error.message : '读取记录失败'
  } finally {
    loading.value = false
  }
}

async function analyzeAll(force = false) {
  if (!record.value?.files.length || analyzing.value) return
  analyzing.value = true
  try {
    record.value = await reportApi.analyzeRecord(recordId.value, force)
    toast.success('AI 已完成全部文件分析')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : 'AI 分析失败，请稍后重试')
  } finally {
    analyzing.value = false
  }
}

async function onManualAnalyze() {
  if (!record.value?.files.length) return
  // 有待分析/未覆盖的文件时直接补跑并汇总；已经全部分析过再点按钮则强制全量重跑
  const force = !!record.value.analysis && !analysisStale.value
  await analyzeAll(force)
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
    toast.success('文件已归档到这条记录')
    picking.value = false
    await analyzeAll(false)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '归档失败')
  } finally {
    busy.value = ''
  }
}

async function uploadFiles(files: FileList | File[]) {
  const list = Array.from(files)
  if (!list.length) return
  uploading.value = true
  let uploadedCount = 0
  try {
    // 第一阶段：先完成全部文件上传（autoParse=false 不阻塞在单张解析上）
    for (let i = 0; i < list.length; i += 1) {
      uploadProgress.value = `正在上传 ${i + 1}/${list.length}`
      await reportApi.uploadRecordFile(recordId.value, list[i], { autoParse: false })
      uploadedCount += 1
    }
    toast.success(uploadedCount > 1 ? `已上传 ${uploadedCount} 份文件，正在启动 AI 自动分析` : '文件已上传，正在启动 AI 自动分析')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '上传失败')
    await load()
  } finally {
    uploading.value = false
    uploadProgress.value = ''
  }

  // 第二阶段：全部文件上传完毕后，由 AI 自动统一分析整条记录
  if (uploadedCount > 0 && record.value?.files.length) {
    await analyzeAll(false)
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

function canPreview(item: FileItem) {
  return item.mime_type === 'application/pdf' || isImage(item.mime_type)
}

function previewFile(item: FileItem) {
  window.open(reportApi.filePreviewUrl(item.id), '_blank')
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

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-4">
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <RouterLink to="/reports" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">返回报告中心</RouterLink>
          <template v-if="!editing">
            <h1 class="page-title mt-2">{{ record?.title || '报告记录' }}</h1>
            <p class="page-subtitle">
              <span v-if="record?.record_date">检查日期 {{ record.record_date }} · </span>
              {{ record?.file_count || 0 }} 份文件 · {{ record?.parse_summary || '' }}
            </p>
            <p v-if="record?.note" class="mt-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">{{ record.note }}</p>
          </template>
          <div v-else class="mt-2 flex max-w-[520px] flex-col gap-2">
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
          <button
            v-if="record.files.length"
            class="btn btn-primary"
            type="button"
            data-testid="ai-analyze-button"
            :disabled="analyzing || uploading"
            @click="onManualAnalyze"
          >
            {{ analysisButtonLabel }}
          </button>
          <button class="btn btn-ghost" type="button" @click="startEdit">编辑信息</button>
          <button class="btn btn-ghost" type="button" :disabled="busy === 'delete-record'" @click="removeRecord">删除记录</button>
        </div>
      </div>
    </section>

    <section v-if="loading" class="glass card-pad text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</section>
    <section v-else-if="loadError" class="glass card-pad">
      <EmptyState title="记录读取失败" :description="loadError" action="重试" @action="load" />
    </section>

    <template v-else-if="record">
      <section class="glass card-pad">
        <div class="card-head">
          <div>
            <h2 class="card-title">AI 综合分析</h2>
            <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              文件上传完成后自动统一分析；也可点击右上角「AI 分析」一键分析全部资料
            </p>
          </div>
          <span v-if="record.analysis && !analyzing" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            更新于 {{ new Date(record.analysis.analyzed_at).toLocaleString('zh-CN') }}
          </span>
        </div>

        <div v-if="analyzing" class="analysis-loading rounded-[14px] border p-4" role="status" aria-label="AI 正在分析全部体检资料">
          <div class="flex items-center gap-2.5 text-[13px] font-medium">
            <span class="analysis-spinner" aria-hidden="true" />
            <span>AI 正在统一分析全部 {{ record.files.length }} 份体检资料...</span>
          </div>
          <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            正在汇总各项化验指标与档案信息，请稍候
          </p>
          <div class="mt-3 flex flex-col gap-2" aria-hidden="true">
            <span class="analysis-bar w-3/4" />
            <span class="analysis-bar w-full" />
            <span class="analysis-bar w-2/3" />
          </div>
        </div>

        <EmptyState
          v-else-if="!record.files.length"
          title="上传体检资料后自动生成 AI 分析"
          description="支持一次选择多张体检单照片、PDF 或表格文件，全部上传完成后会自动汇总分析"
        />

        <div
          v-else-if="!record.analysis"
          class="flex flex-col items-start justify-between gap-3 rounded-[14px] border p-4 sm:flex-row sm:items-center"
          :style="{ borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }"
        >
          <div>
            <p class="text-[13px] font-medium">当前共有 {{ record.files.length }} 份资料尚未完成综合分析</p>
            <p class="mt-0.5 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              点击右侧按钮即可一次性分析全部文件并生成结构化体检汇总，无需逐张识别
            </p>
          </div>
          <button
            class="btn btn-primary shrink-0"
            type="button"
            :disabled="analyzing || uploading"
            @click="onManualAnalyze"
          >
            AI 分析
          </button>
        </div>

        <div v-else class="flex flex-col gap-4">
          <div
            v-if="analysisStale"
            class="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border px-3 py-2 text-[12px]"
            :style="{ borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }"
          >
            <span>检测到新增或未分析的文件，建议重新执行一次整份记录的 AI 分析。</span>
            <button class="btn btn-primary !px-3 !py-1 text-[11px]" type="button" :disabled="analyzing || uploading" @click="onManualAnalyze">
              立即全部分析
            </button>
          </div>

          <div class="rounded-[14px] border p-4" :style="{ borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }">
            <div class="flex flex-wrap items-center gap-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              <span class="chip">{{ record.analysis.status === 'completed' ? '全部已分析' : '部分已分析' }}</span>
              <span>已识别 {{ record.analysis.parsed_count }} / {{ record.analysis.file_count }} 份文件</span>
              <span v-if="record.analysis.metrics.length">· 提取 {{ record.analysis.metrics.length }} 项指标</span>
            </div>
            <p class="mt-2 text-[13px] leading-relaxed">{{ record.analysis.summary }}</p>
            <ul v-if="record.analysis.highlights.length" class="mt-3 flex flex-col gap-1.5 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              <li v-for="item in record.analysis.highlights" :key="item">· {{ item }}</li>
            </ul>
          </div>

          <div v-if="record.analysis.metrics.length">
            <h3 class="mb-2 text-[12px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">提取到的关键指标</h3>
            <ul class="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              <li
                v-for="metric in record.analysis.metrics"
                :key="metric.metric_code"
                class="tile flex flex-col gap-1"
              >
                <div class="flex items-baseline justify-between gap-2">
                  <span class="text-[12px] font-medium">{{ metric.label }}</span>
                  <span class="text-[14px] font-semibold">
                    {{ metric.value }}
                    <span class="text-[11px] font-normal" :style="{ color: 'var(--color-text-tertiary)' }">{{ metric.unit }}</span>
                  </span>
                </div>
                <p class="truncate text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  来源：{{ metric.source_filename }}
                </p>
              </li>
            </ul>
          </div>

          <div v-if="record.analysis.profile_fields.length">
            <h3 class="mb-2 text-[12px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">提取到的档案信息</h3>
            <div class="flex flex-wrap gap-2">
              <span v-for="field in record.analysis.profile_fields" :key="field.field_key" class="chip chip-muted">
                {{ field.label }}：{{ field.value }}
              </span>
            </div>
          </div>

          <div v-if="record.analysis.suggestions.length" class="rounded-[12px] border p-3" :style="{ borderColor: 'var(--color-border)' }">
            <h3 class="text-[12px] font-medium">后续关注建议</h3>
            <ul class="mt-1.5 flex flex-col gap-1 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              <li v-for="tip in record.analysis.suggestions" :key="tip">· {{ tip }}</li>
            </ul>
          </div>
        </div>
      </section>

      <section class="glass card-pad">
        <div class="card-head">
          <h2 class="card-title">原始资料（{{ record.files.length }}）</h2>
          <div class="flex items-center gap-2">
            <button class="btn btn-ghost !px-3 !py-1 text-[11px]" type="button" @click="openPicker">从已有资料归档</button>
            <label class="btn btn-primary !px-3 !py-1 text-[11px] cursor-pointer" :class="{ 'opacity-50': uploading }">
              {{ uploading ? (uploadProgress || '上传中') : '上传文件' }}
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
          <p class="text-[12px]">把多份体检文件一次拖到这里，或点右上角上传，传完后将自动执行 AI 分析</p>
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
          description="上传体检单、影像报告或医生给的资料，上传完成后会自动进行 AI 分析"
        />
        <ul v-else class="mt-3 flex flex-col gap-2">
          <li v-for="item in record.files" :key="item.id" class="tile flex flex-wrap items-center justify-between gap-3">
            <div class="flex min-w-0 items-center gap-3">
              <div
                class="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-[8px]"
                :style="{ background: 'var(--color-bg-secondary)' }"
              >
                <img
                  v-if="isImage(item.mime_type)"
                  :src="reportApi.filePreviewUrl(item.id)"
                  :alt="item.original_filename"
                  class="h-full w-full object-cover"
                />
                <AppIcon v-else name="book" :size="18" />
              </div>
              <div class="min-w-0">
                <p class="truncate text-[13px] font-medium">{{ item.original_filename }}</p>
                <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ sizeText(item.file_size) }} · {{ parseText(item.parse_status) }} · {{ new Date(item.created_at).toLocaleDateString('zh-CN') }}
                </p>
              </div>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <button v-if="canPreview(item)" class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" @click="previewFile(item)">预览</button>
              <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :disabled="busy === `download-${item.id}`" @click="downloadFile(item)">
                {{ busy === `download-${item.id}` ? '下载中' : '下载' }}
              </button>
              <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :disabled="busy === `detach-${item.id}`" @click="detach(item)">移出</button>
              <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :disabled="busy === `delete-${item.id}`" @click="deleteFile(item)">删除</button>
            </div>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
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

@media (prefers-reduced-motion: reduce) {
  .analysis-spinner,
  .analysis-bar {
    animation: none;
    opacity: 0.6;
  }
}
</style>
