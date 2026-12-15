<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { profileApi, reportApi } from '@/api'
import { tokens } from '@/api/client'
import type { ExtractedDocument, FileItem, ReportRecordDetail } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'
import { downloadBlob } from '@/utils/download'

/**
 * 报告记录详情：一条记录就是一个归档袋。
 *
 * 上传只做准入与落盘，不解析——一份 PDF 跑模型要几十秒，串在上传请求里用户会以为
 * 传失败了（文件其实已经存好）。识别由用户点「AI 识别」显式触发，结果留在文件上，
 * 之后要生成分析直接取这份结果，不重跑模型。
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
// 每份文件识别出的字段，点「查看结果」时按文件 id 缓存，避免反复请求
const extracted = ref<Record<string, ExtractedDocument>>({})
const openExtracted = ref('')
// 进度提示：批量识别或综合分析时显示当前步骤
const analyzing = ref(false)
const analyzeStage = ref('')

const recordId = computed(() => String(route.params.id))

// 这条记录的分析快照。后端算一次存一次，页面只读，不会重算
const analysis = computed(() => record.value?.ai_analysis || null)
// 已识别的文件数与待识别文件数
const parsedCount = computed(() => (record.value?.files || []).filter((item) => item.parse_status === 'parsed').length)
const unparsedCount = computed(() =>
  (record.value?.files || []).filter((item) => item.parse_status === 'pending' || item.parse_status === 'failed').length,
)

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
  let done = 0
  let failed = 0
  try {
    for (const file of list) {
      // 第一步：先完成全部原件上传落盘，不阻塞在单张解析上
      try {
        await reportApi.uploadRecordFile(recordId.value, file)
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
    await load()
  }

  // 第二步：全部文件上传完毕后，自动统一执行 AI 识别与综合分析
  if (done > 0 && record.value?.files.length) {
    await runAnalysis()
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

async function parseItem(item: FileItem) {
  busy.value = `parse-${item.id}`
  try {
    const result = await reportApi.parseRecordFile(recordId.value, item.id)
    toast.success(result.parse_message || '识别完成')
    // 识别结果变了，缓存的旧结果作废，下次展开重新取
    delete extracted.value[item.id]
    if (openExtracted.value === item.id) openExtracted.value = ''
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '识别失败')
  } finally {
    busy.value = ''
  }
}

async function toggleExtracted(item: FileItem) {
  if (openExtracted.value === item.id) {
    openExtracted.value = ''
    return
  }
  openExtracted.value = item.id
  if (extracted.value[item.id]) return
  busy.value = `view-${item.id}`
  try {
    extracted.value = { ...extracted.value, [item.id]: await profileApi.extracted(item.id) }
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '读取识别结果失败')
    openExtracted.value = ''
  } finally {
    busy.value = ''
  }
}

async function reparse(item: FileItem) {
  if (!window.confirm('重新识别会覆盖这份文件的识别结果，已写入指标表的数值不会改变。继续？')) return
  await parseItem(item)
}

async function parseAll() {
  const pending = (record.value?.files || []).filter((item) => item.parse_status === 'pending')
  if (!pending.length) return
  busy.value = 'parse-all'
  let done = 0
  try {
    for (const item of pending) {
      try {
        await reportApi.parseRecordFile(recordId.value, item.id)
        done += 1
      } catch (error) {
        toast.error(`${item.original_filename}：${error instanceof Error ? error.message : '识别失败'}`)
      }
    }
    if (done) toast.success(`已识别 ${done} 份文件`)
  } finally {
    busy.value = ''
    await load()
  }
}

async function runAnalysis() {
  if (!record.value?.files.length || analyzing.value) return
  analyzing.value = true
  try {
    // 一键全部分析：先把所有待识别/识别失败的文件统一识别，再生成整条记录的综合分析
    const toParse = (record.value.files || []).filter(
      (item) => item.parse_status === 'pending' || item.parse_status === 'failed',
    )
    for (let i = 0; i < toParse.length; i += 1) {
      const item = toParse[i]
      analyzeStage.value = `正在识别文件 ${i + 1}/${toParse.length}：${item.original_filename}`
      try {
        await reportApi.parseRecordFile(recordId.value, item.id)
        delete extracted.value[item.id]
      } catch (error) {
        toast.error(`${item.original_filename}：${error instanceof Error ? error.message : '识别失败'}`)
      }
    }
    if (toParse.length) {
      await load()
    }
    if (!parsedCount.value) {
      toast.error('当前没有可识别出内容的文件，无法生成综合分析')
      return
    }
    analyzeStage.value = 'AI 正在汇总指标并生成综合分析...'
    await reportApi.analyzeRecord(recordId.value)
    toast.success('AI 已完成全部文件分析')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '生成分析失败')
  } finally {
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
            @click="runAnalysis"
          >
            {{ analyzing ? 'AI 分析中' : analysis && !unparsedCount ? '重新 AI 分析' : 'AI 分析' }}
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
      <!-- AI 综合分析：置顶展示，上传完成后自动触发；未分析时点「AI 分析」一键全部分析 -->
      <section class="glass card-pad">
        <div class="card-head">
          <div>
            <h2 class="card-title">AI 综合分析</h2>
            <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              文件上传完成后自动统一分析；未分析时点「AI 分析」即可一键分析全部文件
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <span v-if="analysis && !analyzing" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ analysis.metric_count || 0 }} 项指标 · {{ analysis.profile_field_count || 0 }} 项档案字段
              <template v-if="analysis.generated_at">· {{ new Date(analysis.generated_at).toLocaleString('zh-CN') }}</template>
            </span>
            <button
              v-if="record.files.length"
              class="btn btn-primary !px-3 !py-1 text-[11px]"
              type="button"
              :disabled="analyzing || uploading"
              @click="runAnalysis"
            >
              {{ analyzing ? 'AI 分析中' : analysis && !unparsedCount ? '重新 AI 分析' : 'AI 分析' }}
            </button>
            <button
              v-if="analysis"
              class="btn btn-ghost !px-3 !py-1 text-[11px]"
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
          上传体检报告或化验单后，全部文件上传完毕会自动开始 AI 综合分析。
        </p>

        <template v-else-if="analysis">
          <div
            v-if="unparsedCount"
            class="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-[12px] border px-3 py-2 text-[12px]"
            :style="{ borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }"
          >
            <span>还有 {{ unparsedCount }} 份文件未纳入分析，点击右侧按钮一键全部分析。</span>
            <button class="btn btn-primary !px-3 !py-1 text-[11px]" type="button" :disabled="analyzing || uploading" @click="runAnalysis">
              AI 分析
            </button>
          </div>
          <p class="analysis-summary">{{ analysis.summary || '分析已完成，具体内容见下方小节。' }}</p>
          <div v-for="(section, index) in analysis.sections" :key="index" class="analysis-section">
            <p class="analysis-heading">{{ section.heading }}</p>
            <p v-for="(paragraph, pIndex) in section.paragraphs" :key="`p-${pIndex}`" class="analysis-paragraph">{{ paragraph }}</p>
            <ul v-if="section.items.length" class="analysis-items">
              <li v-for="(item, iIndex) in section.items" :key="`i-${iIndex}`">{{ item }}</li>
            </ul>
          </div>
          <p v-if="!analysis.sections.length && analysis.raw" class="analysis-paragraph">{{ analysis.raw }}</p>
          <p class="analysis-foot">
            分析只依据本记录已识别的数据，不构成诊断或处方；指标异常请携原件就医。
          </p>
        </template>

        <div
          v-else
          class="flex flex-col items-start justify-between gap-3 rounded-[14px] border p-4 sm:flex-row sm:items-center"
          :style="{ borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }"
        >
          <div>
            <p class="text-[13px] font-medium">当前共有 {{ record.files.length }} 份资料待 AI 综合分析</p>
            <p class="mt-0.5 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
              无需逐张点击识别，点击右侧「AI 分析」即可一次性分析全部文件。
            </p>
          </div>
          <button class="btn btn-primary shrink-0" type="button" :disabled="analyzing || uploading" @click="runAnalysis">
            AI 分析
          </button>
        </div>
      </section>

      <section class="glass card-pad">
        <div class="card-head">
          <h2 class="card-title">原始资料（{{ record.files.length }}）</h2>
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
        />        <ul v-else class="mt-3 flex flex-col gap-2">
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
                  {{ sizeText(item.file_size) }} ·
                  <span :class="parseTone(item.parse_status)">{{ parseText(item.parse_status) }}</span>
                  · {{ new Date(item.created_at).toLocaleDateString('zh-CN') }}
                </p>
              </div>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <button
                v-if="item.parse_status === 'parsed'"
                class="btn btn-ghost !px-2 !py-1 text-[11px]"
                type="button"
                :disabled="busy === `view-${item.id}`"
                @click="toggleExtracted(item)"
              >
                {{ openExtracted === item.id ? '收起结果' : '查看结果' }}
              </button>
              <button v-if="canPreview(item)" class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" @click="previewFile(item)">预览</button>
              <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :disabled="busy === `download-${item.id}`" @click="downloadFile(item)">
                {{ busy === `download-${item.id}` ? '下载中' : '下载' }}
              </button>
              <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :disabled="busy === `detach-${item.id}`" @click="detach(item)">移出</button>
              <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :disabled="busy === `delete-${item.id}`" @click="deleteFile(item)">删除</button>
            </div>

            <!-- 识别结果就地展开：结果已经存在文件上，这里只是读出来，不会再跑模型 -->
            <div v-if="openExtracted === item.id && extracted[item.id]" class="extracted-panel">
              <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ extracted[item.id].parse_message || '已读取文件内容' }}
              </p>
              <div v-if="extracted[item.id].fields.length" class="mt-2">
                <p class="text-[11px] font-medium">指标</p>
                <ul class="mt-1 flex flex-wrap gap-1.5">
                  <li v-for="field in extracted[item.id].fields" :key="field.metric_code" class="chip chip-muted">
                    {{ field.label }} {{ field.value }} {{ field.unit }}
                  </li>
                </ul>
              </div>
              <div v-if="extracted[item.id].profile_fields.length" class="mt-2">
                <p class="text-[11px] font-medium">档案字段</p>
                <ul class="mt-1 flex flex-wrap gap-1.5">
                  <li v-for="field in extracted[item.id].profile_fields" :key="field.field_key" class="chip chip-muted">
                    {{ field.label }} {{ field.value }} {{ field.unit }}
                  </li>
                </ul>
              </div>
              <p
                v-if="!extracted[item.id].fields.length && !extracted[item.id].profile_fields.length"
                class="mt-1 text-[11px]"
                :style="{ color: 'var(--color-text-tertiary)' }"
              >
                这份文件里没有识别出可用的指标或档案字段
              </p>
            </div>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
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

/* AI 分析正文：与计划页的说明块同一套字号，长段落可读 */
.analysis-summary {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--radius-sub);
  background: var(--color-bg-secondary);
  font-size: 13px;
  line-height: 1.75;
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
  margin: 0 0 4px;
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-primary);
}

.analysis-paragraph {
  margin: 0 0 6px;
  font-size: 12px;
  line-height: 1.8;
  color: var(--color-text-secondary);
}

.analysis-items {
  margin: 4px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.8;
  color: var(--color-text-secondary);
}

.analysis-foot {
  margin: 12px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--color-text-tertiary);
}
</style>
