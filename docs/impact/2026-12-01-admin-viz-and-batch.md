# 管理端可视化重做 + 用户端首页与批量录入

日期 2026-12-01。性质：管理端为审计、安全事件、统计卡片三处补可视化与样式统一，用户端删首页健康概览块并给指标录入加批量。新增两个管理聚合接口与一个用户批量录入接口。

## 改动文件

后端：
- `app/repositories/admin.py`：新增 `audit_window`（窗口内审计三元组）、`recent_failures`（失败/拒绝明细）、`all_incidents`（全量事件四元组）。
- `app/services/admin_service.py`：新增 `audit_timeline`（14 天每动作一条折线，Top 6 + 「其它」，附 30 条失败明细）与 `incident_overview`（总数/未处置/处置率/分级分布/7 日发生趋势）；新增常量 `AUDIT_TREND_DAYS`、`AUDIT_TREND_TOP`、`AUDIT_FAILURE_LIMIT`。
- `app/api/v1/endpoints/admin.py`：新增 `GET /admin/audit-timeline`、`GET /admin/incidents/overview`，均依赖 `admin_user`。
- `app/schemas/tracking.py`：新增 `MetricBatchItem` / `MetricBatchIn`（测量时间单次校验，items 1..20）。
- `app/services/tracking_service.py`：新增 `add_metrics_batch`（先校验后批量落库，同批重复指标取最后一条）。
- `app/api/v1/endpoints/tracking.py`：新增 `POST /tracking/metrics/batch`。

前端：
- `src/api/types.ts`、`src/api/index.ts`：新增 `AuditTimeline`、`IncidentOverview` 类型与 `adminApi.auditTimeline` / `adminApi.incidentOverview` / `trackingApi.addMetricBatch`。
- `src/styles/tokens.css`：新增 `.tile-card`（白底 + 可见描边 + 轻阴影）。
- `src/views/AdminView.vue`：统计小块/列表条目全部改用 `.tile-card`，去掉灰底；审计面板改为折线为主视图、失败明细紧贴其下、全部记录仍可分页过滤；安全事件面板新增事件概况与三张图。
- `src/views/DashboardView.vue`：删除首页「健康概览」整段容器。
- `src/views/TrendsView.vue`：录入指标卡加「单条 / 批量」切换，批量模式一次填多行、共用测量时间。

## 公共方法依赖

- `admin_repo.audit_window` / `recent_failures` / `all_incidents` 只读 `SecurityAuditLog` / `SecurityIncident`，不碰用户健康表。
- `tracking_service.add_metrics_batch` 复用 `METRIC_DEFS` 与 `ALL_QUALITY_STATUSES`，与 `add_metric` 同一套校验口径。

## 受影响旧模块

- 审计与安全事件两页的展示结构变化；底层 `GET /admin/audit-logs` 与 `GET /admin/incidents` 契约不变，新接口只增不改。
- 用户端首页少一段头部文案与「最近一次评估」徽标，其余卡片不动。
- 指标单条录入接口 `POST /tracking/metrics` 完全不变；批量是新增路径。

## 权限与数据范围检查

- 两个新管理接口都依赖 `admin_user`，普通账号 403，未登录 401，已加用例。
- 新接口只返回审计/事件的聚合与明细，不含任何健康档案、评估、计划字段。
- 批量录入走 `current_user`，`add_metrics_batch` 每条都写 `user_id=current_user.id`，无跨用户写入面。

## 回归用例

- 后端：`tests/contract/test_frontend_types.py`（新增 AuditTimeline / IncidentOverview 运行时取键）、`tests/api/test_admin_console.py`（新增两接口越权与聚合口径）、`tests/api/test_features.py`（新增批量录入成功、超范围整批拒、空数组拒）。全量 503 passed。
- 前端：`npm test` 291 passed、`npm run type-check`、`npm run build`、`npm run size` 均过（预算 totalJs 115→122、totalCss 8→9，无新依赖）。
- 实跑：CDP 登录管理员/用户，截图确认总览卡片白底阴影、审计折线 + 失败日志、安全事件三张图、首页健康概览已删、批量录入 0→2 条写库成功。
