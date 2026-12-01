# 管理端账号浮窗出界与透明底修复

日期 2026-12-01。性质：纯前端样式修复，无接口与数据结构变化。涉及 `AccountPopover.vue` 一个文件。

## 问题

管理员点左下角头像想改头像，弹出来的浮窗整块跑出侧边栏，界面看起来像乱掉了。截图显示「更换头像」「保存昵称」左半边被切掉，浮窗内容还直接叠在侧栏导航上。

两个成因叠在一起：

1. **背景透明。** `.account-pop` 的 `background` 写的是 `var(--color-bg-elevated)`，但 `tokens.css` 里从来没有这个变量（浅色/深色主题都没定义）。CSS 变量未定义时整条 `background` 声明失效，浮窗没有底色，下面侧栏的菜单文字透上来，跟浮窗内容糊成一片。
2. **向左出界。** 原样式 `position:absolute; right:0; width:min(208px, calc(100vw - 3rem))` 是相对触发它的那个容器定位的。侧栏底栏里，头像按钮所在的那格只有约 110px 宽（`flex-1` 被主题按钮和退出按钮挤掉），208px 的浮窗右对齐后整块向左展开，左边冲到屏幕外被视口裁掉。

## 改法

`src/components/AccountPopover.vue` 的 `.account-pop`：

- 背景改 `var(--color-card-surface)`（浅色 `#ffffff`、深色 `#252a32`），描边 `var(--color-border)`，阴影 `0 12px 32px var(--color-shadow)`，跟随主题。
- 定位从 `right:0` 改为 `left:0`，宽度定 `200px`、`max-width: calc(100vw - 3rem)`。浮窗从侧栏内容左缘起算向右展开，右边缘落在侧栏右侧内边距里，不出侧栏、不出视口。
- 手机抽屉里的账号入口用的是同一个组件，父容器是抽屉内容宽（250px 减去内边距约 218px），200px 窄于它，同样完整可见。

## 验证

无头 Chrome + CDP 实跑 1100×780：

- 浮窗 `getBoundingClientRect()` 左 49、右 249，侧栏 24 ~ 260，向左不越界、向右不出侧栏；`backgroundColor` 为 `rgb(255, 255, 255)`，不再是透明。
- 走一遍真实上传：塞入测试 PNG → 出现圆形裁剪预览与缩放滑杆 → 点「保存头像」→ 提示「头像已更新」→ 侧栏头像立即变成上传图；`GET /users/me` 返回 `avatar_url` 与新的 `avatar_updated_at`，数据库 `avatar_path` 已写入。
- 前端 291 个测试全过（含 `AdminLayout.spec.ts` 10 例浮窗用例），`vue-tsc` 无错，build 与 bundle 预算通过（totalJs 119.7 / 122 kB）。测试上传的头像与 `storage/avatars/` 下的产物已清理，演示库未留痕。

## 遗留

- 浮窗透明度修复顺带解决了「内容叠在菜单上」的观感问题；`--color-bg-elevated` 这个不存在变量已无任何代码引用。
