<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { knowledgeApi, reportApi } from '@/api'
import type { KnowledgeSource, ReportDetail } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import RiskBadge from '@/components/RiskBadge.vue'
import { useToastStore } from '@/stores/toast'
import { downloadReportMarkdown, printReport } from '@/utils/report'

const route = useRoute()
const router = useRouter()
const toast = useToastStore()
const report = ref<ReportDetail | null>(null)
const sources = ref<KnowledgeSource[]>([])
const loading = ref(true)
const loadError = ref('')
const deleting = ref(false)

async function removeReport() {
  if (!report.value || deleting.value) return
  if (!window.confirm(`删除「${report.value.title}」？删除后无法恢复，原评估记录不受影响。`)) return
  deleting.value = true
  try {
    await reportApi.remove(report.value.id)
    toast.success('报告已删除')
    router.push('/reports')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    deleting.value = false
  }
}

async function download() {
  if (!report.value) return
  try {
    await downloadReportMarkdown(report.value)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '导出失败')
  }
}

async function printReportFile() {
  if (!report.value) return
  try {
    await printReport(report.value.id)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '导出失败')
  }
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    report.value = await reportApi.detail(String(route.params.id))
  } catch (error) {
    // 读失败不能落到「报告不存在」的空状态：那是在告诉用户数据没了，
    // 实际只是这次没读出来，必须把错误原因和重试入口一起给出来
    report.value = null
    loadError.value = error instanceof Error ? error.message : '读取报告失败'
    toast.error(loadError.value)
  } finally {
    loading.value = false
  }
  sources.value = await knowledgeApi.sources().catch(() => [])
}

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-4">
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <RouterLink to="/reports" class="text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">返回报告中心</RouterLink>
          <h1 class="page-title mt-2">{{ report?.title || '报告' }}</h1>
          <p class="page-subtitle">
            {{ report ? new Date(report.created_at).toLocaleString('zh-CN') : '' }}
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <RiskBadge v-if="report?.content.overall_level" :level="report.content.overall_level" />
          <button class="btn btn-ghost" @click="download">导出 Markdown</button>
          <button class="btn btn-primary" @click="printReportFile">打印 / 存为 PDF</button>
          <button
            v-if="report"
            class="btn btn-ghost"
            type="button"
            :style="{ color: 'var(--color-danger)' }"
            :disabled="deleting"
            @click="removeReport"
          >
            {{ deleting ? '删除中' : '删除报告' }}
          </button>
        </div>
      </div>
    </section>

    <section v-if="loading" class="glass card-pad text-[12px]">加载中</section>
    <section v-else-if="loadError" class="glass card-pad">
      <EmptyState title="报告读取失败" :description="loadError" action="重试" @action="load" />
    </section>
    <section v-else-if="!report" class="glass card-pad">
      <EmptyState title="报告不存在" description="可能已被删除或不属于当前账号" />
    </section>
    <template v-else>
      <p class="px-1 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
        {{ report.content.disclaimer }}
      </p>
      <section v-for="section in report.content.sections" :key="section.heading" class="glass card-pad">
        <h2 class="card-title">{{ section.heading }}</h2>
        <p v-for="line in section.paragraphs" :key="line" class="text-[13px] leading-relaxed">{{ line }}</p>
        <ul v-if="section.items.length" class="mt-2 flex flex-col gap-1">
          <li v-for="item in section.items" :key="item" class="text-[13px]" :style="{ color: 'var(--color-text-secondary)' }">
            {{ item }}
          </li>
        </ul>
      </section>

      <details v-if="sources.length" class="glass card-pad">
        <summary class="card-title cursor-pointer">资料来源台账 {{ sources.length }} 份</summary>
        <ul class="mt-2 flex flex-col gap-2">
          <li v-for="item in sources" :key="item.source_id" class="tile">
            <p class="text-[12px]">{{ item.title }}</p>
            <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ item.issuing_org }} · 版本 {{ item.version || '未标注' }} · {{ item.publish_date || '发布日期未标注' }} · 适用 {{ item.applicable_population }}
            </p>
          </li>
        </ul>
        <p class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          报告里的医学依据按标题与版本取自这些资料，摘要随代码库一起发布，正式引用请核对出版方原文
        </p>
      </details>
    </template>
  </div>
</template>
