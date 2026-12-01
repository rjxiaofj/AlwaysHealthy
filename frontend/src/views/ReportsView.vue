<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { reportApi } from '@/api'
import type { ReportSummary } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import { useToastStore } from '@/stores/toast'
import { downloadReportMarkdown, printReport } from '@/utils/report'

const toast = useToastStore()
const reports = ref<ReportSummary[]>([])
const loading = ref(true)
const loadError = ref('')
const filter = ref<'all' | 'assessment' | 'tracking'>('all')
const busy = ref('')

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
    reports.value = await reportApi.list()
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '读取报告失败'
  } finally {
    loading.value = false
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

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-4">
    <section class="glass card-pad">
      <div class="page-head">
        <div>
          <h1 class="page-title">报告中心</h1>
          <p class="page-subtitle">评估报告与周期报告都在这里。报告读的是生成时的快照，后续改档案不会改写历史。</p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button
            v-for="option in typeFilters"
            :key="option.value"
            class="chip chip-btn"
            :class="{ 'is-selected': filter === option.value }"
            :aria-pressed="filter === option.value"
            @click="filter = option.value"
          >
            {{ option.label }} {{ countOf(option.value) }}
          </button>
        </div>
      </div>
    </section>

    <section class="glass card-pad">
      <div v-if="loading" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</div>
      <EmptyState
        v-else-if="loadError"
        title="报告读取失败"
        :description="loadError"
        action="重试"
        @action="load"
      />
      <EmptyState
        v-else-if="!shown.length"
        :title="filter === 'all' ? '还没有报告' : '这一类还没有报告'"
        description="做一次健康评估会生成评估报告，计划周期结束后可以生成周期报告"
        action="去评估"
        @action="$router.push('/assessment')"
      />
      <ul v-else class="flex flex-col gap-2">
        <li
          v-for="item in shown"
          :key="item.id"
          class="tile flex flex-wrap items-center justify-between gap-3"
        >
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <span class="chip">{{ typeLabel(item.report_type) }}</span>
              <span class="truncate text-[13px] font-medium">{{ item.title }}</span>
            </div>
            <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ new Date(item.created_at).toLocaleString('zh-CN') }}
            </p>
          </div>
          <div class="flex shrink-0 items-center gap-2">
            <RouterLink :to="`/reports/${item.id}`" class="btn btn-ghost !px-3 !py-1 text-[11px]">查看</RouterLink>
            <button
              class="btn btn-ghost !px-3 !py-1 text-[11px]"
              :disabled="busy === `export-${item.id}`"
              @click="exportMarkdown(item)"
            >
              {{ busy === `export-${item.id}` ? '导出中' : '导出 Markdown' }}
            </button>
            <button
              class="btn btn-ghost !px-3 !py-1 text-[11px]"
              :disabled="busy === `print-${item.id}`"
              @click="printReportFile(item)"
            >
              {{ busy === `print-${item.id}` ? '准备中' : '打印 / 存 PDF' }}
            </button>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>