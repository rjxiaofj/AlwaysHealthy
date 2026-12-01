# 卡片规范与主题修复

日期 2026-12-01。性质：只改展示层的类与布局，不改接口、不改业务判断。

## 改动文件

- `frontend/src/styles/tokens.css`：新增 `.page-title`、`.page-subtitle`、`.card-title`、`.card-head`、`.card-pad-sm`、`.tile`、`.metric-value`、`.metric-label`、`.chip-btn`、`.is-selected`，补 `--color-surface-active` 与 `--radius-sub`。
- `frontend/src/views/*.vue`、`frontend/src/components/*.vue`、`frontend/src/layouts/*.vue`：页面标题、卡片标题、内边距、二级圆角、栅格对齐与工具栏轴线统一到上述类。
- `frontend/src/components/TrendChart.vue`、`MultiTrendChart.vue`：图表高度统一，对比模式不再改变卡片高度。
- `frontend/src/views/ChatView.vue`：会话区高度改由外壳决定，去掉固定减 136px 的魔法数。
- `frontend/src/views/LoginView.vue`：验证码按钮底色改用主题变量。

## 公共方法依赖

无后端方法依赖。样式类只被模板引用，`chartGeometry` 与数据计算不动。

## 受影响旧模块

- 桌面与移动布局的间距、字号、圆角；不改变任何页面结构与交互路径。
- 深色主题下选中态、验证码按钮、状态 chip 的配色。
- 图表容器高度；曲线与坐标计算不变。

## 权限与数据范围检查

不涉及接口、权限与数据范围。样式类不携带任何业务判断。

## 回归用例

- 前端 `npm test`、`npm run type-check`、`npm run build` 三条。
- 现有渲染用例中按文本与角色定位的断言不应变化；若某条断言依赖旧类名，按新类名更新并说明原因。
- 手工核对浅色/深色两套主题下：首页、评估、计划、趋势、个人中心、报告详情、后台五个面板的卡片标题基线、同排卡片底边与选中态。