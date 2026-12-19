<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { assessmentApi } from '@/api'
import type { Assessment, AssessmentSummary } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import RiskBadge from '@/components/RiskBadge.vue'
import { useToastStore } from '@/stores/toast'
import { parseChatSegments } from '@/utils/chatFormat'

const toast = useToastStore()
const current = ref<Assessment | null>(null)
const history = ref<AssessmentSummary[]>([])
const historyTotal = ref(0)
const historyPage = ref(1)
const historyLoading = ref(false)
const loading = ref(true)
const running = ref(false)

const dimensionNames: Record<string, string> = {
  cardiovascular: '心血管健康',
  metabolic: '代谢健康',
  sleep: '睡眠与疲劳',
  mental: '心理健康',
  lifestyle: '生活方式',
}

const levelHint = computed(() => {
  if (!current.value) return ''
  if (current.value.urgency === '需尽快就医') return '本次评估存在需要尽快就医的提示，请优先处理报告中标注的维度'
  return '风险等级是平台内部提示分层，不是疾病诊断分级'
})

const isViewingHistory = computed(() => Boolean(current.value && history.value[0] && current.value.id !== history.value[0].id))

function formatTime(iso: string) {
  return new Date(iso).toLocaleString('zh-CN')
}

function visibleLimitations(item: Assessment['dimensions'][number]) {
  const lines = item.limitations || []
  if (!item.missing_data?.length) return lines
  // 缺失数据区块已单独列出字段，过滤评估局限里重复报「缺少…」的提示
  return lines.filter((line) => !(line.includes('缺少') && item.missing_data.some((field) => line.includes(field))))
}

function scrollToDimension(dimension: string) {
  const el = document.getElementById(`dim-${dimension}`)
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

async function load() {
  loading.value = true
  try {
    const [latest, list] = await Promise.all([assessmentApi.latest(), assessmentApi.list(1, 10)])
    current.value = latest
    history.value = list.items
    historyTotal.value = list.total
    historyPage.value = 1
  } catch (error) {
    // 没有 catch 时首屏读失败会掉进「还没有可用的评估」空状态，
    // 用户以为自己没做过评估，其实是这次没读出来
    toast.error(error instanceof Error ? error.message : '读取评估失败')
  } finally {
    loading.value = false
  }
}

async function loadMoreHistory() {
  historyLoading.value = true
  try {
    const next = await assessmentApi.list(historyPage.value + 1, 10)
    history.value = [...history.value, ...next.items]
    historyTotal.value = next.total
    historyPage.value = next.page
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '读取更多评估失败')
  } finally {
    historyLoading.value = false
  }
}

async function backToLatest() {
  try {
    current.value = await assessmentApi.latest()
    toast.success('已回到最近一次评估')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '读取最近评估失败')
  }
}

async function runAssessment() {
  running.value = true
  try {
    current.value = await assessmentApi.create()
    toast.success('评估已生成，报告已同步生成')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '评估失败')
  } finally {
    running.value = false
  }
}

async function openHistory(id: string) {
  try {
    current.value = await assessmentApi.detail(id)
  } catch (error) {
    // 历史评估可能已被清理，点开失败要给个提示，不能静默没有任何反应
    toast.error(error instanceof Error ? error.message : '读取这份评估失败')
  }
}

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-5">
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <h1 class="page-title">健康评估</h1>
          <p class="page-subtitle">{{ levelHint }}</p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <RouterLink to="/reports" class="btn btn-ghost">报告中心</RouterLink>
          <button class="btn btn-primary" :disabled="running" @click="runAssessment">
            {{ running ? '评估中' : '用当前档案评估' }}
          </button>
        </div>
      </div>
    </section>

    <div v-if="loading" class="glass card-pad text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</div>

    <template v-else-if="current">
      <!-- 总体评估概览与各维度速览导航 -->
      <section class="glass card-pad overview-card">
        <div class="overview-top">
          <div class="overview-metric">
            <span class="overview-label">总体风险提示</span>
            <div class="mt-1.5 flex flex-wrap items-center gap-2">
              <RiskBadge :level="current.overall_level" />
              <span v-if="current.urgency !== '非紧急'" class="chip level-mid">{{ current.urgency }}</span>
              <span v-if="isViewingHistory" class="chip">历史记录预览</span>
            </div>
          </div>
          <div class="overview-divider hidden sm:block" />
          <div class="overview-metric">
            <span class="overview-label">评估时间</span>
            <p class="mt-1.5 text-[14px] font-medium tabular-nums">{{ formatTime(current.created_at) }}</p>
          </div>
          <div class="overview-divider hidden sm:block" />
          <div class="overview-metric">
            <span class="overview-label">评估覆盖</span>
            <p class="mt-1.5 text-[14px] font-medium tabular-nums">
              {{ current.dimensions.length }} 个维度
              <span v-if="current.recommendations.length" class="font-normal" :style="{ color: 'var(--color-text-secondary)' }">
                · {{ current.recommendations.length }} 条建议
              </span>
            </p>
          </div>
        </div>
      </section>

      <!-- 各维度详细解读：排在个性化建议之前，固定等高对齐、超长内容可内部滚动 -->
      <section class="flex flex-col gap-3">
        <div class="glass card-pad flex flex-col gap-3">
          <div class="flex flex-wrap items-baseline justify-between gap-2">
            <h2 class="card-title">各维度详细解读</h2>
            <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">点击下方维度标签可快速定位</span>
          </div>
          <div v-if="current.dimensions.length" class="dim-strip" data-testid="dimension-overview-strip">
            <button
              v-for="item in current.dimensions"
              :key="item.dimension"
              type="button"
              class="dim-pill"
              @click="scrollToDimension(item.dimension)"
            >
              <span class="dim-pill-name">{{ dimensionNames[item.dimension] || item.dimension }}</span>
              <RiskBadge :level="item.level" />
            </button>
          </div>
        </div>
        <div class="grid gap-4 lg:grid-cols-2">
          <article
            v-for="item in current.dimensions"
            :id="`dim-${item.dimension}`"
            :key="item.dimension"
            class="glass card-pad dim-card"
          >
            <div class="dim-card-head">
              <h3 class="text-[15px] font-semibold tracking-tight">{{ dimensionNames[item.dimension] || item.dimension }}</h3>
              <RiskBadge :level="item.level" />
            </div>

            <div class="dim-explanation">
              <p class="dim-explanation-text">
                <template v-if="item.explanation">
                  <template v-for="(seg, segIndex) in parseChatSegments(item.explanation)" :key="segIndex">
                    <strong v-if="seg.bold" class="font-semibold">{{ seg.text }}</strong>
                    <template v-else>{{ seg.text }}</template>
                  </template>
                </template>
                <template v-else>暂无该维度的文字说明。</template>
              </p>
            </div>

            <div class="dim-body">
              <div v-if="item.risk_factors.length" class="dim-block">
                <p class="dim-block-title">命中依据</p>
                <ul class="factor-list">
                  <li v-for="factor in item.risk_factors" :key="factor.rule_id" class="factor-row">
                    <span class="factor-msg">{{ factor.message }}</span>
                    <span v-if="factor.value !== null && factor.value !== undefined" class="factor-val tabular-nums">
                      {{ factor.value }}{{ factor.unit ? ` ${factor.unit}` : '' }}
                    </span>
                  </li>
                </ul>
              </div>

              <div v-if="item.missing_data.length" class="dim-block">
                <p class="dim-block-title">缺失数据</p>
                <div class="mt-1.5 flex flex-wrap gap-1.5">
                  <span v-for="field in item.missing_data" :key="field" class="missing-tag">{{ field }}</span>
                </div>
              </div>

              <div v-if="visibleLimitations(item).length || item.evidence_sources.length" class="dim-meta">
                <div v-if="visibleLimitations(item).length" class="dim-meta-group">
                  <p class="dim-block-title">评估局限</p>
                  <ul class="dim-meta-list">
                    <li v-for="line in visibleLimitations(item)" :key="line">{{ line }}</li>
                  </ul>
                </div>

                <div v-if="item.evidence_sources.length" class="dim-meta-group">
                  <p class="dim-block-title">医学依据</p>
                  <ul class="dim-meta-list">
                    <li v-for="(source, index) in item.evidence_sources" :key="source.source_id || index">
                      {{ source.title }}<span v-if="source.version">（{{ source.version }}）</span>
                      <span v-if="source.page" :style="{ color: 'var(--color-text-tertiary)' }"> 第 {{ source.page }} 页</span>
                    </li>
                  </ul>
                </div>
              </div>
            </div>
          </article>
        </div>
      </section>

      <!-- 个性化建议：排在各维度评估之后 -->
      <section v-if="current.recommendations.length" class="glass card-pad">
        <div class="card-head">
          <div>
            <h2 class="card-title">个性化建议</h2>
            <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              结合本次各维度评估结果整理的日常行动要点
            </p>
          </div>
          <span class="chip">{{ current.recommendations.length }} 项</span>
        </div>
        <div class="grid gap-3.5 md:grid-cols-2 xl:grid-cols-3">
          <div v-for="item in current.recommendations" :key="item.id" class="rec-card">
            <div class="flex items-start justify-between gap-2">
              <h3 class="text-[14px] font-semibold leading-snug">{{ item.title }}</h3>
              <span class="chip shrink-0">{{ item.category }}</span>
            </div>
            <ul class="rec-actions">
              <li v-for="(action, idx) in item.action_items" :key="action" class="rec-action-item">
                <span class="rec-index">{{ idx + 1 }}</span>
                <span>{{ action }}</span>
              </li>
            </ul>
            <p v-if="item.requires_professional_consultation" class="rec-consult">
              该维度建议尽快由专业人员评估
            </p>
          </div>
        </div>
      </section>

      <!-- 历史评估记录 -->
      <section class="glass card-pad">
        <div class="card-head">
          <div>
            <h2 class="card-title">历史评估</h2>
            <p class="mt-0.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              点击任意记录可回看当时的评估快照
            </p>
          </div>
          <div class="flex items-center gap-2">
            <span class="text-[11px] tabular-nums" :style="{ color: 'var(--color-text-tertiary)' }">{{ history.length }} / {{ historyTotal }}</span>
            <button v-if="isViewingHistory" class="btn btn-ghost !px-3 !py-1 text-[11px]" @click="backToLatest">
              回到最新
            </button>
          </div>
        </div>
        <ul class="grid gap-2 sm:grid-cols-2">
          <li
            v-for="item in history"
            :key="item.id"
            class="history-row cursor-pointer"
            :class="{ 'is-current': current?.id === item.id }"
            @click="openHistory(item.id)"
          >
            <span class="flex min-w-0 items-center gap-2">
              <span class="truncate text-[12.5px] font-medium tabular-nums">{{ formatTime(item.created_at) }}</span>
              <span v-if="current?.id === item.id" class="chip chip-active shrink-0">当前查看</span>
            </span>
            <span class="flex shrink-0 items-center gap-2">
              <RiskBadge :level="item.overall_level" />
            </span>
          </li>
        </ul>
        <button
          v-if="history.length < historyTotal"
          class="btn btn-ghost mt-3 self-start !px-3 !py-1 text-[11px]"
          :disabled="historyLoading"
          @click="loadMoreHistory"
        >
          {{ historyLoading ? '读取中' : `加载更多（还有 ${historyTotal - history.length} 条）` }}
        </button>
      </section>
    </template>

    <section v-else class="glass card-pad">
      <EmptyState
        title="还没有可用的评估"
        description="先在智能助手里完成一次信息采集，或补齐档案后点击右上角评估"
        action="去智能助手"
        @action="$router.push('/chat')"
      />
    </section>
  </div>
</template>

<style scoped>
.overview-card {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.overview-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px 24px;
}

.overview-metric {
  min-width: 120px;
}

.overview-label {
  display: block;
  font-size: 11px;
  color: var(--color-text-tertiary);
}

.overview-divider {
  width: 1px;
  height: 36px;
  background: var(--color-border);
}

.dim-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 14px;
  border-top: 1px solid var(--color-border);
}

.dim-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px 6px 12px;
  border-radius: 999px;
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
  font-size: 12px;
  color: var(--color-text-primary);
  transition:
    border-color 140ms ease,
    background-color 140ms ease,
    transform 140ms ease;
}

.dim-pill:hover {
  border-color: color-mix(in srgb, var(--color-primary) 42%, var(--color-border));
  background: color-mix(in srgb, var(--color-primary) 6%, var(--color-bg-secondary));
  transform: translateY(-1px);
}

.dim-pill-name {
  font-weight: 500;
}

.rec-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 220px;
  padding: 14px 16px;
  border-radius: 14px;
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
}

.rec-actions {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  flex-direction: column;
  gap: 8px;
  scrollbar-width: none;
  -ms-overflow-style: none;
}

.rec-actions::-webkit-scrollbar,
.dim-explanation::-webkit-scrollbar,
.dim-body::-webkit-scrollbar {
  display: none;
}

.rec-action-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--color-text-secondary);
}

.rec-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  margin-top: 2px;
  flex-shrink: 0;
  border-radius: 999px;
  background: color-mix(in srgb, var(--color-primary) 12%, transparent);
  color: var(--color-primary);
  font-size: 11px;
  font-weight: 600;
}

.rec-consult {
  margin: auto 0 0;
  padding: 7px 10px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--color-warning) 12%, transparent);
  color: var(--color-warning);
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.5;
}

.dim-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 330px;
  scroll-margin-top: 20px;
}

.dim-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-shrink: 0;
}

.dim-explanation {
  display: flex;
  flex-direction: column;
  height: 116px;
  flex-shrink: 0;
  overflow-y: auto;
  margin: 0;
  padding: 6px 4px;
  background: transparent;
  scrollbar-width: none;
  -ms-overflow-style: none;
}

.dim-explanation-text {
  margin: auto 0;
  text-align: left;
  text-indent: 2em;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.8;
  color: var(--color-text-primary);
}

.dim-body {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
  gap: 12px;
  overflow-y: auto;
  scrollbar-width: none;
  -ms-overflow-style: none;
}

.dim-block-title {
  margin: 0;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: var(--color-text-tertiary);
}

.factor-list {
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.factor-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--color-bg-secondary);
  font-size: 12.5px;
  line-height: 1.5;
}

.factor-msg {
  color: var(--color-text-primary);
}

.factor-val {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--color-card-surface);
  border: 1px solid var(--color-border);
  font-size: 11.5px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.missing-tag {
  display: inline-flex;
  align-items: center;
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px dashed var(--color-border);
  background: var(--color-bg-secondary);
  font-size: 11.5px;
  color: var(--color-text-secondary);
}

.dim-meta {
  margin-top: auto;
  padding-top: 12px;
  border-top: 1px solid var(--color-border);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dim-meta-list {
  margin: 4px 0 0;
  padding-left: 16px;
  font-size: 12px;
  line-height: 1.65;
  color: var(--color-text-secondary);
  list-style-type: disc;
}

.dim-meta-list li + li {
  margin-top: 2px;
}

.history-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
  transition:
    border-color 140ms ease,
    background-color 140ms ease;
}

.history-row:hover {
  border-color: color-mix(in srgb, var(--color-primary) 35%, var(--color-border));
}

.history-row.is-current {
  border-color: color-mix(in srgb, var(--color-primary) 50%, var(--color-border));
  background: color-mix(in srgb, var(--color-primary) 7%, var(--color-bg-secondary));
}
</style>
