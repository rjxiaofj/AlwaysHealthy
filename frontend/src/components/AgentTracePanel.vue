<script setup lang="ts">
import { computed } from 'vue'

import AppIcon from '@/components/AppIcon.vue'
import { type AgentTraceStep, uniqueAgentCount } from '@/utils/agentTrace'

const props = defineProps<{
  steps: AgentTraceStep[]
  active: boolean
  expanded: boolean
  failed?: boolean
  stopped?: boolean
  errorMessage?: string
  title?: string
  hint?: string
}>()

const emit = defineEmits<{
  toggle: []
}>()

const currentRunning = computed(() => props.steps.find((item) => item.status === 'running') || null)
const completedSteps = computed(() => props.steps.filter((item) => item.status === 'completed'))
const agentCount = computed(() => uniqueAgentCount(props.steps))

const headerTitle = computed(() => {
  if (props.active) {
    if (currentRunning.value) {
      return `${currentRunning.value.agent} · ${currentRunning.value.action}`
    }
    return props.title || '智能体协作处理中'
  }
  if (props.stopped) {
    return '已手动停止'
  }
  if (props.failed) {
    return props.errorMessage ? `智能体执行中断 · ${props.errorMessage}` : '智能体执行失败，请稍后重试'
  }
  const stepCount = completedSteps.value.length
  const count = agentCount.value || stepCount
  if (stepCount > 0) {
    return `已完成智能体协作 · 共 ${stepCount} 步（${count} 个智能体参与）`
  }
  return '已完成智能体协作'
})

const headerSub = computed(() => {
  if (!props.active) return ''
  return props.hint || `共 ${props.steps.length} 步`
})
</script>

<template>
  <div
    class="agent-trace"
    :class="{ 'is-active': active, 'is-collapsed': !expanded, 'is-failed': !active && failed && !stopped }"
    :role="active ? 'status' : failed && !stopped ? 'alert' : undefined"
    :aria-live="active ? 'polite' : undefined"
    :aria-label="active ? headerTitle : undefined"
    data-testid="agent-trace-panel"
  >
    <button
      class="trace-head"
      type="button"
      :aria-expanded="expanded"
      data-testid="agent-trace-toggle"
      @click="emit('toggle')"
    >
      <span v-if="active" class="trace-spinner" aria-hidden="true" data-testid="agent-trace-spinner" />
      <span v-else-if="failed && !stopped" class="trace-fail-badge" aria-hidden="true" data-testid="agent-trace-fail-badge">!</span>
      <span v-else class="trace-done-badge" aria-hidden="true">
        <AppIcon name="check" :size="11" />
      </span>

      <span class="trace-head-main">
        <span class="trace-head-title">{{ headerTitle }}</span>
        <span v-if="headerSub" class="trace-head-sub">{{ headerSub }}</span>
      </span>

      <span class="trace-head-toggle">
        <span>{{ expanded ? '收起' : '展开' }}</span>
        <AppIcon name="chevron-right" :size="14" :class="expanded ? 'rotate-90 transition-transform' : 'transition-transform'" />
      </span>
    </button>

    <transition name="trace-collapse">
      <div v-if="expanded" class="trace-body" data-testid="agent-trace-list">
        <ol class="trace-steps">
          <li
            v-for="(step, idx) in steps"
            :key="step.id"
            class="trace-step"
            :class="{
              'is-running': active && step.status === 'running',
              'is-done': step.status === 'completed' || !active,
            }"
            data-testid="agent-trace-step"
          >
            <div class="trace-rail" aria-hidden="true">
              <span
                v-if="active && step.status === 'running'"
                class="trace-step-spinner"
                data-testid="agent-trace-step-spinner"
              />
              <span v-else class="trace-step-check">
                <AppIcon name="check" :size="10" />
              </span>
              <span v-if="idx < steps.length - 1" class="trace-rail-line" />
            </div>

            <div class="trace-step-content">
              <div class="trace-step-meta">
                <span class="trace-step-index">第 {{ idx + 1 }} 步</span>
                <span class="trace-step-agent">{{ step.agent }}</span>
              </div>
              <p class="trace-step-action">{{ step.action }}</p>
            </div>
          </li>
        </ol>
      </div>
    </transition>
  </div>
</template>

<style scoped>
.agent-trace {
  border-radius: 14px;
  border: 1px solid var(--color-card-border);
  background: var(--color-card-surface);
  box-shadow: 0 1px 2px var(--color-shadow);
  overflow: hidden;
  transition:
    border-color 180ms ease,
    background-color 180ms ease;
}

.agent-trace.is-active {
  border-color: color-mix(in srgb, var(--color-primary) 28%, var(--color-card-border));
}

.agent-trace.is-collapsed {
  background: var(--color-bg-secondary);
  box-shadow: none;
}

.agent-trace.is-failed {
  border-color: color-mix(in srgb, var(--color-danger) 40%, var(--color-card-border));
}

.trace-fail-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border-radius: 999px;
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 700;
  background: color-mix(in srgb, var(--color-danger) 15%, transparent);
  color: var(--color-danger);
}

.trace-head {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 9px;
  padding: 9px 13px;
  text-align: left;
  background: transparent;
  border: 0;
  cursor: pointer;
  color: var(--color-text-primary);
}

.trace-head:hover {
  background: color-mix(in srgb, var(--color-primary) 4%, transparent);
}

/* 任务执行中的小圆圈旋转加载动画，仅在 active 态渲染 */
.trace-spinner {
  width: 14px;
  height: 14px;
  border-radius: 999px;
  flex-shrink: 0;
  border: 2px solid color-mix(in srgb, var(--color-primary) 20%, transparent);
  border-top-color: var(--color-primary);
  animation: trace-spin 0.8s linear infinite;
}

.trace-done-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border-radius: 999px;
  flex-shrink: 0;
  background: color-mix(in srgb, var(--color-success) 15%, transparent);
  color: var(--color-success);
}

.trace-head-main {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 1px;
}

.trace-head-title {
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.trace-head-sub {
  font-size: 11px;
  color: var(--color-text-tertiary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.trace-head-toggle {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex-shrink: 0;
  font-size: 11px;
  color: var(--color-text-tertiary);
}

.trace-body {
  border-top: 1px solid var(--color-border);
  padding: 10px 13px 11px;
}

.trace-steps {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
}

.trace-step {
  display: flex;
  align-items: stretch;
  gap: 10px;
  animation: trace-step-in 200ms ease-out both;
}

.trace-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 16px;
  flex-shrink: 0;
  padding-top: 2px;
}

.trace-step-spinner {
  width: 13px;
  height: 13px;
  border-radius: 999px;
  flex-shrink: 0;
  border: 2px solid color-mix(in srgb, var(--color-primary) 22%, transparent);
  border-top-color: var(--color-primary);
  animation: trace-spin 0.75s linear infinite;
}

.trace-step-check {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  height: 14px;
  border-radius: 999px;
  flex-shrink: 0;
  background: color-mix(in srgb, var(--color-success) 16%, transparent);
  color: var(--color-success);
}

.trace-rail-line {
  width: 1.5px;
  flex: 1;
  min-height: 14px;
  margin: 3px 0;
  background: var(--color-border);
}

.trace-step-content {
  min-width: 0;
  flex: 1;
  padding-bottom: 10px;
}

.trace-step:last-child .trace-step-content {
  padding-bottom: 0;
}

.trace-step-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.trace-step-index {
  font-size: 10px;
  font-weight: 500;
  color: var(--color-text-tertiary);
}

.trace-step-agent {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
  background: var(--color-bg-secondary);
  color: var(--color-text-primary);
}

.trace-step.is-running .trace-step-agent {
  background: color-mix(in srgb, var(--color-primary) 10%, var(--color-bg-secondary));
  color: var(--color-primary);
}

.trace-step-action {
  margin: 3px 0 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--color-text-secondary);
}

.trace-step.is-running .trace-step-action {
  color: var(--color-text-primary);
}

.trace-collapse-enter-active,
.trace-collapse-leave-active {
  transition:
    opacity 180ms ease,
    transform 180ms ease;
}

.trace-collapse-enter-from,
.trace-collapse-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

@keyframes trace-spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes trace-step-in {
  from {
    opacity: 0;
    transform: translateY(4px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@media (prefers-reduced-motion: reduce) {
  .trace-spinner,
  .trace-step-spinner,
  .trace-step {
    animation: none;
  }
}
</style>
