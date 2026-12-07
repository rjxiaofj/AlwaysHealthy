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
 * 报告记录详情：一条记录就是一个归档袋。
 * 文件传进来先做准入与识别，识别结果留在文件上，用户在这里看、下载、重新识别或移出。
 * 这里只做归档，不把识别结果写进指标表，写指标仍走指标趋势页的确认流程。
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

const recordId = computed(() => String(route.params.id))

const PARSE_LABELS: Record<string, string> = {
  parsed: '已识别',
  unsupported: '无法识别',
  failed: '识别失败',
  pending: '待识别',
}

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
  try {
    for (const file of list) {
      await reportApi.uploadRecordFile(recordId.value, file)
    }
    toast.success(list.length > 1 ? `已上传 ${list.length} 份文件` : '文件已上传')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '上传失败')
    await load()
  } finally {
    uploading.value = false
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

async function reparse(item: FileItem) {
  if (!window.confirm('重新识别会覆盖这份文件的识别结果，已写入指标表的数值不会改变。继续？')) return
  busy.value = `reparse-${item.id}`
  try {
    await profileApi.reparseFile(item.id)
    toast.success('重新识别完成')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '重新识别失败')
  } finally {
    busy.value = ''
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
          <h2 class="card-title">文件</h2>
          <div class="flex items-center gap-2">
            <button class="btn btn-ghost !px-3 !py-1 text-[11px]" type="button" @click="openPicker">从已有资料归档</button>
            <label class="btn btn-primary !px-3 !py-1 text-[11px] cursor-pointer" :class="{ 'opacity-50': uploading }">
              {{ uploading ? '上传中' : '上传文件' }}
              <input class="hidden" type="file" multiple accept=".pdf,.docx,.pptx,.xlsx,.jpg,.jpeg,.png,.webp" :disabled="uploading" @change="onFileInput" />
            </label>
          </div>
        </div>

        <div
          class="drop-zone flex flex-col items-center justify-center gap-1 rounded-[16px] border border-dashed py-6 text-center"
          :class="{ 'is-dragging': dragging }"
          @dragover.prevent="dragging = true"
          @dragleave.prevent="dragging = false"
          @drop.prevent="onDrop"
        >
          <p class="text-[12px]">把文件拖到这里，或点右上角上传</p>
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
        <ul v-else class="mt-3 flex flex-col gap-2">
          <li v-for="item in record.files" :key="item.id" class="tile flex flex-wrap items-center justify-between gap-3">
            <div class="flex min-w-0 items-center gap-3">
              <div
                class="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-[10px]"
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
              <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" :disabled="busy === `reparse-${item.id}`" @click="reparse(item)">
                {{ busy === `reparse-${item.id}` ? '识别中' : '重新识别' }}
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
</style>
