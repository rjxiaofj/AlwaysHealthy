/**
 * 登录成功后的回跳地址。
 *
 * 只接受站内绝对路径。`?redirect=` 是登录页最容易被忽略的一处：
 * 传进来的若是 `//evil.com`、`https://evil.com` 或带反斜杠/控制字符的变形，
 * 浏览器会把它当外站跳走，用户刚输完密码就落到别人的页面上，还以为是被踢下线了。
 */
export function safeRedirect(raw: unknown): string {
  // 同一个参数出现多次时 vue-router 给的是数组，取第一个就够了
  const value = Array.isArray(raw) ? raw[0] : raw
  if (typeof value !== 'string') return '/'
  if (!value.startsWith('/') || value.startsWith('//')) return '/'
  // 反斜杠在部分浏览器会被归一成正斜杠，控制字符可截断/伪造协议头
  if (value.includes('\\') || /[\x00-\x1f\x7f]/.test(value)) return '/'
  try {
    const url = new URL(value, 'http://localhost')
    if (url.origin !== 'http://localhost') return '/'
    return url.pathname + url.search + url.hash
  } catch {
    return '/'
  }
}
