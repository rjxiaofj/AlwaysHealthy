# 用户端布局、助手交互、后台知识库与头像

日期 2026-12-01。性质：一轮用户反馈修复，覆盖用户端悬浮提醒、助手会话与消息、个人中心卡片高度，以及后台知识库编辑/导入、总览折线和头像昵称。

## 改动文件

后端：

- `app/services/knowledge_service.py`：`_find_path` 按文件头 `source_id` 定位实际文件名，修复历史资料编辑报「资料不存在」；新增 `import_source` 导入已切分的 Markdown。
- `app/api/v1/endpoints/admin.py`：新增 `POST /api/v1/admin/knowledge/import`，仍依赖 `admin_user` 并写审计。
- `app/services/admin_service.py`：移除 analytics 的 `login_fail_trend`，保留登录失败总计数。
- `deployment/docker-compose.yml`：知识库挂载从只读改为可写，后台新建/修改/删除才能落盘。

前端：

- `src/layouts/AppLayout.vue`：桌面端恢复悬浮提醒按钮（右下角，避开页头按钮）；侧栏头像旁显示昵称。
- `src/layouts/AdminLayout.vue`：移除顶部用户名胶囊，左下角显示头像与昵称，主题/前台/退出分两行排列。
- `src/views/ChatView.vue`：会话列表可收起/展开；消息显示 AI 与用户头像；等待首个 token 时显示三点思考动画；移动端抽屉保留。
- `src/views/ProfileView.vue`：基础信息跨两行，右侧既往史与历史报告两张卡按行分配；体检资料与隐私授权等高；删除底部数据用途提示卡。
- `src/views/AdminView.vue`、`src/api/types.ts`、`src/views/AdminView.spec.ts`：趋势只保留新增账号一条线，登录失败只留计数。
- `src/components/AdminKnowledgePanel.vue`、`src/api/index.ts`：知识库面板加「导入 Markdown」，详情修复后可直接编辑现有资料。

## 公共方法依赖

- `knowledge_service._find_path`：详情、更新、删除、台账同步共用；新建文件仍按 `source_id.md` 命名。
- `knowledge_service.import_source`：解析 YAML 文件头与正文，复用 `_normalize` / `_validate_body` / `_render` / `_sync_one`。
- `admin_service.analytics`：只删一个返回键，其他聚合口径不动。
- `AppLayout` 与 `AdminLayout` 的 `auth.user`：昵称取 `/users/me`，不新增接口。

## 受影响旧模块

- 知识库：历史 14 份资料的详情/编辑/删除从「找不到」变为可用；新建资料行为不变。
- 检索：导入资料写入后仍走 `reload_retriever`，索引热更新机制不变。
- 管理看板：折线少一条，角色/状态/审计/事件/工作流图表不变。
- 用户端：悬浮提醒只改位置与断点，未读数与已读逻辑不变；个人中心不新增/删除数据，只调整布局。
- 助手：SSE 事件、确认卡片、发送逻辑不改，只增加展示层。

## 权限与数据范围检查

1. `POST /admin/knowledge/import` 依赖 `admin_user`，未登录 401、普通用户 403。
2. 导入只接受 `.md`/`.markdown`、UTF-8、≤2MB；`source_id` 必须匹配既有正则，文件名不参与路径拼接，写入路径由服务端生成。
3. 导入冲突返回 409，不覆盖已有文件。
4. 管理看板删除的是登录失败趋势，不新增任何用户健康字段。
5. 头像与昵称只读取当前登录用户自己的元数据；管理端头像不链接到前台健康页。
6. Docker 知识库改为可写只影响容器内后台写文件，不放开用户端接口。

## 回归用例

- 新增：K-EDIT-01 历史资料按文件头 source_id 可打详情；K-IMP-01 带文件头导入；K-IMP-02 无文件头按文件名生成编号；K-IMP-03 非 md 拒绝；K-IMP-04 重复编号 409 且不覆盖。
- 修改：A-AN-01 analytics 不再返回 `login_fail_trend`，`totals.login_fails` 仍统计。
- 前端：AppLayout 悬浮按钮与昵称、AdminLayout 头像昵称、ChatView 折叠/头像/思考动画、ProfileView 布局与移除提示卡。
- 关联：知识库 401/403/审计、检索停用语义、管理看板其他图表、个人中心保存与删除资料。