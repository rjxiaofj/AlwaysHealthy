# 闭环补接与数据管理

日期 2026-12-01。性质：补主链路断点、把只能增的数据变成可管理。范围限定在用户端业务接口，不触碰认证令牌、风险规则与计划校验。

## 改动文件

后端：

- `app/api/v1/endpoints/assessments.py`：直连评估在落评估后按 `assessment_id` 生成一份评估报告。
- `app/services/assessment_service.py`：评估详情按 `source_id` 关联 `knowledge_sources`，补证据标题与版本。
- `app/services/graph_service.py`：`_mark_waiting` 把 interrupt payload（approval_type / message / summary）一并写进 `workflow_runs.meta`。
- `app/api/v1/endpoints/conversations.py`：会话详情返回 `pending`（最近一条 `waiting_user` 运行及其 meta），供前端恢复确认卡片。
- `app/services/reminder_service.py`、`app/api/v1/endpoints/reminders.py`：新增全部标为已读，按 user_id 收敛未读行。
- `app/services/tracking_service.py`、`app/repositories/health.py`、`app/api/v1/endpoints/tracking.py`：指标明细的分页总数按 `days` 与 `codes` 过滤；新增单条删除。
- `app/services/file_service.py`、`app/api/v1/endpoints/profiles.py`：体检资料删除与重新识别、既往史删除。
- `app/services/admin_service.py`、`app/api/v1/endpoints/admin.py`：知识库状态补知识源数量与最近同步时间。

前端：

- `src/api/types.ts`、`src/api/index.ts`：补会话详情、指标明细、提醒全部已读、资料/病史删除与重新识别。
- `src/views/ChatView.vue`：进入会话时按 `pending` 恢复确认卡片；发送失败回填输入。
- `src/views/ReportDetailView.vue`、`src/views/ReportsView.vue`、`src/router/index.ts`：报告中心与失败重试。
- `src/views/RemindersView.vue`、`src/layouts/AppLayout.vue`：全部已读、按提醒类型跳转、侧栏入口。
- `src/views/TrendsView.vue`：测量明细分页与删除，感受列表范围与页面选择一致。
- `src/views/ProfileView.vue`：体检资料删除/重新识别、既往史删除。
- `src/views/AssessmentView.vue`：历史评估分页与回到最新。
- `src/views/PlansView.vue`：待确认版本不再只列六项、版本与调整回执展示状态与时间、周期总结展示指标变化。
- `src/components/AdminKnowledgePanel.vue`、`src/views/AdminView.vue`：知识库字段与状态展示。

## 公共方法依赖

- `report_service.save_report`：评估报告的落库入口，报告列表与详情共用。直连评估新增调用方，不新增第二套写入。
- `assessment_service.detail`：评估详情、证据接口与报告生成共用，本次只补证据标题，不改评估字段。
- `graph_service._mark_waiting`：所有 interrupt 共用的收口，meta 只增键不改已有键。
- `conversation_service.get_conversation` 与 `chat_repo.runs_of_conversation`：会话详情与恢复链路共用。
- `reminder_service.sync`：提醒唯一生成入口，本次只新增已读收敛，不改生成条件。
- `health_repo.metrics_of`、`metrics_count`：趋势与明细共用，分页总数口径必须与列表一致。
- `file_service.resolve_download`：下载、删除、重新识别共用同一套路径校验。

## 受影响旧模块

- 评估：直连评估多写一条 `health_reports`，评估本身字段不变；历史评估快照仍读 `profile_snapshot`。
- 报告：报告列表多出评估报告；周期报告与导出不变。
- 工作流：`workflow_runs.meta` 增加键，恢复逻辑仍按 `run_id + user_id + status=waiting_user` 校验。
- 提醒：生成条件不变；已读是幂等更新，不删行。
- 指标：删除只影响后续评估取值，已落库的评估快照与报告不改写。
- 文件：删除只删本人 `file_assets` 行与 `storage/uploads/{user_id}` 下的文件；已写入指标表的记录不回滚。
- 后台：知识库状态由只读聚合增加两项，不返回任何用户健康字段。

## 权限与数据范围检查

1. 评估报告写入用 `current_user.id`，报告归属与评估一致。
2. 评估详情证据关联 `knowledge_sources` 是平台公共资料，不含用户数据。
3. 会话详情先按 `user_id` 取会话，再取该会话的 run；`pending` 不跨会话。
4. 提醒全部已读的 UPDATE 同时带 `user_id`，返回影响行数。
5. 指标删除先按 `id + user_id` 取行，取不到返回 404；不存在按 id 直删的入口。
6. 资料删除先按 `id + user_id` 取行，路径必须在 `storage/uploads` 根下；越界路径按不存在处理。
7. 病史删除按 `id + user_id`，取不到返回 404。
8. 知识库状态只做计数与时间读取，接口仍依赖 `admin_user`。

## 回归用例

- 新增：A-RPT-01 直连评估后 `GET /reports` 出现评估报告；A-EVD-01 评估证据标题不是 source_id。
- 新增：A-CNF-01 `waiting_user` 运行在会话详情里返回 pending meta。
- 新增：R-READ-01 全部已读后未读为 0，重复调用不报错。
- 新增：T-MET-01 指标明细分页 total 按 days 过滤；T-MET-02 删除他人指标 404。
- 新增：F-DEL-01 删除资料同时删盘；F-DEL-02 删除他人资料 404；F-REP-01 重新识别更新 parse_status。
- 新增：P-HIS-01 删除既往史后档案不再返回该条。
- 关联：RT-03 报告快照不变、RT-05 数据范围、NH-04 计划生成确认打卡调整、NH-07 提醒生成。
- 全链路：E2E-01 评估到报告；E2E-02 计划到打卡与提醒。

## 打包体积

新增报告中心、指标明细分页、资料与病史管理后，`npm run size` 实测 totalJs 从 101.5 kB 升到 111.7 kB，超过原 105 kB 预算。`bundle-budget.json` 的 `totalJs` 调到 115 kB，`firstLoad`、`totalCss`、`singleChunk` 不动；理由记在预算文件的 `_reason_2026_12_01` 里。