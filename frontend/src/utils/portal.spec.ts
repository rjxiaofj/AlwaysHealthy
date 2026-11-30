import { describe, expect, it } from 'vitest'

import { CROSS_PORTAL_LINKS, PORTAL } from '@/utils/portal'

/**
 * 门户标记的契约。
 *
 * 测试态没有设 VITE_PORTAL，必须回落到 auto，否则现有单站行为（前台 + /admin 同站）
 * 会在测试里被悄悄改成只读前台或只读后台，admin-route.spec 也就跟着失效。
 * 真正构建独立门户由 Dockerfile 的构建参数覆盖，不在这个用例里跑两份产物。
 */
describe('门户标记', () => {
  it('未设置时回落到 auto', () => {
    expect(PORTAL).toBe('auto')
  })

  it('auto 下允许跨门户链接（前台可见管理入口、后台可见返回前台）', () => {
    expect(CROSS_PORTAL_LINKS).toBe(true)
  })
})
