import { describe, expect, it } from 'vitest'

import { applyNodeProgress, createInitialTrace, finalizeTrace, uniqueAgentCount } from '@/utils/agentTrace'

describe('agentTrace 状态机（8 规范智能体合并版）', () => {
  it('发送新消息时初始化安全与急症智能体运行态', () => {
    const steps = createInitialTrace('send')
    expect(steps).toHaveLength(1)
    expect(steps[0].node).toBe('safety')
    expect(steps[0].agent).toBe('安全与急症智能体')
    expect(steps[0].status).toBe('running')
    expect(steps[0].inferred).toBe(true)
  })

  it('连续同智能体子节点合并为单条步骤，病史核对与数据校验均归属信息采集智能体', () => {
    let steps = createInitialTrace('send')
    steps = applyNodeProgress(steps, { node: 'safety' })
    steps = applyNodeProgress(steps, { node: 'supervisor' })
    steps = applyNodeProgress(steps, { node: 'dispatcher' })
    steps = applyNodeProgress(steps, { node: 'collect' })
    steps = applyNodeProgress(steps, { node: 'review_history' })
    steps = applyNodeProgress(steps, { node: 'validate' })
    steps = applyNodeProgress(steps, { node: 'consult' })
    const done = finalizeTrace(steps)

    expect(done.map((s) => s.agent)).toEqual([
      '安全与急症智能体',
      '总调度智能体',
      '信息采集智能体',
      '健康咨询与干预智能体',
    ])
    expect(done[1].action).toContain('意图识别与路由')
    expect(done[1].action).toContain('执行步骤编排')
    expect(done[2].action).toContain('健康信息采集')
    expect(done[2].action).toContain('档案与病史条目确认')
    expect(done[2].action).toContain('健康数据校验')
    expect(done.every((s) => !s.action.startsWith('正在'))).toBe(true)
    expect(uniqueAgentCount(done)).toBe(4)
  })

  it('确认卡恢复时续接同一轮前置步骤，便于合并为单张协作卡', () => {
    let firstHalf = createInitialTrace('send')
    firstHalf = applyNodeProgress(firstHalf, { node: 'safety' })
    firstHalf = applyNodeProgress(firstHalf, { node: 'collect' })
    const prior = finalizeTrace(firstHalf)

    let resumed = createInitialTrace('resume', '正在保存确认结果', prior)
    resumed = applyNodeProgress(resumed, { node: 'review_history' })
    resumed = applyNodeProgress(resumed, { node: 'consult' })
    const done = finalizeTrace(resumed)

    expect(done.map((s) => s.agent)).toEqual([
      '安全与急症智能体',
      '信息采集智能体',
      '健康咨询与干预智能体',
    ])
  })

  it('缺少 node 字段时用 message 兜底并转为完成态文案', () => {
    let steps = createInitialTrace('send')
    steps = applyNodeProgress(steps, { message: '正在评估风险' })
    expect(steps).toHaveLength(1)
    expect(steps[0].action).toBe('已完成评估风险')
    expect(steps[0].status).toBe('completed')
  })

  it('任务结束时剔除未实际完成的预测占位行', () => {
    let steps = createInitialTrace('send')
    steps = applyNodeProgress(steps, { node: 'safety' })
    steps = applyNodeProgress(steps, { node: 'supervisor' })
    const done = finalizeTrace(steps)
    expect(done.map((s) => [s.agent, s.status])).toEqual([
      ['安全与急症智能体', 'completed'],
      ['总调度智能体', 'completed'],
    ])
  })
})
