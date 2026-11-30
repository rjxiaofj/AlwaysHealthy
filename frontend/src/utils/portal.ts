/**
 * 门户标识。同一套前端源码，构建时用 VITE_PORTAL 决定这份产物是哪种门户：
 *
 * - auto  ：默认，用户端 + 管理后台合在一个站点（本地开发、单站部署都走这个）
 * - user  ：只对外暴露用户端，管理入口不显示
 * - admin ：管理后台独立门户，只认 /admin 与 /login，用户端页面一律跳回后台
 *
 * 独立门户靠「构建两份产物 + 监听两个端口/域名」实现，路由与登录页都读这个值。
 * 不设默认就当 auto，保证现有单站行为不变。
 */
export type Portal = 'auto' | 'user' | 'admin'

export const PORTAL: Portal = ((import.meta.env.VITE_PORTAL as string) || 'auto') as Portal

/** 只有同站部署（auto）才允许用户端与管理端互相跳转的链接 */
export const CROSS_PORTAL_LINKS = PORTAL === 'auto'
