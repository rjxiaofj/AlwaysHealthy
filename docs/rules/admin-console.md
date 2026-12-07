# 后台管理系统

本文定义 `/admin` 这套后台管理系统的技术栈、能力清单与不可越过的边界。项目定位见 `AGENTS.md` 第 1 节，认证与数据隔离见 `docs/rules/auth-and-isolation.md`。

## 为什么必须有

毕业设计交付物要能被运维。管理员不连数据库、不改库就能管理账号与角色、处置安全事件、查看审计与模型/Agent 运行状态。只挂几个只读卡片、把运维动作全留在接口和 SQL 里，不算后台管理系统。

健康数据属于敏感个人信息。后台一旦能顺手查档案，权限提升就会直接变成数据泄露。所以后台管的是账号、平台安全与运行状态，不是用户的健康数据。

## 技术栈

完全沿用现有栈，不引入任何新框架：

| 层 | 选型 |
| --- | --- |
| 后端 | FastAPI + SQLAlchemy 2.1 async + asyncpg，接口统一挂 `/api/v1/admin/*` |
| 认证/权限 | JWT + `admin_user` 依赖，按库里 `User.role` 判断 |
| 前端 | Vue 3 + Pinia + vue-router，`/admin` 独立布局 `AdminLayout`，**不挂在 `AppLayout` 下**；复用 `.glass`/`.segment`/`.chip` 等玻璃拟态 token |
| 样式/可视化 | Tailwind；不引入 UI 组件库、不引入 echarts；折线与条形图用手写 SVG / div |
| 调度 | 不引入 APScheduler，与「无后台调度」原则一致 |

禁止为后台单独引入 Element Plus 之类的组件库——会破坏现有玻璃拟态风格、拉大体积、多维护一套组件约定。

## 页面结构

后台是独立外壳，侧边栏只放管理菜单。用户端导航（健康首页、智能助手、健康评估、健康管理、指标趋势、个人中心、待办提醒）不得出现在后台任何位置；管理员在后台看到的应该是管理能力，不是自己的健康入口。

路由与菜单一一对应，刷新和直达链接都能进：

| 菜单 | 路由 | 内容 |
| --- | --- | --- |
| 管理员总览 | `/admin/overview` | 主图是近 7/14/30 天四条线趋势（新增账号、登录成功、登录失败、咨询运行），下方两列是运行质量（总数/成功率/失败/平均耗时 + 按天成功失败条）与最近管理操作，最底部一条账号汇总小块；待办用独立浮窗挂在 `AdminLayout` 上，默认折叠 |
| 账号 | `/admin/accounts` | 列表（搜索/筛选/分页）、角色变更、停用/启用、硬删除 |
| 知识库 | `/admin/knowledge` | 资料清单（搜索/状态筛选）、新建/修改/停用/删除、正文分章节预览、索引重建 |
| 审计 | `/admin/audit` | 只列管理员的管理动作，按时间范围 / 分类 / 结果（含只看异常）/ 操作者 / 动作代号筛选，明细表行内展开请求编号，可导出同口径 CSV |
| 安全事件 | `/admin/incidents` | 列表（按 status/severity 筛选）、`open -> resolved` 处置 |
| 模型与 Agent | `/admin/runtime` | 模型参数在线管理、Agent 清单加载状态、工作流运行统计、知识库状态 |

旧 `/admin/analytics` 仅作为历史链接重定向到 `/admin/overview`，不再对应独立菜单或面板。

待办浮窗与用户端的提醒浮窗同一套交互：默认只有一个按钮，展开后列未处置安全事件、近 24 小时失败运行、配置风险，每项点进去跳到对应页面；位置可拖动并记住，刷新后不回到默认点。

外壳保留「返回前台」「切换主题」「退出登录」三个出口，这三个不算用户端菜单。

## 能力清单

### 账号与角色

- 分页列出账号元数据；支持 `keyword`（用户名模糊）、`role`、`status` 过滤。
- 角色变更 `user <-> admin`；禁止改自己、禁止把最后一个管理员降权；非法 role 走 422。
- 停用/启用：`status` 在 `active` / `disabled` 之间切换；停用后该账号登录返回 401，已签发令牌随 `current_user` 的 `status != active` 校验失效。
- 硬删除：物理删除 `users` 行并级联其数据。必须输入目标用户名做二次确认、禁止删除自己、禁止删除最后一个管理员；写审计后不可恢复。

### 安全事件

- 列出最近事件，按 `status`（open/resolved）、`severity` 筛选。
- 处置只允许 `open -> resolved` 单向收敛并写 `resolved_at`；不改描述、级别、发生时间，不删记录、不开放重开；重复处置幂等。
- `GET /admin/incidents/overview` 返回可视化：事件总数、未处置数、处置率、按级别分布、近 7 天发生趋势。安全事件页先把这四块图摆在最上面，再列事件明细，避免管理员面对一堆卡片看不出「哪个级别最多、处置了多少、这两天是不是在变多」。

### 审计日志

- 审计页只列管理员的管理动作，四类：账号管理（`register_admin`、`update_user_role`、`update_user_status`、`delete_user`）、事件处置（`resolve_incident`）、模型与 Agent（`update_runtime_config`、`update_agent_config`）、知识库（`import/create/update/delete_knowledge_source`、`reindex_knowledge`）。`login`、`token_refresh`、`logout`、`reassessment_request`、`document_upload/delete/reparse/apply` 照常写库（总览趋势与「今日登录失败」依赖登录审计），但不进这张列表。
- `GET /admin/audit-logs` 分页返回审计记录，返回体带 `action_label`（动作中文名）、`category` / `category_label`（分类）与 `actor_username`。筛选参数：`action`、`category`、`actor_user_id`、`result`、`abnormal_only`、`date_from`、`date_to`（`yyyy-mm-dd`，含首尾两天）。默认按时间倒序。
- `GET /admin/audit-logs/categories` 返回筛选字典：分类清单与操作者清单。动作中文名与分类表放后端 `admin_service.AUDIT_CATEGORIES` / `AUDIT_ACTION_LABELS`，前端不硬编码。
- `GET /admin/audit-logs/export` 导出 CSV，筛选口径与列表完全一致，带 BOM 与列头「时间,分类,操作,结果,操作者,对象类型,对象编号,请求编号」；以 `=`、`+`、`-`、`@` 开头的单元格前置单引号，避免 Excel 当公式执行。
- 只读，不提供删除或修改审计；审计本身只追加不覆盖。
- 日期过滤按业务时区把 `yyyy-mm-dd` 解析成日界再转 UTC 查询，不在 SQL 里对时间戳做 `date()`。

### 统计总览与数据看板

- `GET /admin/overview` 返回基础计数：用户总数、管理员数、待处置（open）事件数、今日登录失败数、今日新增账号数。它只给数字，不给图。
- `GET /admin/analytics?days=7|14|30` 是总览页的唯一数据源，返回四块：
  - `trend`：四条线（`login_success` 登录成功、`login_fail` 登录失败、`new_users` 新增账号、`runs` 咨询运行），每条带 `points` 与 `_summarize` 算出的 `total` / `average` / `peak` / `change_rate`（环比取等长的上一周期，上一周期为 0 时返回 `null`，不拿 0 除）。
  - `run_quality`：运行总次数、成功、失败、成功率、平均耗时（只取 `completed` 的 `finished_at - started_at`）与 `by_day` 的成功/失败拆分。
  - `recent_actions`：最近 8 条管理操作，动作范围与审计页共用 `ADMIN_ACTIONS`。
  - `account`：账号总数 / 启用 / 停用 / 管理员数。
- `GET /admin/todo` 是待办浮窗的数据源，返回三块：未处置安全事件（最多 5 条 + 总数）、近 24 小时失败运行（最多 5 条 + 总数）、配置风险（模型未配密钥 / 有 Agent 使用独立端点 / 知识库没有资料）。`total` 是三块之和。
- 时间归日按业务时区（`BUSINESS_TZ`）在服务层算，不在 SQL 里按天分组——SQLite 与 Postgres 对带时区时间戳的 `date()` 语义不同，同一份 SQL 会切出不同日界。
- 图表手写 SVG / div，不引图表库；颜色走 CSS 变量，深浅主题自动跟随。
- 管理端统计小块与列表条目统一用 `.tile-card`（白底 + 可见描边 + 轻阴影），不要再用 `--color-bg-secondary` 灰底当小块背景——灰底叠在白卡片上发脏、层级也乱。

### 知识库管理

- `GET /admin/knowledge/sources` 列出 `knowledge/*.md` 的台账，支持 `keyword`（编号/标题/机构模糊）与 `effective_status`（active/archived）过滤，同时返回当前索引切片数。
- `GET /admin/knowledge/sources/{source_id}` 返回文件头元数据、正文与按 `## ` 切出的章节（含每节是否可索引）。正文只在这个后台接口出，不进用户端。
- `POST /admin/knowledge/sources` 新建资料：写文件 + 同步台账。`source_id` 是文件名与台账主键，只允许字母开头的字母/数字/下划线、3 到 64 位；建后不可改；正文至少 40 字；元数据值含 `---` 直接拒绝（会切断文件头分隔符）。
- `PATCH /admin/knowledge/sources/{source_id}` 改资料：字段不传表示不动，正文不传保留原正文。
- `DELETE /admin/knowledge/sources/{source_id}` 删除：删文件 + 删台账，二者都不存在返回 404。
- 停用语义只改文件头 `effective_status: archived`，不删文件；检索器在建索引时跳过停用资料，关键词与向量两条通道同时生效。
- `POST /admin/knowledge/reindex` 手动重建索引，改过服务器上的 md 或换了检索通道后使用。
- 写操作完成后就地重建检索单例并回写 `app.state.retriever` 与 `GraphDeps.retriever`，不重启进程新资料即可被检索到。
- 新建/修改/删除/重建都写审计，`resource_type` 为 `knowledge_source` 或 `knowledge_base`。

### 模型与 Agent

- 模型参数可在线修改并热生效：`llm_model`、`llm_api_key`、`embedding_backend`。
- `embedding_backend` 切到 `bge` 前先检查镜像是否装了 `chromadb` 与 `sentence_transformers`；缺依赖返回 409 中文提示，不落盘、不留下半截配置。启动时读到不可用的 `bge` 配置自动回落 `keyword` 并回写，避免容器反复重启。
- 配置可回显（含 `llm_api_key` 明文），但每次修改写审计、记操作者与时间，不记 key 明文到日志。
- 展示 Agent 清单（supervisor、emergency_router、data_collector、risk_assessment、intervention、plan、health_tracking、report 等）的加载状态。
- 展示 `workflow_runs` 运行统计：running / waiting_user / cancelled / failed 各状态的计数。
- 展示知识库状态：知识源数量、同步状态、检索 chunk 数。

模型/Agent 管理是**可观测 + 可调参**，不是切换或训练模型。切换本地 LLM 仍只需改配置，后台只是把改配置这一步搬到界面上并留审计。

## 不可绕过的条件

1. 每个管理接口都依赖 `admin_user`，按数据库里的 `User.role` 判断，不看令牌里的 role。
2. 新增管理接口统一挂 `/api/v1/admin/*`。已有的 `/health/services` 与 `/api/v1/security/incidents` 是历史路径，保留但同样依赖 `admin_user`。
3. 管理响应只含账号元数据、审计、安全事件、运行状态与模型配置。禁止出现健康档案、评估、计划、报告、打卡、上传文件、聊天内容、LLM 提示词。
4. 角色变更、停用/启用、删除、事件处置、参数修改都要写审计，先提交再返回。`result` 是 `varchar(16)`，只写短状态词；失败分支先提交审计再抛错。
5. 删除账号是硬删除、不可恢复：必须输入目标用户名二次确认、禁止删自己、禁止删最后一个管理员。
6. 模型参数在线修改写入运行时配置并持久化，重启后仍生效；`llm_api_key` 回显给管理员但不得写进审计或日志明文。
7. 事件处置保持单向收敛，不开放重开。
8. 前端 `requiresAdmin` 守卫不是权限边界；多路首屏读取用 `Promise.allSettled` 各自降级，读失败要说「读取失败」。
9. 不新造响应体、错误码、分页格式。列表统一 `page`、`page_size`，返回 `{items, total, page, page_size}`。
10. 后台走独立布局，不复用 `AppLayout`。侧边栏不得出现用户端导航项，也不得出现「待办提醒」这类个人入口——管理员的个人健康入口只在前台。
11. 后台必须有可视化数据，至少覆盖 7 日趋势与分布统计；图表不引 echarts 或其他图表库。总览趋势支持 7/14/30 天切换，待办走独立浮窗，审计支持 CSV 导出——这三项都是后台的组成部分，不得为了「页面简洁」砍掉。

## 与「无后台调度」区分

`AGENTS.md` 第 2 节与 `docs/rules/plan-and-checkin.md` 里的「没有后台调度」说的是不引入 APScheduler、提醒按用户访问时生成，指的是定时任务。它和本规则要求的后台管理系统是两件事，不要混为一谈，更不要拿它当作不做管理能力的理由。

## 实现状态

2026-11-06 已落地：登录身份选项卡、管理员邀请码注册、`/health/services`、`/api/v1/security/incidents`、`/api/v1/admin/users`（分页）、`PATCH /api/v1/admin/users/{id}/role`、`POST /api/v1/admin/incidents/{id}/resolve`。

本轮按完整方案补齐：账号搜索/停用/硬删除、审计查询、事件筛选、统计总览、模型与 Agent 在线管理、后台侧边栏多菜单。详见 `docs/impact/2026-11-06-admin-console.md`。

2026-11-07 补齐：管理后台改为独立外壳 `AdminLayout`（`/admin` 不再挂在 `AppLayout` 下，侧边栏只剩管理菜单）、六个路由化面板、`GET /api/v1/admin/analytics` 与数据看板（7 日折线 + 五组分布条形）。详见 `docs/impact/2026-11-07-admin-shell-and-analytics.md`。

2026-11-30 补齐：知识库可在后台维护（清单/详情/新建/修改/停用/删除/重建索引，写操作热生效不重启），删掉每页顶部的说明头卡改为紧凑工具行，闲聊意图（`small_talk`）独立成 `chat` 节点不再被检索空结果挡回。详见 `docs/impact/2026-11-30-admin-knowledge-and-chat.md`。

2026-12-01 强化：知识库状态补「知识源数量」与「最近同步时间」，资料清单补发布日期与入库时间，详情补「每节是否入索引」与原文链接，审计行补操作人与 request_id。详见 `docs/impact/2026-12-01-closure-and-data.md`。

2026-12-06 重构：总览删服务状态块与五张分桶柱状图，改为 7/14/30 天四线趋势（新增账号、登录成功、登录失败、咨询运行，图例可点开关单条线）+ 运行质量（含按天成功/失败拆分）+ 最近管理操作 + 账号汇总小块；待办改独立浮窗 `AdminTodoFloat`（默认折叠、可拖动、位置本地记忆），数据源 `GET /admin/todo`。审计页删 `GET /admin/audit-timeline` 与折线主视图，改为只审计管理员管理动作的筛选行 + 明细表 + 行内请求编号 + CSV 导出，新增 `GET /admin/audit-logs/categories` 与 `GET /admin/audit-logs/export`，`GET /admin/audit-logs` 增加 `category` / `abnormal_only` / `date_from` / `date_to`。后端聚合集中在 `admin_service.analytics` / `todo_summary` / `export_audits_csv` 与 `repositories/admin.py` 的 `trend_window` / `run_quality_window` / `recent_admin_actions` / `account_summary` / `audit_rows_for_export`。

## 回归范围

- `backend/tests/api/test_admin_console.py`：权限、字段范围、角色/状态/删除护栏、事件收敛、审计筛选与导出、模型参数、四线趋势与运行质量聚合、待办三项。
- `backend/tests/api/test_report_records.py`：报告记录 CRUD、文件归档归属校验、重复归档 409、删除记录连带文件行。
- `backend/tests/api/test_admin_knowledge.py`：知识库 401/403、编号与正文校验、`---` 注入拒绝、重复编号 409、停用后不进索引、删除、审计。
- `backend/tests/unit/test_supervisor_intent.py`：寒暄 → `small_talk`，招呼后带身体数据/业务问题不走闲聊。
- `backend/tests/api/test_auth_role.py`：邀请码注册这条建管理员入口。
- `backend/tests/contract/test_frontend_types.py`：管理接口响应的字段一致性，新接口要进 `MAPPED` 或 `NO_MODEL`。
- `frontend/src/layouts/AdminLayout.spec.ts`：侧边栏只含管理菜单、用户端入口不出现、菜单改路由、退出登录。
- `frontend/src/components/AdminTodoFloat.spec.ts`：待办浮窗默认折叠、展开三块、空待办、读失败降级、点条目跳转并收起。
- `frontend/src/views/AdminView.spec.ts`：按路由渲染面板、四线趋势与范围切换、运行质量、审计筛选与导出、写操作、二次确认与失败降级。
- `docs/rules/auth-and-isolation.md` 的越权自测清单：普通用户与未登录访问管理接口必须被拒。
