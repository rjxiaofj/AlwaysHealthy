export interface AgentTraceStep {
  id: string
  node: string
  agent: string
  action: string
  status: 'running' | 'completed'
  /** 仅用于展示当前正在等待的下一步，流结束时若未真正完成则剔除 */
  inferred?: boolean
}

interface NodeAgentMeta {
  agent: string
  runningText: string
  doneText: string
}

/**
 * 与管理端 AGENT_CATALOG 严格对齐的 8 个规范智能体映射：
 * - 总调度智能体（supervisor / dispatcher / read_batch / synthesizer / chat）
 * - 安全与急症智能体（safety / emergency / final_check）
 * - 信息采集智能体（collect / review_history / validate / review_profile）
 * - 风险评估智能体（assess）
 * - 健康咨询与干预智能体（consult / intervene）
 * - 计划管理智能体（plan / plan_create / validate_plan / review_plan / adjust / finish_plan）
 * - 打卡与追踪智能体（track）
 * - 报告汇总智能体（report / report_query）
 */
const NODE_AGENT_META: Record<string, NodeAgentMeta> = {
  safety: {
    agent: '安全与急症智能体',
    runningText: '正在进行高危症状与安全检查',
    doneText: '已完成安全检查',
  },
  emergency: {
    agent: '安全与急症智能体',
    runningText: '正在生成紧急就医指引',
    doneText: '已输出紧急安全提示',
  },
  final_check: {
    agent: '安全与急症智能体',
    runningText: '正在进行输出前安全复核',
    doneText: '已完成输出前安全复核',
  },
  supervisor: {
    agent: '总调度智能体',
    runningText: '正在识别你的提问意图并分派任务',
    doneText: '已完成意图识别与路由',
  },
  dispatcher: {
    agent: '总调度智能体',
    runningText: '正在编排并调度执行步骤',
    doneText: '已完成执行步骤编排',
  },
  read_batch: {
    agent: '总调度智能体',
    runningText: '正在并行调度查询与资料检索',
    doneText: '已完成并行查询与检索',
  },
  synthesizer: {
    agent: '总调度智能体',
    runningText: '正在综合各智能体结果整理回复',
    doneText: '已完成回复汇总整理',
  },
  chat: {
    agent: '总调度智能体',
    runningText: '正在组织日常对话回复',
    doneText: '已完成对话回复',
  },
  collect: {
    agent: '信息采集智能体',
    runningText: '正在提取与整理健康信息',
    doneText: '已完成健康信息采集',
  },
  review_history: {
    agent: '信息采集智能体',
    runningText: '正在确认档案与病史条目',
    doneText: '已完成档案与病史条目确认',
  },
  validate: {
    agent: '信息采集智能体',
    runningText: '正在校验健康档案与指标完整性',
    doneText: '已完成健康数据校验',
  },
  review_profile: {
    agent: '信息采集智能体',
    runningText: '正在整理待确认的档案摘要',
    doneText: '已完成档案确认',
  },
  assess: {
    agent: '风险评估智能体',
    runningText: '正在结合规则引擎评估健康风险',
    doneText: '已完成健康风险评估',
  },
  consult: {
    agent: '健康咨询与干预智能体',
    runningText: '正在检索健康资料并组织解答',
    doneText: '已完成知识检索与解答',
  },
  intervene: {
    agent: '健康咨询与干预智能体',
    runningText: '正在检索知识库并生成个性化建议',
    doneText: '已生成个性化健康建议',
  },
  plan: {
    agent: '计划管理智能体',
    runningText: '正在制定健康管理计划与每日任务',
    doneText: '已生成健康管理计划',
  },
  plan_create: {
    agent: '计划管理智能体',
    runningText: '正在规划周期与计划草稿',
    doneText: '已生成计划草稿',
  },
  validate_plan: {
    agent: '计划管理智能体',
    runningText: '正在校验计划安全性与可执行性',
    doneText: '已完成计划校验',
  },
  review_plan: {
    agent: '计划管理智能体',
    runningText: '正在整理待确认的计划方案',
    doneText: '已完成计划确认',
  },
  adjust: {
    agent: '计划管理智能体',
    runningText: '正在按你的意见调整计划安排',
    doneText: '已完成计划调整',
  },
  finish_plan: {
    agent: '计划管理智能体',
    runningText: '正在同步生效计划与打卡日程',
    doneText: '已完成计划同步',
  },
  track: {
    agent: '打卡与追踪智能体',
    runningText: '正在分析执行情况与指标趋势',
    doneText: '已完成执行情况分析',
  },
  report: {
    agent: '报告汇总智能体',
    runningText: '正在生成结构化健康评估报告',
    doneText: '已生成健康评估报告',
  },
  report_query: {
    agent: '报告汇总智能体',
    runningText: '正在查询历史评估记录',
    doneText: '已完成历史评估查询',
  },
}

/**
 * 后端 stream_mode="updates" 在节点完成后推送 node_progress。
 * 收到某节点完成时，顺带把最可能正在跑的下一节点标为 running，
 * 让用户在等待 LLM 的几秒内始终看得到小圆圈在当前步骤转动。
 */
const NEXT_NODE_HINT: Record<string, string | null> = {
  safety: 'supervisor',
  supervisor: 'dispatcher',
  dispatcher: 'read_batch',
  read_batch: 'synthesizer',
  collect: 'validate',
  validate: 'assess',
  assess: 'intervene',
  intervene: 'plan',
  plan: 'validate_plan',
  plan_create: 'validate_plan',
  adjust: 'validate_plan',
  final_check: 'report',
}

function toCompletedAction(text: string): string {
  const trimmed = text.trim()
  if (!trimmed) return '已完成当前步骤'
  if (trimmed.startsWith('正在')) return `已完成${trimmed.slice(2)}`
  return trimmed
}

function mergeActionText(prevAction: string, nextAction: string): string {
  if (!prevAction) return nextAction
  if (!nextAction || prevAction.includes(nextAction)) return prevAction
  const cleanNext = nextAction.replace(/^已完成/, '').replace(/^已/, '')
  if (!cleanNext || prevAction.includes(cleanNext)) return prevAction
  return `${prevAction}、${cleanNext}`
}

function metaFor(node: string, fallbackMessage?: string): NodeAgentMeta {
  const known = NODE_AGENT_META[node]
  if (known) return known
  const label = (fallbackMessage || node || '处理中').trim()
  return {
    agent: '总调度智能体',
    runningText: label,
    doneText: toCompletedAction(label),
  }
}

export function createInitialTrace(mode: 'send' | 'resume', resumeAction?: string, priorSteps: AgentTraceStep[] = []): AgentTraceStep[] {
  if (mode === 'resume') {
    const carried = finalizeTrace(priorSteps)
    return [
      ...carried,
      {
        id: `step-resume-${carried.length}`,
        node: 'dispatcher',
        agent: '总调度智能体',
        action: resumeAction || '正在继续调度后续智能体',
        status: 'running',
        inferred: true,
      },
    ]
  }
  const safety = NODE_AGENT_META.safety
  return [
    {
      id: 'step-safety-0',
      node: 'safety',
      agent: safety.agent,
      action: safety.runningText,
      status: 'running',
      inferred: true,
    },
  ]
}

export function applyNodeProgress(
  steps: AgentTraceStep[],
  payload: { node?: unknown; message?: unknown; status?: unknown },
): AgentTraceStep[] {
  const rawNode = typeof payload.node === 'string' && payload.node.trim() ? payload.node.trim() : ''
  const rawMessage = typeof payload.message === 'string' && payload.message.trim() ? payload.message.trim() : ''
  const nodeKey = rawNode || `step-${steps.length + 1}`
  const meta = metaFor(rawNode, rawMessage)

  // 清掉之前预测的占位 running 行，避免和真实到达的节点重复
  const base = steps.filter((item) => !item.inferred)
  const doneAction =
    rawNode && NODE_AGENT_META[rawNode] ? meta.doneText : toCompletedAction(rawMessage || meta.doneText)

  // 同一智能体连续执行多个子步骤（如总调度智能体依次经过 supervisor→dispatcher→read_batch，
  // 或信息采集智能体依次经过 collect→review_history→validate）时合并到同一条步骤，避免列表冗长重复
  const last = base[base.length - 1]
  if (last && last.agent === meta.agent) {
    base[base.length - 1] = {
      ...last,
      node: nodeKey,
      action: last.status === 'running' ? doneAction : mergeActionText(last.action, doneAction),
      status: 'completed',
      inferred: false,
    }
  } else {
    base.push({
      id: `step-${nodeKey}-${base.length}`,
      node: nodeKey,
      agent: meta.agent,
      action: doneAction,
      status: 'completed',
      inferred: false,
    })
  }

  const nextNode = rawNode ? NEXT_NODE_HINT[rawNode] : null
  if (nextNode) {
    const nextMeta = metaFor(nextNode)
    base.push({
      id: `step-${nextNode}-pending-${base.length}`,
      node: nextNode,
      agent: nextMeta.agent,
      action: nextMeta.runningText,
      status: 'running',
      inferred: true,
    })
  }

  return base
}

export function finalizeTrace(steps: AgentTraceStep[]): AgentTraceStep[] {
  return steps
    .filter((item) => !item.inferred)
    .map((item) => (item.status === 'running' ? { ...item, status: 'completed' } : item))
}

export function uniqueAgentCount(steps: AgentTraceStep[]): number {
  const names = new Set(steps.filter((item) => !item.inferred).map((item) => item.agent))
  return names.size
}
