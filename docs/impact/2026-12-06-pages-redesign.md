# 2026-12-06 五个页面重设计落地：管理端总览与审计、健康首页、健康管理、报告中心

## 一、改动范围与必要性

本轮把 2026-12-06 已确认的前端方案连同后端一起落地。设计目标是三件事：管理端从「一堆分桶图」收敛成能读趋势与运行质量的总览；用户端健康首页与健康管理从「表单堆首屏」改成可视化；体检资料从个人中心迁到报告中心，按记录归档。

### 1. 管理端：总览重做 + 待办浮窗 + 审计收窄

现状：总览有服务状态卡、近 7 天两条折线、账号角色/状态分布、审计动作 Top、事件分级、工作流状态五组柱状图，信息密度高但没有主次；审计页以 14 天多线折线为主视图，动作多时线挤在一起。

改动文件：
- `backend/app/api/v1/endpoints/admin.py`：删 `GET /admin/audit-timeline`；`GET /admin/audit-logs` 增加 `category` / `abnormal_only` / `date_from` / `date_to`；新增 `GET /admin/audit-logs/categories`、`GET /admin/audit-logs/export`；`GET /admin/analytics` 增加 `days`；新增 `GET /admin/todo`。
- `backend/app/services/admin_service.py`：新增 `AUDIT_CATEGORIES` / `AUDIT_ACTION_LABELS` / `ADMIN_ACTIONS` / `_decorate_audit` / `_count_by_day` / `_summarize` / `analytics` / `todo_summary` / `export_audits_csv` / `audit_actors` / `audit_categories`；删 `audit_timeline`。
- `backend/app/repositories/admin.py`：新增 `trend_window` / `run_quality_window` / `completed_durations` / `recent_admin_actions` / `account_summary` / `open_incidents_brief` / `failed_runs_brief` / `admin_actors` / `audit_rows_for_export`。
- 前端 `AdminView.vue`：总览改四线趋势 + 运行质量 + 最近操作 + 账号窄块；审计改筛选行 + 明细表 + 行内展开 + CSV 导出。
- 新增 `frontend/src/components/AdminTodoFloat.vue`（挂在 `AdminLayout`）、`AdminRunQualityBars.vue`、`frontend/src/utils/useDraggableFloat.ts`。

公共方法依赖：`admin_repo` 聚合查询、`runtime_config.snapshot/agents_overview`、`knowledge_repo.all_sources`、`chat_repo.audit`。

受影响旧模块：后台侧边栏外壳、总览看板、审计页、契约测试 `test_frontend_types`、`test_admin_console`。

权限与数据范围：所有新端点都依赖 `admin_user`；`/admin/analytics` 与 `/admin/todo` 只聚合 `users` / `security_audit_logs` / `workflow_runs` / `security_incidents` / 知识源台账，不查任何健康档案、评估、计划、报告、打卡、上传文件。审计查询固定 `ADMIN_ACTIONS` 白名单，用户级动作不进列表。

### 2. 报告中心：新增报告记录实体与文件归档

现状：体检资料上传、识别确认、下载、重新识别全在个人中心，和历史报告混在一页；报告中心只有系统生成的评估/周期报告。

改动文件：
- `backend/app/db/models.py`：新增 `ReportRecord`（`report_records`），`FileAsset` 增加可空 `report_record_id`。
- `backend/migrations/versions/e2f4b8c7d301_报告记录表与文件归档.py`：建表 + 加列 + 索引。
- `backend/app/services/report_record_service.py`：列表 / 建 / 详情 / 改 / 删 / 挂文件 / 移出文件，统一校验记录归属。
- `backend/app/api/v1/endpoints/report_records.py`：`/reports/records` 六个端点与 `/files/{id}/preview`。
- `backend/app/services/file_service.py`：`save_upload` 支持 `report_record_id`，`list_files` 返回该字段。
- `backend/app/repositories/chat.py`：`files_of` 支持按记录过滤，新增 `record_of` / `records_of`。
- `backend/app/services/document_parser.py`：补 pptx 文本抽取。
- 前端 `ReportsView.vue` 重写、新增 `ReportRecordView.vue` 与路由 `reports/records/:id`、`ProfileView.vue` 删除体检资料与历史报告两块。

公共方法依赖：`file_service.save_upload` / `resolve_file` / `delete_file`、`document_parser.parse`。

受影响旧模块：个人中心页面结构、报告中心列表、文件上传与解析、契约测试。

权限与数据范围：每条记录与每个文件都带 `user_id`，详情与挂载都先按 `(record_id, user_id)` 查；挂文件时校验文件属于本人且未归档到别的记录；删除记录先删磁盘文件再删文件行。

### 3. 用户端健康首页与健康管理可视化重做

现状：健康首页五维风险是五张小卡，今日任务列表平铺，指标趋势图占一整块；健康管理首屏是五组表单（新建/调整/改期/重新评估/取消），看不到周期进度。

改动文件：
- `frontend/src/views/DashboardView.vue`：五块结构（五维风险、今日任务、本周期进度、未读提醒、快捷入口），删指标趋势；未读提醒加「全部标为已读」。
- `frontend/src/views/PlansView.vue`：计划切换条、三层同心进度环、7 列整周期打卡地图（点日期切换当日任务时间轴）、任务构成条形、折叠的计划说明；新建/调整/改期/重新评估/取消收进「更多」菜单与统一弹层。
- `frontend/src/views/AssessmentView.vue`、`ProfileView.vue`：删除规则版本、知识库版本、档案 vN、政策版本等版本号展示。

公共方法依赖：`trackingApi.summary`、`assessmentApi.create`、`reportApi.createTracking`。

权限与数据范围：全部走现有按 `user_id` 过滤的用户端接口，不新增越权面。

### 4. 回归用例

- T-新增：报告记录 CRUD、文件归档与移出、pptx 上传、审计分类筛选与 CSV 导出、总览待办三项。
- R-关联：个人中心不再请求文件与报告列表；审计页动作范围不包含登录类动作；总览趋势按业务日补 0。
- E-全链路：登录 → 上传文件到报告记录 → 详情预览/下载 → 删除记录连带清文件；管理员登录 → 看总览 → 进审计筛选 → 导出 CSV。

## 二、大动脉问询回答

- 认证与令牌（`security.py` / `deps.py`）：不改。所有新增管理端点沿用 `admin_user`。
- 用户数据隔离：报告记录与文件均按 `user_id` 过滤；管理端新增聚合不触碰健康业务表。
- 高危识别 / 规则引擎 / 计划校验：不改。PlansView 只是展示层重排，评估与计划生成的规则原样。
- 运行时配置：不改，仅 `todo_summary` 读取快照做「未配密钥 / 有 Agent 覆盖」提示。
- 后台外壳与菜单：`AdminLayout` 只多挂一个待办浮窗，菜单项不变。

## 三、实现要点

1. 四条线的环比取等长上一周期；上一周期为 0 时 `change_rate` 返回 `null`，前端显示「无对比」而不是 +100%。
2. 运行质量只统计 `completed` / `failed`，`running`、`waiting_user`、`cancelled` 不进分母，否则成功率会被在途运行压低。
3. 平均耗时只取 `completed` 且 `finished_at` 非空的运行，用 `finished_at - started_at`。
4. 审计导出复用列表的同一套过滤参数与 `ADMIN_ACTIONS` 白名单，CSV 带 BOM；以 `=`、`+`、`-`、`@` 开头的单元格前置单引号，防 Excel 公式注入。
5. 报告记录删除不走数据库级联依赖（SQLite 未开 `foreign_keys`），由 service 显式删文件行与磁盘文件。
6. 健康管理进度环的「周期第几天」用 `duration_days - days_left` 反推，不按日期数组找，避免 `duration_days` 与起止日期不一致的脏数据算错。
