<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'

import { reportApi } from '@/api'
import type { ReportRecord, ReportSummary } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'
import { localToday } from '@/utils/datetime'
import { downloadReportMarkdown, printReport } from '@/utils/report'

/**
 * 报告中心：系统报告按评估/周期生成，只能看不能改；
 * 我的上传是用户自己归档的体检资料，一条记录一张卡，文件挂在记录下。
 */
const toast = useToastStore()
const reports = ref<ReportSummary[]>([])
const records = ref<ReportRecord[]>([])
const loading = ref(true)
const loadError = ref('')
const filter = ref<'all' | 'assessment' | 'tracking'>('all')
const busy = ref('')
const recordBusy = ref('')

const dialog = ref(false)
const form = ref({ title: '', record_date: localToday(), note: '' })
const saving = ref(false)
// 已鉴权拉取的封面缩略图 objectURL，按 record.id 缓存，卸载或刷新时统一释放
const coverUrls = ref<Record<string, string>>({})

function revokeCoverUrls() {
  for (const url of Object.values(coverUrls.value)) {
    URL.revokeObjectURL(url)
  }
  coverUrls.value = {}
}

async function loadCoverThumbnails(list: ReportRecord[]) {
  revokeCoverUrls()
  const targets = list.filter((item) => item.cover_file_id)
  if (!targets.length) return
  await Promise.all(
    targets.map(async (item) => {
      if (!item.cover_file_id) return
      try {
        const blob = await reportApi.filePreviewBlob(item.cover_file_id)
        coverUrls.value = { ...coverUrls.value, [item.id]: URL.createObjectURL(blob) }
      } catch {
        // 单张封面加载失败回落到图标占位，不阻断页面展示
      }
    }),
  )
}

const typeLabels: Record<string, string> = {
  assessment: '评估报告',
  tracking: '周期报告',
}

const shown = computed(() =>
  filter.value === 'all' ? reports.value : reports.value.filter((item) => item.report_type === filter.value),
)

const typeFilters = [
  { value: 'all', label: '全部' },
  { value: 'assessment', label: '评估报告' },
  { value: 'tracking', label: '周期报告' },
] as const

function countOf(value: string) {
  return value === 'all' ? reports.value.length : reports.value.filter((item) => item.report_type === value).length
}

function typeLabel(value: string) {
  return typeLabels[value] || value
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const [reportList, recordList] = await Promise.all([reportApi.list(), reportApi.records()])
    reports.value = reportList
    records.value = recordList
    void loadCoverThumbnails(recordList)
  } catch (error) {
    // 两条链路一起读，任一条挂掉都算读取失败，避免半页空白看着像数据没了
    loadError.value = error instanceof Error ? error.message : '读取报告失败'
  } finally {
    loading.value = false
  }
}

async function loadRecords() {
  records.value = await reportApi.records()
  void loadCoverThumbnails(records.value)
}

async function removeReport(item: ReportSummary) {
  if (!window.confirm(`删除「${item.title}」？删除后无法恢复，原评估记录不受影响。`)) return
  busy.value = `delete-${item.id}`
  try {
    await reportApi.remove(item.id)
    reports.value = reports.value.filter((row) => row.id !== item.id)
    toast.success('报告已删除')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    busy.value = ''
  }
}

async function exportMarkdown(item: ReportSummary) {
  busy.value = `export-${item.id}`
  try {
    await downloadReportMarkdown(item)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '导出失败')
  } finally {
    busy.value = ''
  }
}

async function printReportFile(item: ReportSummary) {
  busy.value = `print-${item.id}`
  try {
    await printReport(item.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '导出失败')
  } finally {
    busy.value = ''
  }
}

function openCreate() {
  form.value = { title: '', record_date: localToday(), note: '' }
  dialog.value = true
}

function closeCreate() {
  dialog.value = false
}

async function createRecord() {
  const title = form.value.title.trim()
  if (!title) {
    toast.error('填写记录标题')
    return
  }
  saving.value = true
  try {
    await reportApi.createRecord({
      title,
      record_date: form.value.record_date || null,
      note: form.value.note.trim() || null,
    })
    toast.success('报告记录已创建，可以往里传文件了')
    closeCreate()
    await loadRecords()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '创建失败')
  } finally {
    saving.value = false
  }
}

async function removeRecord(item: ReportRecord) {
  if (!window.confirm(`删除「${item.title}」？这条记录下的文件会一起删除，已写入指标表的数据不受影响。`)) return
  recordBusy.value = `delete-${item.id}`
  try {
    await reportApi.deleteRecord(item.id)
    toast.success('报告记录已删除')
    await loadRecords()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    recordBusy.value = ''
  }
}

function coverLabel(item: ReportRecord) {
  return item.title.slice(0, 1)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && dialog.value) closeCreate()
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown)
  void load()
})

onUnmounted(() => {
  document.removeEventListener('keydown', onKeydown)
  revokeCoverUrls()
})
</script>

<template>
  <div class="flex flex-col gap-4">
    <section class="glass card-pad">
      <div class="page-head">
        <div>
          <h1 class="page-title">报告中心</h1>
          <p class="page-subtitle">系统报告读的是生成时的快照；自己上传的体检资料按记录归档，随时回看</p>
        </div>
        <button class="btn btn-primary" type="button" @click="openCreate">
          <AppIcon name="plus" :size="16" />
          新建报告记录
        </button>
      </div>
    </section>

    <div v-if="loading" class="glass card-pad text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</div>
    <section v-else-if="loadError" class="glass card-pad">
      <EmptyState title="报告读取失败" :description="loadError" action="重试" @action="load" />
    </section>

    <template v-else>
      <section class="glass card-pad">
        <div class="card-head">
          <h2 class="card-title">系统报告</h2>
          <div class="flex flex-wrap items-center gap-2">
            <button
              v-for="option in typeFilters"
              :key="option.value"
              class="chip chip-btn"
              :class="{ 'is-selected': filter === option.value }"
              :aria-pressed="filter === option.value"
              type="button"
              @click="filter = option.value"
            >
              {{ option.label }} {{ countOf(option.value) }}
            </button>
          </div>
        </div>

        <EmptyState
          v-if="!shown.length"
          :title="filter === 'all' ? '还没有系统报告' : '这一类还没有报告'"
          description="做一次健康评估会生成评估报告，计划周期结束后可以生成周期报告"
          action="去评估"
          @action="$router.push('/assessment')"
        />
        <ul v-else class="grid gap-2 sm:grid-cols-2">
          <li v-for="item in shown" :key="item.id" class="tile flex flex-col gap-2">
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <span class="chip">{{ typeLabel(item.report_type) }}</span>
                <p class="mt-1 truncate text-[13px] font-medium">{{ item.title }}</p>
                <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                  {{ new Date(item.created_at).toLocaleString('zh-CN') }}
                </p>
              </div>
            </div>
            <div class="mt-auto flex flex-wrap items-center gap-2">
              <RouterLink :to="`/reports/${item.id}`" class="btn btn-ghost !px-3 !py-1 text-[11px]">查看</RouterLink>
              <button
                class="btn btn-ghost !px-3 !py-1 text-[11px]"
                type="button"
                :disabled="busy === `export-${item.id}`"
                @click="exportMarkdown(item)"
              >
                {{ busy === `export-${item.id}` ? '导出中' : '导出 Markdown' }}
              </button>
              <button
                class="btn btn-ghost !px-3 !py-1 text-[11px]"
                type="button"
                :disabled="busy === `print-${item.id}`"
                @click="printReportFile(item)"
              >
                {{ busy === `print-${item.id}` ? '准备中' : '打印 / 存 PDF' }}
              </button>
              <button
                class="btn btn-ghost ml-auto !px-2.5 !py-1 text-[11px]"
                type="button"
                :style="{ color: 'var(--color-danger)' }"
                :disabled="busy === `delete-${item.id}`"
                @click="removeReport(item)"
              >
                {{ busy === `delete-${item.id}` ? '删除中' : '删除' }}
              </button>
            </div>
          </li>
        </ul>
      </section>

      <section class="glass card-pad">
        <div class="card-head">
          <h2 class="card-title">我的上传</h2>
          <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">共 {{ records.length }} 条记录</span>
        </div>

        <EmptyState
          v-if="!records.length"
          title="还没有报告记录"
          description="新建一条记录，把体检单、影像报告或医生给的资料传进去归档"
          action="新建报告记录"
          @action="openCreate"
        />
        <ul v-else class="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          <li v-for="item in records" :key="item.id" class="tile-card flex flex-col overflow-hidden">
            <RouterLink :to="`/reports/records/${item.id}`" class="group block">
              <div class="cover relative flex items-center justify-center overflow-hidden" :style="{ background: 'var(--color-bg-secondary)' }">
                <img
                  v-if="coverUrls[item.id]"
                  :src="coverUrls[item.id]"
                  :alt="item.title"
                  class="h-full w-full object-cover transition-transform duration-300 group-hover:scale-105"
                />
                <div v-else class="flex flex-col items-center gap-1" :style="{ color: 'var(--color-text-tertiary)' }">
                  <AppIcon name="book" :size="24" />
                  <span class="text-[11px]">{{ item.file_count ? `${item.file_count} 份资料` : coverLabel(item) }}</span>
                </div>
                <span
                  v-if="coverUrls[item.id] && item.file_count"
                  class="absolute bottom-2 right-2 rounded-full bg-black/55 px-2 py-0.5 text-[10px] text-white backdrop-blur-sm"
                >
                  {{ item.file_count }} 份文件
                </span>
              </div>
            </RouterLink>
            <div class="flex flex-1 flex-col gap-1 p-3">
              <RouterLink :to="`/reports/records/${item.id}`" class="truncate text-[13px] font-medium">
                {{ item.title }}
              </RouterLink>
              <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ item.record_date || '未填检查日期' }} · {{ item.file_count }} 份文件
              </p>
              <p class="text-[11px]" :style="{ color: 'var(--color-text-secondary)' }">{{ item.parse_summary }}</p>
              <div class="mt-2 flex flex-wrap items-center gap-1.5 border-t pt-2" :style="{ borderColor: 'var(--color-border)' }">
                <RouterLink :to="`/reports/records/${item.id}`" class="btn btn-ghost !px-2 !py-1 text-[11px]">查看</RouterLink>
                <RouterLink :to="`/reports/records/${item.id}`" class="btn btn-ghost !px-2 !py-1 text-[11px]">添加文件</RouterLink>
                <button
                  class="btn btn-ghost !px-2 !py-1 text-[11px]"
                  type="button"
                  :disabled="recordBusy === `delete-${item.id}`"
                  @click="removeRecord(item)"
                >
                  {{ recordBusy === `delete-${item.id}` ? '删除中' : '删除' }}
                </button>
              </div>
            </div>
          </li>
        </ul>
      </section>
    </template>

    <transition name="fade">
      <div v-if="dialog" class="fixed inset-0 z-50 flex items-center justify-center p-4">
        <div class="absolute inset-0 bg-black/20" @click="closeCreate" />
        <div class="glass-strong relative w-full max-w-[420px] rounded-[16px] p-5">
          <div class="flex items-center justify-between gap-3">
            <h2 class="text-[14px] font-semibold">新建报告记录</h2>
            <button class="btn btn-ghost !px-2 !py-1" type="button" aria-label="关闭" @click="closeCreate">
              <AppIcon name="close" :size="16" />
            </button>
          </div>
          <div class="mt-3 flex flex-col gap-3">
            <div>
              <label class="label" for="record-title">标题</label>
              <input id="record-title" v-model="form.title" class="field" maxlength="128" placeholder="例如：2026 年 11 月体检" />
            </div>
            <div>
              <label class="label" for="record-date">检查日期</label>
              <input id="record-date" v-model="form.record_date" class="field" type="date" />
            </div>
            <div>
              <label class="label" for="record-note">备注</label>
              <textarea id="record-note" v-model="form.note" class="field h-20 resize-none" maxlength="500" placeholder="可留空，例如：社区医院年度体检" />
            </div>
          </div>
          <div class="mt-4 flex justify-end gap-2">
            <button class="btn btn-ghost" type="button" @click="closeCreate">取消</button>
            <button class="btn btn-primary" type="button" :disabled="saving" @click="createRecord">
              {{ saving ? '创建中' : '创建记录' }}
            </button>
          </div>
        </div>
      </div>
    </transition>
  </div>
</template>

<style scoped>
.cover {
  height: 112px;
}
</style>
