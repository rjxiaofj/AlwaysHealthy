import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useToastStore } from '@/stores/toast'
import ChatView from '@/views/ChatView.vue'

/**
 * 聊天页的渲染层守卫。流式那套（切帧、401、超时）在 api/stream.spec.ts 里验过，
 * 这里验的是「事件到了，界面有没有照着变」：token 累积、错误提示、离开页面断流。
 */

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  messages: vi.fn(),
  detail: vi.fn(),
  remove: vi.fn(),
  clear: vi.fn(),
  streamMessage: vi.fn(),
  streamMessageWithImages: vi.fn(),
  streamResume: vi.fn(),
  planDetail: vi.fn(),
  planRemoveTask: vi.fn(),
  push: vi.fn(),
}))

vi.mock('@/api', () => ({
  chatApi: {
    list: mocks.list,
    create: mocks.create,
    messages: mocks.messages,
    detail: mocks.detail,
    remove: mocks.remove,
    clear: mocks.clear,
  },
  planApi: {
    detail: mocks.planDetail,
    removeDraftTask: mocks.planRemoveTask,
  },
  authApi: { avatar: vi.fn(), me: vi.fn(), login: vi.fn(), logout: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mocks.push }),
}))

vi.mock('@/api/stream', () => ({
  streamMessage: mocks.streamMessage,
  streamMessageWithImages: mocks.streamMessageWithImages,
  streamResume: mocks.streamResume,
}))

function deferred() {
  let resolve!: () => void
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

function abortError() {
  return Object.assign(new Error('aborted'), { name: 'AbortError' })
}

async function mountChat() {
  const pinia = createPinia()
  const wrapper = mount(ChatView, { global: { plugins: [pinia] } })
  await flushPromises()
  return { wrapper, pinia }
}

async function sendMessage(wrapper: Awaited<ReturnType<typeof mountChat>>['wrapper'], text: string) {
  await wrapper.find('footer textarea').setValue(text)
  await wrapper.find('footer [data-testid="send-button"]').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  mocks.list.mockReset().mockResolvedValue([{ id: 'c1', title: '第一次对话', last_message: '', created_at: '' }])
  mocks.create.mockReset().mockResolvedValue({ id: 'c1', title: '新的健康对话', last_message: '', created_at: '' })
  mocks.messages.mockReset().mockResolvedValue([])
  mocks.detail.mockReset().mockResolvedValue({ id: 'c1', title: '第一次对话', status: 'active', runs: [], pending: null })
  mocks.remove.mockReset().mockResolvedValue({ deleted: 'c1' })
  mocks.clear.mockReset().mockResolvedValue({ deleted: 0 })
  mocks.streamMessage.mockReset()
  mocks.streamMessageWithImages.mockReset()
  mocks.streamResume.mockReset()
  mocks.planDetail.mockReset()
  mocks.planRemoveTask.mockReset()
  mocks.push.mockReset()
  // happy-dom 没有实现元素滚动，组件里会调 scrollTo
  Element.prototype.scrollTo = (() => undefined) as never
  // happy-dom 没实现 createObjectURL/revokeObjectURL，图片预览会用到
  if (!URL.createObjectURL) {
    URL.createObjectURL = vi.fn(() => 'blob:mock')
    URL.revokeObjectURL = vi.fn()
  }
  // happy-dom 也没实现 window.confirm，删除确认会调它
  window.confirm = vi.fn(() => false)
})

describe('聊天页渲染', () => {
  it('会话列表可以收起再展开', async () => {
    const { wrapper } = await mountChat()
    const aside = wrapper.find('aside')

    // 折叠用宽度过渡（is-collapsed），不是 v-show 直接 display:none，
    // 这样收起时聊天区宽度平滑补齐，布局不跳动
    expect(aside.classes()).not.toContain('is-collapsed')
    await wrapper.find('button[aria-label="收起会话列表"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(aside.classes()).toContain('is-collapsed')

    await wrapper.find('button[aria-label="展开会话列表"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(aside.classes()).not.toContain('is-collapsed')
  })

  it('助手消息显示 AI 头像，用户消息显示个人头像', async () => {
    mocks.messages.mockResolvedValue([
      { id: 'm1', role: 'assistant', content: '你好，我是健康助手', message_type: 'text', meta: {}, created_at: '' },
      { id: 'm2', role: 'user', content: '我最近睡不好', message_type: 'text', meta: {}, created_at: '' },
    ])
    const { wrapper } = await mountChat()

    expect(wrapper.findAll('[data-testid="app-logo"]').length).toBeGreaterThan(0)
    expect(wrapper.findAll('[data-testid="user-avatar"]').length).toBeGreaterThan(0)
  })

  it('等待首个 token 时显示思考动画', async () => {
    const gate = deferred()
    mocks.streamMessage.mockImplementation(async () => {
      await gate.promise
    })
    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我最近睡不好')

    expect(wrapper.find('[role="status"]').exists()).toBe(true)
    gate.resolve()
    await flushPromises()
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
  })

  it('发送后先把用户这句话放上屏，token 到达时逐字追加', async () => {
    const gate = deferred()
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      onEvent('token', { content: '你' })
      onEvent('token', { content: '好' })
      await gate.promise
    })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我最近睡不好')

    expect(wrapper.text()).toContain('我最近睡不好')
    expect(wrapper.text()).toContain('你好')

    gate.resolve()
    await flushPromises()
  })

  it('run_error 事件弹出后端给的提示，不是空白失败', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      onEvent('run_error', { code: 'WORKFLOW_TIMEOUT', message: '这次分析没有在预期时间内完成，请稍后重试' })
    })

    const { wrapper, pinia } = await mountChat()
    await sendMessage(wrapper, '帮我看看体检报告')

    const toasts = useToastStore(pinia).items
    expect(toasts.some((item) => item.text.includes('没有在预期时间内完成'))).toBe(true)
    expect(toasts.every((item) => item.tone === 'error')).toBe(true)
  })

  it('节点进度显示在标题栏，流结束后清掉', async () => {
    const gate = deferred()
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      onEvent('node_progress', { message: '正在评估风险' })
      await gate.promise
    })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我最近头晕')

    expect(wrapper.text()).toContain('正在评估风险')

    gate.resolve()
    await flushPromises()
    expect(wrapper.text()).not.toContain('正在评估风险')
  })

  it('离开页面时把在跑的流掐掉', async () => {
    const gate = deferred()
    let captured: AbortSignal | undefined
    mocks.streamMessage.mockImplementation(
      async (_id: string, _content: string, _onEvent: unknown, signal?: AbortSignal) => {
        captured = signal
        await gate.promise
      },
    )

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我最近心率有点快')

    expect(captured?.aborted).toBe(false)
    wrapper.unmount()
    expect(captured?.aborted).toBe(true)

    gate.resolve()
  })

  it('用户自己取消时不弹错误提示', async () => {
    mocks.streamMessage.mockRejectedValue(abortError())

    const { wrapper, pinia } = await mountChat()
    await sendMessage(wrapper, '随便问问')

    expect(useToastStore(pinia).items).toHaveLength(0)
  })

  it('普通失败仍然要给提示', async () => {
    mocks.streamMessage.mockRejectedValue(new Error('请求失败 502'))

    const { wrapper, pinia } = await mountChat()
    await sendMessage(wrapper, '随便问问')

    expect(useToastStore(pinia).items.map((item) => item.text)).toContain('请求失败 502')
  })

  it('只选图片不写字也能发送，并走带图片的接口', async () => {
    mocks.streamMessageWithImages.mockResolvedValue(undefined)
    const { wrapper } = await mountChat()

    // 用户「点击图片按钮 → 选中一张图」：直接往隐藏 input 里塞一个 File 再触发 change
    const file = new File([new Uint8Array([1, 2, 3])], 'photo.png', { type: 'image/png' })
    const input = wrapper.find('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()

    // 输入框为空、仅有图片，发送按钮也应可用
    const sendBtn = wrapper.find('footer [data-testid="send-button"]')
    expect((sendBtn.element as HTMLButtonElement).disabled).toBe(false)
    await sendBtn.trigger('click')
    await flushPromises()

    expect(mocks.streamMessageWithImages).toHaveBeenCalledTimes(1)
    const args = mocks.streamMessageWithImages.mock.calls[0]
    expect(args[0]).toBe('c1')
    expect(args[1]).toBe('')
    expect(args[2]).toHaveLength(1)
  })

  it('非图片文件被拒，不进入待发送列表', async () => {
    const { wrapper, pinia } = await mountChat()
    const file = new File([new Uint8Array([1])], 'note.txt', { type: 'text/plain' })
    const input = wrapper.find('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()

    // 没有预览缩略图（待发送区是空的），且给了提示
    expect(wrapper.find('img[alt="待发送图片"]').exists()).toBe(false)
    expect(useToastStore(pinia).items.some((item) => item.text.includes('图片'))).toBe(true)
  })
})

describe('确认卡片', () => {
  function triggerConfirmation(onEvent: (event: string, data: Record<string, unknown>) => void) {
    onEvent('confirmation_required', {
      run_id: 'r1',
      approval_type: 'profile',
      message: '请确认以下信息是否正确',
      summary: { 年龄: '39', 身高: '175' },
      plan_id: null,
      plan_version_id: null,
    })
  }

  it('confirmation_required 事件弹出确认卡片，带摘要', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      triggerConfirmation(onEvent)
    })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我 39 岁，身高 175')

    expect(wrapper.text()).toContain('请确认以下信息是否正确')
    expect(wrapper.text()).toContain('年龄')
  })

  it('approve 调用 streamResume 并清掉确认卡片', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      triggerConfirmation(onEvent)
    })
    mocks.streamResume.mockResolvedValue(undefined)

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我 39 岁')

    await wrapper.findAll('button').find((b) => b.text().includes('信息正确'))!.trigger('click')
    await flushPromises()

    expect(mocks.streamResume).toHaveBeenCalledTimes(1)
    const args = mocks.streamResume.mock.calls[0]
    expect(args[0]).toBe('r1')
    expect(args[1].decision).toBe('approve')
    expect(args[1].approval_type).toBe('profile')
    // 确认卡片消失：message 文案不再出现（外层 section 也是 glass-strong，不能按类名找）
    expect(wrapper.text()).not.toContain('请确认以下信息是否正确')
  })

  it('reject 调用 streamResume 并清掉确认卡片', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      triggerConfirmation(onEvent)
    })
    mocks.streamResume.mockResolvedValue(undefined)

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我 39 岁')

    await wrapper.findAll('button').find((b) => b.text().trim() === '放弃')!.trigger('click')
    await flushPromises()

    const args = mocks.streamResume.mock.calls[0]
    expect(args[1].decision).toBe('reject')
    expect(wrapper.text()).not.toContain('请确认以下信息是否正确')
  })

  it('待确认时又发新消息，旧确认卡片作废', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      triggerConfirmation(onEvent)
    })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我 39 岁，身高 175')
    expect(wrapper.text()).toContain('请确认以下信息是否正确')

    // 新一轮没有再弹确认：卡片不该留在页面上让人点一个已经 cancelled 的 run
    mocks.streamMessage.mockImplementation(async () => {})
    await sendMessage(wrapper, '再问一句')
    expect(wrapper.text()).not.toContain('请确认以下信息是否正确')
  })

  it('恢复被拒时清掉过期卡片（modify 分支自己不会清）', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      triggerConfirmation(onEvent)
    })
    mocks.streamResume.mockImplementation(async (_id: string, _payload: unknown, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      onEvent('run_error', { code: 'RUN_NOT_RESUMABLE', message: '这次确认已经过期' })
    })

    const { wrapper, pinia } = await mountChat()
    await sendMessage(wrapper, '我 39 岁')

    await wrapper.findAll('button').find((b) => b.text().includes('需要补充'))!.trigger('click')
    await flushPromises()
    await wrapper.find('textarea[placeholder^="说明需要调整的地方"]').setValue('身高其实 178')
    // 展开后主按钮换成「确认修改」，不再有「信息正确，继续」
    await wrapper.findAll('button').find((b) => b.text() === '确认修改')!.trigger('click')
    await flushPromises()

    expect(useToastStore(pinia).items.some((item) => item.text.includes('过期'))).toBe(true)
    expect(wrapper.text()).not.toContain('请确认以下信息是否正确')
  })

  it('modify 没填反馈时先展开输入框，不调 streamResume；填了再提交', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      triggerConfirmation(onEvent)
    })
    mocks.streamResume.mockResolvedValue(undefined)

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我 39 岁')

    // 第一次点「需要补充」：没填反馈，只展开 textarea，不发起 resume
    await wrapper.findAll('button').find((b) => b.text().includes('需要补充'))!.trigger('click')
    await flushPromises()
    expect(mocks.streamResume).not.toHaveBeenCalled()
    const textarea = wrapper.find('textarea[placeholder^="说明需要调整的地方"]')
    expect(textarea.exists()).toBe(true)

    // 展开后「确认」类按钮消失，避免反手点成直接确认
    expect(wrapper.findAll('button').some((b) => b.text().includes('信息正确'))).toBe(false)

    // 填上反馈再点「确认修改」：这次发起 modify
    await textarea.setValue('身高其实 178')
    await wrapper.findAll('button').find((b) => b.text() === '确认修改')!.trigger('click')
    await flushPromises()

    const args = mocks.streamResume.mock.calls[0]
    expect(args[1].decision).toBe('modify')
    expect(args[1].feedback).toBe('身高其实 178')
  })

  it('刷新后按会话 pending 把确认卡片画回来', async () => {
    mocks.detail.mockResolvedValue({
      id: 'c1',
      title: '第一次对话',
      status: 'active',
      runs: [],
      pending: {
        run_id: 'r1',
        status: 'waiting_user',
        meta: {
          approval_type: 'profile',
          message: '请确认以下信息是否正确',
          summary: { age: 39, sex: 'male', bmi: 28.7 },
          assessment_id: 'a1',
          plan_id: null,
          plan_version_id: null,
        },
      },
    })

    const { wrapper } = await mountChat()
    await flushPromises()

    expect(wrapper.text()).toContain('请确认以下信息是否正确')
    expect(wrapper.text()).toContain('信息正确，继续')
  })

  it('画像摘要要列出身高体重腰围，用户才能核对系统识别得对不对', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
      onEvent('confirmation_required', {
        run_id: 'r1',
        approval_type: 'profile',
        message: '请确认以下信息是否正确',
        summary: {
          age: 39,
          sex: 'male',
          height_cm: 175,
          weight_kg: 92,
          waist_cm: 100,
          bmi: 30,
          missing_fields: [],
        },
        assessment_id: null,
        plan_id: null,
        plan_version_id: null,
      })
    })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我 39 岁，体重 92 公斤')

    expect(wrapper.text()).toContain('身高 175 cm')
    expect(wrapper.text()).toContain('体重 92 kg')
    expect(wrapper.text()).toContain('腰围 100 cm')
  })

  it('发送失败把用户刚打的描述放回输入框，不让整段重打', async () => {
    mocks.streamMessage.mockRejectedValue(new Error('网络断了'))

    const { wrapper, pinia } = await mountChat()
    await sendMessage(wrapper, '我 39 岁，男，血压 150/95')

    const textarea = wrapper.find('footer textarea')
    expect((textarea.element as HTMLTextAreaElement).value).toBe('我 39 岁，男，血压 150/95')
    expect(useToastStore(pinia).items.map((item) => item.text)).toContain('网络断了')
  })
})

describe('会话管理', () => {
  it('新建对话清空上一轮残留的待发图片', async () => {
    const { wrapper } = await mountChat()

    // 先选一张图，让待发送区出现缩略图
    const file = new File([new Uint8Array([1, 2, 3])], 'photo.png', { type: 'image/png' })
    const input = wrapper.find('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(wrapper.find('img[alt="待发送图片"]').exists()).toBe(true)

    // 新建对话：残留图片与草稿都要清掉，否则会飘到新对话的发送窗口
    mocks.create.mockResolvedValue({ id: 'c2', title: '新的健康对话', last_message: '', created_at: '' })
    await wrapper.find('aside button.btn-primary').trigger('click')
    await flushPromises()

    expect(wrapper.find('img[alt="待发送图片"]').exists()).toBe(false)
  })

  it('删除单个对话会调用 remove 并从列表移除', async () => {
    const { wrapper } = await mountChat()
    const del = wrapper.find('button[aria-label="删除对话 第一次对话"]')
    expect(del.exists()).toBe(true)

    // window.confirm 在 happy-dom 里默认返回 false，这里强制确认
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    await del.trigger('click')
    await flushPromises()

    expect(confirmSpy).toHaveBeenCalled()
    expect(mocks.remove).toHaveBeenCalledWith('c1')
    confirmSpy.mockRestore()
  })

  it('取消确认时不删对话', async () => {
    const { wrapper } = await mountChat()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)
    await wrapper.find('button[aria-label="删除对话 第一次对话"]').trigger('click')
    await flushPromises()

    expect(mocks.remove).not.toHaveBeenCalled()
    confirmSpy.mockRestore()
  })

  it('清空全部对话调用 clear', async () => {
    const { wrapper } = await mountChat()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    await wrapper.find('button[aria-label="清空全部对话"]').trigger('click')
    await flushPromises()

    expect(mocks.clear).toHaveBeenCalledTimes(1)
    confirmSpy.mockRestore()
  })
})

describe('计划确认卡的任务详情', () => {
  function planConfirmation(onEvent: (event: string, data: Record<string, unknown>) => void) {
    onEvent('confirmation_required', {
      run_id: 'r2',
      approval_type: 'plan',
      message: '计划需要你确认后才会生效，确认前可以要求修改',
      summary: { title: '7天健康管理计划', duration_days: 7, goal: '保持现有作息', task_count: 3 },
      assessment_id: 'a1',
      plan_id: 'p1',
      plan_version_id: 'v1',
    })
  }

  function planPayload(tasks: Record<string, unknown>[]) {
    return {
      id: 'p1',
      title: '7天健康管理计划',
      duration_days: 7,
      start_date: '2026-12-10',
      end_date: '2026-12-16',
      status: 'pending_review',
      current_version_id: 'v1',
      assessment_id: 'a1',
      created_at: '',
      goal: '保持现有作息',
      cautions: ['未完成的任务不等于健康变差'],
      basis: [{ title: '中国居民膳食指南', version: '2021' }],
      dimensions: ['diet'],
      adjustment: null,
      pending_version: { id: 'v1', version_no: 1, change_reason: '首次生成', tasks },
      tasks: [],
      versions: [],
    }
  }

  const TASKS = [
    { id: 't1', title: '早餐：燕麦牛奶', category: 'meal', description: '燕麦 40 克', completion_criteria: '按搭配吃完', scheduled_date: '2026-12-10', scheduled_time: '07:30', duration_minutes: 20 },
    { id: 't2', title: '午餐：青椒牛肉丝', category: 'meal', description: null, completion_criteria: '少油少盐', scheduled_date: '2026-12-10', scheduled_time: '12:00', duration_minutes: 25 },
    { id: 't3', title: '睡前测血压', category: 'monitoring', description: null, completion_criteria: '读数写入记录', scheduled_date: '2026-12-11', scheduled_time: '21:00', duration_minutes: 5 },
  ]

  it('卡片一出现就拉计划详情，并按日期分组展开任务', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      planConfirmation(onEvent)
    })
    mocks.planDetail.mockResolvedValue(planPayload(TASKS))

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '给我生成一份7天计划')
    await flushPromises()

    expect(mocks.planDetail).toHaveBeenCalledWith('p1')
    // 默认展开：不点任何按钮就能看到任务
    expect(wrapper.text()).toContain('早餐：燕麦牛奶')
    expect(wrapper.text()).toContain('睡前测血压')
    // 按日期分组，两天各一组
    expect(wrapper.text()).toContain('2026-12-10')
    expect(wrapper.text()).toContain('2026-12-11')
    expect(wrapper.text()).toContain('注意事项')
    expect(wrapper.text()).toContain('中国居民膳食指南')
  })

  it('折叠后再展开复用已取回的数据，不重复打接口', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      planConfirmation(onEvent)
    })
    mocks.planDetail.mockResolvedValue(planPayload(TASKS))

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '给我生成一份7天计划')
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text().includes('收起计划详情'))!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('早餐：燕麦牛奶')

    await wrapper.findAll('button').find((b) => b.text().includes('查看计划详情'))!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('早餐：燕麦牛奶')
    expect(mocks.planDetail).toHaveBeenCalledTimes(1)
  })

  it('点任务行展开完成标准与做法', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      planConfirmation(onEvent)
    })
    mocks.planDetail.mockResolvedValue(planPayload(TASKS))

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '给我生成一份7天计划')
    await flushPromises()

    expect(wrapper.text()).not.toContain('按搭配吃完')
    await wrapper.findAll('button').find((b) => b.text() === '早餐：燕麦牛奶')!.trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('按搭配吃完')
    expect(wrapper.text()).toContain('燕麦 40 克')
  })

  it('删除草稿任务后摘要的任务数跟着减一', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      planConfirmation(onEvent)
    })
    mocks.planDetail.mockResolvedValue(planPayload(TASKS))
    mocks.planRemoveTask.mockResolvedValue(planPayload([TASKS[1], TASKS[2]]))

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '给我生成一份7天计划')
    await flushPromises()
    expect(wrapper.text()).toContain('共 3 项任务')

    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    await wrapper.findAll('button').find((b) => b.text() === '删除')!.trigger('click')
    await flushPromises()

    expect(mocks.planRemoveTask).toHaveBeenCalledWith('p1', 'v1', 't1')
    expect(wrapper.text()).not.toContain('早餐：燕麦牛奶')
    // 摘要是后端给的 3，列表删完剩 2，两处不能对不上
    expect(wrapper.text()).toContain('共 2 项任务')
    confirmSpy.mockRestore()
  })

  it('去计划页查看带着 plan 查询参数跳转', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      planConfirmation(onEvent)
    })
    mocks.planDetail.mockResolvedValue(planPayload(TASKS))

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '给我生成一份7天计划')
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text().includes('去计划页查看'))!.trigger('click')
    expect(mocks.push).toHaveBeenCalledWith({ path: '/plans', query: { plan: 'p1' } })
  })

  it('待确认版本已空时收起卡片，不再留一个点了就报错的按钮', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      planConfirmation(onEvent)
    })
    // 用户已经在计划页确认过，待确认版本没了，run 却还停在 waiting_user
    mocks.planDetail.mockResolvedValue({ ...planPayload([]), pending_version: null })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '给我生成一份7天计划')
    await flushPromises()

    expect(wrapper.text()).not.toContain('确认启用计划')
    expect(wrapper.text()).not.toContain('这个版本已经没有待确认的任务')
  })

  it('待确认版本已空时收起卡片，不再留一个点了就报错的按钮', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      planConfirmation(onEvent)
    })
    // 用户已经在计划页确认过，待确认版本没了，run 却还停在 waiting_user
    mocks.planDetail.mockResolvedValue({ ...planPayload([]), pending_version: null })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '给我生成一份7天计划')
    await flushPromises()

    expect(wrapper.text()).not.toContain('确认启用计划')
    expect(wrapper.text()).not.toContain('这个版本已经没有待确认的任务')
  })

  it('详情接口失败时给出提示，不静默留空', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      planConfirmation(onEvent)
    })
    mocks.planDetail.mockRejectedValue(new Error('网络错误'))

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '给我生成一份7天计划')
    await flushPromises()

    expect(wrapper.text()).toContain('网络错误')
  })

  it('plan_draft 第一轮卡片不拉详情，只有摘要', async () => {
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      onEvent('confirmation_required', {
        run_id: 'r3',
        approval_type: 'plan_draft',
        message: '需要先确认计划周期与目标',
        summary: { title: '新建健康计划', duration_days: 7, goal: '综合健康管理', tasks: [], task_count: 0 },
        assessment_id: null,
        plan_id: null,
        plan_version_id: null,
      })
    })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '做一份增肌计划')
    await flushPromises()

    expect(mocks.planDetail).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('查看计划详情')
    expect(wrapper.text()).toContain('新建健康计划')
  })
})

describe('确认卡文案不重复出现', () => {
  it('历史里的 confirm 消息不再当气泡渲染，只由当前确认卡承载', async () => {
    // 每次弹确认卡后端都会存一条 message_type='confirm'，
    // 调三次计划就堆三行一样的「计划需要你确认后才会生效」
    mocks.messages.mockResolvedValue([
      { id: 'm1', role: 'user', content: '帮我生成计划', message_type: 'text', meta: {}, created_at: '' },
      { id: 'm2', role: 'assistant', content: '计划需要你确认后才会生效，确认前可以要求修改', message_type: 'confirm', meta: {}, created_at: '' },
      { id: 'm3', role: 'assistant', content: '计划需要你确认后才会生效，确认前可以要求修改', message_type: 'confirm', meta: {}, created_at: '' },
      { id: 'm4', role: 'assistant', content: '计划已生效，可以在计划页查看每日任务并打卡。', message_type: 'text', meta: {}, created_at: '' },
    ])

    const { wrapper } = await mountChat()
    await flushPromises()

    // 用户真正说的话与普通回复照常显示
    expect(wrapper.text()).toContain('帮我生成计划')
    expect(wrapper.text()).toContain('计划已生效')
    // 确认卡文案一条都不该进气泡
    expect(wrapper.text()).not.toContain('计划需要你确认后才会生效')
  })
})

describe('修改记录卡', () => {
  it('计划改动消息渲染成卡片，带版本、计数与逐条 diff', async () => {
    mocks.messages.mockResolvedValue([
      { id: 'm1', role: 'user', content: '中午想吃辣', message_type: 'text', meta: {}, created_at: '2026-12-14T04:00:00Z' },
      {
        id: 'm2',
        role: 'assistant',
        content: '计划已修改：v2 → v3，共 2 处改动',
        message_type: 'change_card',
        meta: {
          kind: 'plan_change',
          action: 'revised',
          plan_id: 'p1',
          plan_title: '14天健康管理计划',
          from_version: 2,
          to_version: 3,
          reason: '中午和晚上想吃辣，越辣越好',
          duration_days: 14,
          task_count: 21,
          counts: { changed: 2, added: 0, removed: 0 },
          total: 2,
          status: 'pending',
          items: [
            { date: '2026-12-14', slot: '午餐', before: '清炒虾仁', after: '辣子鸡丁' },
            { date: '2026-12-14', slot: '晚餐', before: '冬瓜丸子汤', after: '麻辣豆腐鱼片' },
          ],
        },
        created_at: '2026-12-14T04:00:01Z',
      },
    ])

    const { wrapper } = await mountChat()
    await flushPromises()

    expect(wrapper.find('.change-card').exists()).toBe(true)
    const text = wrapper.text()
    expect(text).toContain('计划已修改')
    expect(text).toContain('v2 → v3')
    expect(text).toContain('14 天')
    expect(text).toContain('21 项任务')
    expect(text).toContain('待确认')
    expect(text).toContain('清炒虾仁')
    expect(text).toContain('辣子鸡丁')
    expect(text).toContain('午餐')
    // 卡片文案不能被当成普通气泡再渲染一遍
    expect(text).not.toContain('计划已修改：v2 → v3，共 2 处改动')
  })

  it('答案更正卡显示字段前后值，并标出已记录', async () => {
    mocks.messages.mockResolvedValue([
      {
        id: 'm1',
        role: 'assistant',
        content: '档案已更正：体重 88 → 92',
        message_type: 'change_card',
        meta: {
          kind: 'answer_revision',
          total: 1,
          status: 'done',
          items: [{ field: 'weight_kg', label: '体重', before: 88, after: 92, unit: 'kg' }],
        },
        created_at: '2026-12-14T04:00:00Z',
      },
    ])

    const { wrapper } = await mountChat()
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('档案已更正')
    expect(text).toContain('体重')
    expect(text).toContain('88 kg')
    expect(text).toContain('92 kg')
    expect(text).toContain('已记录')
  })

  it('卡片状态跟随计划确认结果', async () => {
    mocks.messages.mockResolvedValue([
      {
        id: 'm1',
        role: 'assistant',
        content: '计划已修改：v1 → v2',
        message_type: 'change_card',
        meta: {
          kind: 'plan_change',
          action: 'revised',
          plan_id: 'p1',
          from_version: 1,
          to_version: 2,
          counts: { changed: 1, added: 0, removed: 0 },
          total: 1,
          status: 'approved',
          items: [{ date: '2026-12-14', slot: '午餐', before: 'A', after: 'B' }],
        },
        created_at: '2026-12-14T04:00:00Z',
      },
    ])

    const { wrapper } = await mountChat()
    await flushPromises()

    expect(wrapper.text()).toContain('已生效')
    expect(wrapper.find('.change-card').classes()).toContain('is-approved')
  })

  it('卡片上的「查看这一版计划」跳到计划页并带上 id', async () => {
    mocks.messages.mockResolvedValue([
      {
        id: 'm1',
        role: 'assistant',
        content: '计划已生成',
        message_type: 'change_card',
        meta: {
          kind: 'plan_change',
          action: 'created',
          plan_id: 'plan-123',
          to_version: 1,
          duration_days: 7,
          task_count: 21,
          counts: { changed: 0, added: 21, removed: 0 },
          total: 21,
          status: 'pending',
          items: [],
        },
        created_at: '2026-12-14T04:00:00Z',
      },
    ])

    const { wrapper } = await mountChat()
    await flushPromises()

    await wrapper.find('.change-card-link').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith({ path: '/plans', query: { plan: 'plan-123' } })
  })
})

describe('卡片宽度与布局', () => {
  it('修改记录卡与确认卡同宽，都不被 max-w 收窄', async () => {
    // 两张卡在对话流里上下相邻，宽度不一致会明显错位
    mocks.messages.mockResolvedValue([
      {
        id: 'm1',
        role: 'assistant',
        content: '计划已生成',
        message_type: 'change_card',
        meta: { kind: 'plan_change', action: 'created', plan_id: 'p1', to_version: 1, task_count: 3, counts: { changed: 0, added: 3, removed: 0 }, total: 3, items: [] },
        created_at: '2026-12-13T08:00:00Z',
      },
    ])
    mocks.detail.mockResolvedValue({
      id: 'c1',
      title: 't',
      status: 'active',
      runs: [],
      pending: {
        run_id: 'r1',
        status: 'waiting_user',
        meta: {
          approval_type: 'plan',
          message: '计划需要你确认后才会生效',
          summary: { title: '七天计划', duration_days: 7, goal: '增肌', tasks: [], task_count: 3 },
          assessment_id: null,
          plan_id: 'p1',
          plan_version_id: 'v1',
        },
      },
    })

    const { wrapper } = await mountChat()
    await flushPromises()

    const card = wrapper.find('.change-card')
    expect(card.exists()).toBe(true)
    // 卡片容器不能带 max-w-[76%] 这类收窄，否则比下方的确认卡窄一截
    const holder = card.element.parentElement as HTMLElement
    expect(holder.className).toContain('flex-1')
    expect(holder.className).not.toContain('max-w-[76%]')
    expect(holder.className).not.toContain('max-w-[560px]')
  })

  it('确认卡与上面的 AI 消息对齐，不铺满整行', async () => {
    mocks.detail.mockResolvedValue({
      id: 'c1',
      title: 't',
      status: 'active',
      runs: [],
      pending: {
        run_id: 'r1',
        status: 'waiting_user',
        meta: {
          approval_type: 'plan',
          message: '计划需要你确认后才会生效',
          summary: { title: '七天计划', duration_days: 7, goal: '增肌', tasks: [], task_count: 3 },
          assessment_id: null,
          plan_id: 'p1',
          plan_version_id: 'v1',
        },
      },
    })

    const { wrapper } = await mountChat()
    await flushPromises()

    // 确认卡外层是一行 flex，左侧留头像位，这样和上方消息的左边距一致
    const text = wrapper.text()
    expect(text).toContain('计划需要你确认后才会生效')
    const row = wrapper.findAll('div').find((d) => d.classes().includes('glass-strong'))
    expect(row).toBeTruthy()
    // glass-strong 本身在带 gap-2 的 flex 行里，宽度由内容撑满剩余空间
    const outer = row!.element.parentElement as HTMLElement
    expect(outer.className).toContain('flex')
  })
})

describe('要求修改的状态切换', () => {
  function planPending() {
    return {
      run_id: 'r1',
      status: 'waiting_user',
      meta: {
        approval_type: 'plan',
        message: '计划需要你确认后才会生效，确认前可以要求修改',
        summary: { title: '七天计划', duration_days: 7, goal: '增肌', tasks: [], task_count: 32 },
        assessment_id: null,
        plan_id: 'p1',
        plan_version_id: 'v1',
      },
    }
  }

  it('点「要求修改」后主按钮换成「确认修改」，确认启用计划消失', async () => {
    mocks.detail.mockResolvedValue({ id: 'c1', title: 't', status: 'active', runs: [], pending: planPending() })
    mocks.planDetail.mockResolvedValue({
      id: 'p1',
      title: '7天健康管理计划',
      duration_days: 7,
      start_date: '2026-12-10',
      end_date: '2026-12-16',
      status: 'pending_review',
      current_version_id: 'v1',
      assessment_id: 'a1',
      created_at: '',
      goal: '增肌',
      cautions: [],
      basis: [],
      dimensions: ['diet'],
      adjustment: null,
      pending_version: { id: 'v1', version_no: 1, change_reason: '首次生成', tasks: [{ id: 't1', scheduled_date: '2026-12-10', slot: '三餐', title: '早餐 · 小米粥', duration_minutes: 20, completion_criteria: '', checkin_type: 'boolean' }] },
      tasks: [],
      versions: [],
    })

    const { wrapper } = await mountChat()
    await flushPromises()
    expect(wrapper.findAll('button').some((b) => b.text() === '确认启用计划')).toBe(true)

    await wrapper.findAll('button').find((b) => b.text() === '要求修改')!.trigger('click')
    await flushPromises()

    const labels = wrapper.findAll('button').map((b) => b.text())
    expect(labels).toContain('确认修改')
    // 用户已经说要改，就不该再把「确认启用计划」摆在最左边
    expect(labels).not.toContain('确认启用计划')
    expect(labels).not.toContain('要求修改')
    expect(labels).toContain('不改了')
  })

  it('没写修改意见时「确认修改」不可点', async () => {
    mocks.detail.mockResolvedValue({ id: 'c1', title: 't', status: 'active', runs: [], pending: planPending() })
    mocks.planDetail.mockResolvedValue({
      id: 'p1',
      title: '7天健康管理计划',
      duration_days: 7,
      start_date: '2026-12-10',
      end_date: '2026-12-16',
      status: 'pending_review',
      current_version_id: 'v1',
      assessment_id: 'a1',
      created_at: '',
      goal: '增肌',
      cautions: [],
      basis: [],
      dimensions: ['diet'],
      adjustment: null,
      pending_version: { id: 'v1', version_no: 1, change_reason: '首次生成', tasks: [{ id: 't1', scheduled_date: '2026-12-10', slot: '三餐', title: '早餐 · 小米粥', duration_minutes: 20, completion_criteria: '', checkin_type: 'boolean' }] },
      tasks: [],
      versions: [],
    })

    const { wrapper } = await mountChat()
    await flushPromises()
    await wrapper.findAll('button').find((b) => b.text() === '要求修改')!.trigger('click')
    await flushPromises()

    const confirm = wrapper.findAll('button').find((b) => b.text() === '确认修改')!
    expect(confirm.attributes('disabled')).toBeDefined()

    await wrapper.find('textarea[placeholder^="说明需要调整的地方"]').setValue('每周运动改成三次')
    await flushPromises()
    expect(wrapper.findAll('button').find((b) => b.text() === '确认修改')!.attributes('disabled')).toBeUndefined()
  })

  it('点「不改了」回到初始按钮组，输入框清空', async () => {
    mocks.detail.mockResolvedValue({ id: 'c1', title: 't', status: 'active', runs: [], pending: planPending() })
    mocks.planDetail.mockResolvedValue({
      id: 'p1',
      title: '7天健康管理计划',
      duration_days: 7,
      start_date: '2026-12-10',
      end_date: '2026-12-16',
      status: 'pending_review',
      current_version_id: 'v1',
      assessment_id: 'a1',
      created_at: '',
      goal: '增肌',
      cautions: [],
      basis: [],
      dimensions: ['diet'],
      adjustment: null,
      pending_version: { id: 'v1', version_no: 1, change_reason: '首次生成', tasks: [{ id: 't1', scheduled_date: '2026-12-10', slot: '三餐', title: '早餐 · 小米粥', duration_minutes: 20, completion_criteria: '', checkin_type: 'boolean' }] },
      tasks: [],
      versions: [],
    })

    const { wrapper } = await mountChat()
    await flushPromises()
    await wrapper.findAll('button').find((b) => b.text() === '要求修改')!.trigger('click')
    await flushPromises()
    await wrapper.find('textarea[placeholder^="说明需要调整的地方"]').setValue('随便写点')
    await wrapper.findAll('button').find((b) => b.text() === '不改了')!.trigger('click')
    await flushPromises()

    const labels = wrapper.findAll('button').map((b) => b.text())
    expect(labels).toContain('确认启用计划')
    expect(labels).toContain('要求修改')
    expect(wrapper.find('textarea[placeholder^="说明需要调整的地方"]').exists()).toBe(false)
    expect(mocks.streamResume).not.toHaveBeenCalled()
  })
})

describe('两张卡片宽度一致', () => {
  it('修改记录卡与确认卡用同一个宽度上限', async () => {
    mocks.messages.mockResolvedValue([
      {
        id: 'm1',
        role: 'assistant',
        content: '计划已生成',
        message_type: 'change_card',
        meta: { kind: 'plan_change', action: 'created', plan_id: 'p1', to_version: 1, task_count: 3, counts: { changed: 0, added: 3, removed: 0 }, total: 3, items: [] },
        created_at: '2026-12-13T08:00:00Z',
      },
    ])
    mocks.detail.mockResolvedValue({
      id: 'c1',
      title: 't',
      status: 'active',
      runs: [],
      pending: {
        run_id: 'r1',
        status: 'waiting_user',
        meta: {
          approval_type: 'plan',
          message: '计划需要你确认后才会生效',
          summary: { title: '七天计划', duration_days: 7, goal: '增肌', tasks: [], task_count: 3 },
          assessment_id: null,
          plan_id: 'p1',
          plan_version_id: 'v1',
        },
      },
    })

    const { wrapper } = await mountChat()
    await flushPromises()

    const changeHolder = wrapper.find('.change-card').element.parentElement as HTMLElement
    const confirmCard = wrapper.findAll('div').find((d) => d.classes().includes('glass-strong'))!.element as HTMLElement

    // 两侧都带同一个宽度上限（总对话区一半），宽度上限相同才会真正同宽
    const upper = 'md:max-w-[50%]'
    expect(changeHolder.className).toContain(upper)
    expect(confirmCard.className).toContain(upper)
    // 也要都是 flex-1，否则一个撑满一个按内容收，还是会差一截
    expect(changeHolder.className).toContain('flex-1')
    expect(confirmCard.className).toContain('flex-1')
  })
})

describe('智能体执行动画列表', () => {
  it('任务执行中展开并显示小圆圈加载动画与参与智能体，任务结束后自动折叠并停止动画', async () => {
    const gate = deferred()
    mocks.streamMessage.mockImplementation(
      async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('node_progress', { node: 'safety', message: '正在进行安全检查' })
        onEvent('node_progress', { node: 'supervisor', message: '正在识别你的意图' })
        await gate.promise
        onEvent('node_progress', { node: 'consult', message: '正在检索健康资料' })
      },
    )
    mocks.messages.mockResolvedValue([
      { id: 'm1', role: 'user', content: '糖尿病有什么危害', message_type: 'text', meta: {}, created_at: '' },
      { id: 'm2', role: 'assistant', content: '长期血糖控制不佳会增加并发症风险。', message_type: 'text', meta: {}, created_at: '' },
    ])

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '糖尿病有什么危害')

    // 执行过程中自动展开，展示参与的智能体与小圆圈加载动画
    expect(wrapper.find('[data-testid="agent-trace-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="agent-trace-list"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="agent-trace-spinner"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="agent-trace-step-spinner"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('安全与急症智能体')
    expect(wrapper.text()).toContain('总调度智能体')

    // 任务结束后自动折叠，所有加载动画停止
    gate.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="agent-trace-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="agent-trace-list"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="agent-trace-spinner"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="agent-trace-step-spinner"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('3 个智能体参与')

    // 用户手动点击可展开查看已完成的静态列表，依然不出现加载动画
    await wrapper.find('[data-testid="agent-trace-toggle"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="agent-trace-list"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="agent-trace-spinner"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('健康咨询与干预智能体')
  })

  it('多轮对话各自保留已完成的折叠轨迹，不被新一轮覆盖', async () => {
    mocks.streamMessage.mockImplementationOnce(
      async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('node_progress', { node: 'safety' })
        onEvent('node_progress', { node: 'consult' })
      },
    )
    mocks.messages.mockResolvedValueOnce([]).mockResolvedValueOnce([
      { id: 'u1', role: 'user', content: '第一问', message_type: 'text', meta: {}, created_at: '' },
      { id: 'a1', role: 'assistant', content: '第一答', message_type: 'text', meta: {}, created_at: '' },
    ])

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '第一问')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="agent-trace-panel"]')).toHaveLength(1)

    mocks.streamMessage.mockImplementationOnce(
      async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('node_progress', { node: 'safety' })
        onEvent('node_progress', { node: 'supervisor' })
        onEvent('node_progress', { node: 'chat' })
      },
    )
    mocks.messages.mockResolvedValueOnce([
      { id: 'u1', role: 'user', content: '第一问', message_type: 'text', meta: {}, created_at: '' },
      { id: 'a1', role: 'assistant', content: '第一答', message_type: 'text', meta: {}, created_at: '' },
      { id: 'u2', role: 'user', content: '第二问', message_type: 'text', meta: {}, created_at: '' },
      { id: 'a2', role: 'assistant', content: '第二答', message_type: 'text', meta: {}, created_at: '' },
    ])

    await sendMessage(wrapper, '第二问')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="agent-trace-panel"]')).toHaveLength(2)
  })

  it('run_error 时轨迹面板显示执行中断而非已完成协作', async () => {
    mocks.streamMessage.mockImplementation(
      async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('node_progress', { node: 'safety' })
        onEvent('run_error', { code: 'GRAPH_EXECUTION_ERROR', message: '工作流执行失败，请稍后重试' })
      },
    )

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '查询健康追踪')
    await flushPromises()

    expect(wrapper.find('[data-testid="agent-trace-fail-badge"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('智能体执行中断')
    expect(wrapper.text()).toContain('工作流执行失败，请稍后重试')
    expect(wrapper.text()).not.toContain('已完成智能体协作')
  })

  it('首轮仅弹出确认卡无可见助手消息时，发送下一轮后首轮轨迹仍保留', async () => {
    mocks.streamMessage.mockImplementationOnce(
      async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('node_progress', { node: 'safety' })
        onEvent('node_progress', { node: 'collect' })
        onEvent('confirmation_required', {
          run_id: 'r1',
          approval_type: 'profile',
          message: '请确认以上健康信息是否准确',
          summary: { age: 35, sex: 'male', systolic_bp: 120, diastolic_bp: null },
        })
      },
    )
    mocks.messages.mockResolvedValueOnce([]).mockResolvedValueOnce([
      { id: 'u1', role: 'user', content: '帮我看看健康评估', message_type: 'text', meta: {}, created_at: '' },
      { id: 'c1', role: 'assistant', content: '确认卡文案', message_type: 'confirm', meta: {}, created_at: '' },
    ])

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '帮我看看健康评估')
    await flushPromises()

    // 确认卡单边血压不拼接 null
    expect(wrapper.text()).toContain('收缩压 120 mmHg')
    expect(wrapper.text()).not.toContain('120/null')
    expect(wrapper.findAll('[data-testid="agent-trace-panel"]')).toHaveLength(1)

    mocks.streamMessage.mockImplementationOnce(
      async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('node_progress', { node: 'safety' })
        onEvent('node_progress', { node: 'chat' })
      },
    )
    mocks.messages.mockResolvedValueOnce([
      { id: 'u1', role: 'user', content: '帮我看看健康评估', message_type: 'text', meta: {}, created_at: '' },
      { id: 'c1', role: 'assistant', content: '确认卡文案', message_type: 'confirm', meta: {}, created_at: '' },
      { id: 'u2', role: 'user', content: '谢谢', message_type: 'text', meta: {}, created_at: '' },
      { id: 'a2', role: 'assistant', content: '不客气', message_type: 'text', meta: {}, created_at: '' },
    ])

    await sendMessage(wrapper, '谢谢')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="agent-trace-panel"]')).toHaveLength(2)
  })

  it('同一轮提问经确认卡恢复后合并为单张已完成智能体协作卡片，不再上下叠两张', async () => {
    mocks.streamMessage.mockImplementationOnce(
      async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('node_progress', { node: 'safety' })
        onEvent('node_progress', { node: 'supervisor' })
        onEvent('node_progress', { node: 'collect' })
        onEvent('confirmation_required', {
          run_id: 'r-hist',
          approval_type: 'history',
          message: '检测到家族病史，请确认是否记录',
          summary: { items: [{ id: 'h1', history_type: 'family', condition_code: 'custom:白血病', condition_label: '白血病' }] },
        })
      },
    )
    mocks.messages.mockResolvedValueOnce([]).mockResolvedValueOnce([
      { id: 'u1', role: 'user', content: '我爸有白血病，另外说说糖尿病的危害', message_type: 'text', meta: {}, created_at: '' },
      { id: 'c1', role: 'assistant', content: '确认卡文案', message_type: 'confirm', meta: {}, created_at: '' },
    ])

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '我爸有白血病，另外说说糖尿病的危害')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="agent-trace-panel"]')).toHaveLength(1)

    mocks.streamResume.mockImplementationOnce(
      async (_runId: string, _payload: unknown, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('node_progress', { node: 'review_history' })
        onEvent('node_progress', { node: 'consult' })
      },
    )
    mocks.messages.mockResolvedValueOnce([
      { id: 'u1', role: 'user', content: '我爸有白血病，另外说说糖尿病的危害', message_type: 'text', meta: {}, created_at: '' },
      { id: 'a1', role: 'assistant', content: '已取消本次病史记录。糖尿病控制不佳会增加并发症风险。', message_type: 'text', meta: {}, created_at: '' },
    ])

    await wrapper.findAll('button').find((b) => ['不记', '都不记'].includes(b.text().trim()))!.trigger('click')
    await flushPromises()

    // 一轮提问即使经过确认卡恢复，最终页面上也只保留 1 张协作卡片
    expect(wrapper.findAll('[data-testid="agent-trace-panel"]')).toHaveLength(1)
    await wrapper.find('[data-testid="agent-trace-toggle"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('信息采集智能体')
    expect(wrapper.text()).toContain('健康咨询与干预智能体')
    expect(wrapper.text()).not.toContain('病史核对智能体')
  })
})

describe('助手重点加粗安全渲染', () => {
  it('把助手消息中的 **加粗** 渲染为 strong 标签且转义 HTML', async () => {
    mocks.messages.mockResolvedValue([
      {
        id: 'm1',
        role: 'assistant',
        content: '你上次记录的血压为 **138/88 mmHg**，注意 **低盐饮食**。<script>alert(1)</script>',
        message_type: 'text',
        meta: {},
        created_at: '2026-12-19T08:00:00Z',
      },
    ])

    const { wrapper } = await mountChat()
    const strongs = wrapper.findAll('strong').map((node) => node.text())
    expect(strongs).toEqual(['138/88 mmHg', '低盐饮食'])
    expect(wrapper.find('script').exists()).toBe(false)
    expect(wrapper.text()).toContain('<script>alert(1)</script>')
  })

  it('智能体协作动画在发送中展示旋转加载态，结束后自动折叠', async () => {
    const gate = deferred()
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      onEvent('node_progress', { node: 'safety', message: '正在进行安全检查' })
      onEvent('node_progress', { node: 'supervisor', message: '正在识别你的意图' })
      await gate.promise
    })

    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '每天喝多少水')

    expect(wrapper.find('[data-testid="agent-trace-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="agent-trace-spinner"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="agent-trace-list"]').exists()).toBe(true)

    gate.resolve()
    await flushPromises()

    expect(wrapper.find('[data-testid="agent-trace-spinner"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="agent-trace-list"]').exists()).toBe(false)
  })

  it('流式输出按列表与段落分块渲染加粗', async () => {
    const gate = deferred()
    mocks.streamMessage.mockImplementation(async (_id: string, _content: string, onEvent: (e: string, d: Record<string, unknown>) => void) => {
      onEvent('token', { content: '**核心结论**\n- **要点**：多喝水' })
      await gate.promise
    })
    const { wrapper } = await mountChat()
    await sendMessage(wrapper, '怎么喝水')
    expect(wrapper.text()).toContain('核心结论')
    expect(wrapper.text()).toContain('要点')
    expect(wrapper.findAll('strong').map((node) => node.text())).toContain('要点')
    gate.resolve()
    await flushPromises()
  })

  it('参考依据默认折叠并带单行跑马灯预览，点击展开后按条分行去重显示 [1] [2] 索引', async () => {
    mocks.messages.mockResolvedValue([
      {
        id: 'm1',
        role: 'assistant',
        content: '爬山前注意热身与补水。',
        message_type: 'text',
        meta: {
          sources: [
            { title: '老年人跌倒预防要点' },
            { title: '增肌训练原理与动作安排' },
            { title: '老年人跌倒预防要点' },
          ],
        },
        created_at: '2026-12-19T08:00:00Z',
      },
    ])

    const { wrapper } = await mountChat()
    // 默认折叠：未展开逐行列表，但存在跑马灯预览轨
    expect(wrapper.find('[data-testid="sources-list"]').exists()).toBe(false)
    const marquee = wrapper.find('[data-testid="sources-marquee"]')
    expect(marquee.exists()).toBe(true)
    expect(marquee.text()).toContain('老年人跌倒预防要点 [1]')
    expect(marquee.text()).toContain('增肌训练原理与动作安排 [2]')

    // 点击展开后逐行显示去重后的依据与索引，跑马灯隐藏
    await wrapper.find('[data-testid="sources-toggle"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="sources-marquee"]').exists()).toBe(false)
    const rows = wrapper.findAll('[data-testid="message-source-item"]').map((el) => el.text().replace(/\s+/g, ' ').trim())
    expect(rows).toEqual(['老年人跌倒预防要点[1]', '增肌训练原理与动作安排[2]'])

    // 再次点击收起
    await wrapper.find('[data-testid="sources-toggle"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="sources-list"]').exists()).toBe(false)
  })
})

describe('模糊主诉补充说明卡片', () => {
  const card = {
    topic: '头晕',
    prompt: '点选符合你的情况，或直接补充细节：',
    options: ['天旋地转的感觉', '头昏昏沉沉', '眼前发黑发虚', '持续好几天了'],
    placeholder: '也可以补充持续时间、近期血压/血糖或伴随表现',
  }

  it('只对最后一条可见助手消息展示卡片，多选芯片加补充文字提交后发送拼合句子并收起', async () => {
    mocks.messages.mockResolvedValue([
      {
        id: 'a1',
        role: 'assistant',
        content: '第一条含卡回复',
        message_type: 'text',
        meta: { clarify_card: { ...card, prompt: '历史卡片提示词' } },
        created_at: '2026-12-29T08:00:00Z',
      },
      { id: 'u1', role: 'user', content: '我最近有点头晕', message_type: 'text', meta: {}, created_at: '2026-12-29T08:01:00Z' },
      {
        id: 'a2',
        role: 'assistant',
        content: '**常见可能方向**\n- **血压与循环**：血压波动',
        message_type: 'text',
        meta: { clarify_card: card },
        created_at: '2026-12-29T08:01:05Z',
      },
    ])
    mocks.streamMessage.mockImplementation(async () => {})

    const { wrapper } = await mountChat()

    expect(wrapper.findAll('[data-testid="clarify-card"]')).toHaveLength(1)
    expect(wrapper.text()).not.toContain('历史卡片提示词')
    expect(wrapper.text()).toContain(card.prompt)

    const submit = wrapper.find('[data-testid="clarify-submit"]')
    expect((submit.element as HTMLButtonElement).disabled).toBe(true)

    const options = wrapper.findAll('[data-testid="clarify-option"]')
    await options[0].trigger('click')
    await options[2].trigger('click')
    expect((wrapper.find('[data-testid="clarify-submit"]').element as HTMLButtonElement).disabled).toBe(false)

    await wrapper.find('[data-testid="clarify-input"]').setValue('持续大约十分钟')
    mocks.messages.mockResolvedValue([
      { id: 'u1', role: 'user', content: '我最近有点头晕', message_type: 'text', meta: {}, created_at: '2026-12-29T08:01:00Z' },
      { id: 'a2', role: 'assistant', content: '上一轮澄清', message_type: 'text', meta: { clarify_card: card }, created_at: '2026-12-29T08:01:05Z' },
      { id: 'u2', role: 'user', content: '关于我前面说的头晕：天旋地转的感觉；眼前发黑发虚；持续大约十分钟', message_type: 'text', meta: {}, created_at: '2026-12-29T08:02:00Z' },
      { id: 'a3', role: 'assistant', content: '补充后的分析回复', message_type: 'text', meta: {}, created_at: '2026-12-29T08:02:05Z' },
    ])
    await wrapper.find('[data-testid="clarify-submit"]').trigger('click')
    await flushPromises()

    expect(mocks.streamMessage).toHaveBeenCalledTimes(1)
    expect(mocks.streamMessage.mock.calls[0][1]).toBe('关于我前面说的头晕：天旋地转的感觉；眼前发黑发虚；持续大约十分钟')
    expect(wrapper.find('[data-testid="clarify-card"]').exists()).toBe(false)
  })

  it('仅填写自由补充也能提交，发送中卡片不展示', async () => {
    mocks.messages.mockResolvedValue([
      {
        id: 'a1',
        role: 'assistant',
        content: '请补充细节',
        message_type: 'text',
        meta: { clarify_card: card },
        created_at: '2026-12-29T08:00:00Z',
      },
    ])
    const gate = deferred()
    mocks.streamMessage.mockImplementation(async () => {
      await gate.promise
    })
    const { wrapper } = await mountChat()

    await wrapper.find('[data-testid="clarify-input"]').setValue('这几天午睡后明显')
    await wrapper.find('[data-testid="clarify-submit"]').trigger('click')
    expect(mocks.streamMessage).toHaveBeenCalledTimes(1)
    expect(mocks.streamMessage.mock.calls[0][1]).toBe('关于我前面说的头晕：这几天午睡后明显')
    expect(wrapper.find('[data-testid="clarify-card"]').exists()).toBe(false)

    gate.resolve()
    await flushPromises()
  })
})

describe('单轮锁输入与手动停止（方案 A）', () => {
  it('发送中锁输入框与图片按钮，底部切换为可点击的停止按钮且不可重复发送', async () => {
    const gate = deferred()
    mocks.streamMessage.mockImplementation(async () => {
      await gate.promise
    })
    const { wrapper } = await mountChat()

    expect(wrapper.find('[data-testid="stop-button"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="send-button"]').exists()).toBe(true)
    await sendMessage(wrapper, '我最近睡不好')

    expect((wrapper.find('footer textarea').element as HTMLTextAreaElement).disabled).toBe(true)
    expect((wrapper.find('button[aria-label="添加图片"]').element as HTMLButtonElement).disabled).toBe(true)
    const stopBtn = wrapper.find('[data-testid="stop-button"]')
    expect(stopBtn.exists()).toBe(true)
    expect(stopBtn.attributes('type')).toBe('button')
    expect(stopBtn.attributes('aria-label')).toBe('停止生成')
    expect((stopBtn.element as HTMLButtonElement).disabled).toBe(false)
    expect(stopBtn.text()).toBe('停止')
    expect(wrapper.find('[data-testid="send-button"]').exists()).toBe(false)
    expect(mocks.streamMessage).toHaveBeenCalledTimes(1)

    gate.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="stop-button"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="send-button"]').exists()).toBe(true)
  })

  it('未流出正文时点击停止立即中止 signal，不回填原句不弹错误且轨迹显示已手动停止', async () => {
    let captured: AbortSignal | undefined
    mocks.streamMessage.mockImplementation(
      (_id: string, _content: string, _onEvent: unknown, signal?: AbortSignal) => {
        captured = signal
        return new Promise<void>((_resolve, reject) => {
          signal?.addEventListener('abort', () => reject(abortError()))
        })
      },
    )
    const { wrapper, pinia } = await mountChat()
    await sendMessage(wrapper, '帮我分析高血压饮食注意事项')

    await wrapper.find('[data-testid="stop-button"]').trigger('click')
    expect(captured?.aborted).toBe(true)
    expect(wrapper.text()).toContain('已手动停止')
    await flushPromises()

    expect(useToastStore(pinia).items).toHaveLength(0)
    const textarea = wrapper.find('footer textarea')
    expect((textarea.element as HTMLTextAreaElement).value).toBe('')
    expect((textarea.element as HTMLTextAreaElement).disabled).toBe(false)
    expect(wrapper.text()).toContain('已手动停止')
    expect(wrapper.text()).not.toContain('智能体执行失败')
    expect(wrapper.text()).not.toContain('智能体执行中断')
    expect(wrapper.find('[data-testid="agent-trace-fail-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="agent-trace-panel"]').classes()).not.toContain('is-failed')
    expect(wrapper.find('[data-testid="stop-button"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="send-button"]').exists()).toBe(true)
  })

  it('已流出部分 token 后停止保留已生成内容并解锁输入，随后可正常发送下一条', async () => {
    let captured: AbortSignal | undefined
    mocks.streamMessage.mockImplementationOnce(
      (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void, signal?: AbortSignal) => {
        captured = signal
        onEvent('node_progress', { node: 'safety', message: '正在进行安全检查' })
        onEvent('token', { content: '已流出的前半段健康建议' })
        return new Promise<void>((_resolve, reject) => {
          signal?.addEventListener('abort', () => reject(abortError()))
        })
      },
    )
    mocks.messages.mockResolvedValue([
      { id: 'u1', role: 'user', content: '高血压怎么调理', message_type: 'text', meta: {}, created_at: '' },
    ])

    const { wrapper, pinia } = await mountChat()
    await sendMessage(wrapper, '高血压怎么调理')
    expect(wrapper.text()).toContain('已流出的前半段健康建议')

    await wrapper.find('[data-testid="stop-button"]').trigger('click')
    expect(captured?.aborted).toBe(true)
    await flushPromises()

    expect(useToastStore(pinia).items).toHaveLength(0)
    expect(wrapper.text()).toContain('已流出的前半段健康建议')
    expect(wrapper.text()).toContain('已手动停止')
    expect(wrapper.find('[data-testid="agent-trace-fail-badge"]').exists()).toBe(false)
    const textarea = wrapper.find('footer textarea')
    expect((textarea.element as HTMLTextAreaElement).value).toBe('')
    expect((textarea.element as HTMLTextAreaElement).disabled).toBe(false)

    mocks.streamMessage.mockImplementationOnce(
      async (_id: string, _content: string, onEvent: (event: string, data: Record<string, unknown>) => void) => {
        onEvent('token', { content: '新的完整回复' })
      },
    )
    mocks.messages.mockResolvedValue([
      { id: 'u1', role: 'user', content: '高血压怎么调理', message_type: 'text', meta: {}, created_at: '' },
      { id: 'a1', role: 'assistant', content: '新的完整回复', message_type: 'text', meta: {}, created_at: '' },
    ])
    await sendMessage(wrapper, '那能吃什么水果')

    expect(mocks.streamMessage).toHaveBeenCalledTimes(2)
    expect(mocks.streamMessage.mock.calls[1][1]).toBe('那能吃什么水果')
    expect(wrapper.text()).toContain('新的完整回复')
    expect((wrapper.find('footer textarea').element as HTMLTextAreaElement).disabled).toBe(false)
  })
})
