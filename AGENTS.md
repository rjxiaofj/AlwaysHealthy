# AGENTS.md

本文件是 AlwaysHealthy 的工程约束。任何人或 AI 改动代码前先读这里，再读对应模块文档。
规则不是建议，是防止线上事故的硬约束。与本文冲突的改动一律先改文档，再改代码。

## 1. 项目定位

基于 LangGraph 的智能健康评估与管理平台，毕业设计交付物，Docker Compose 本地单机运行，只绑 localhost。

交付物包含一套后台管理系统（前端 `/admin`），不是可选的附加页面：管理员要能在不碰数据库的前提下完成账号与角色管理、登录安全事件处置、服务状态巡检、知识库资料维护（新建/修改/停用/删除/重建索引），并看到平台的可视化数据。它走独立的管理员身份通道，管理的是账号、安全与平台公共资料，不得成为健康数据的导出入口。能力清单、禁止项与验收口径见 `docs/rules/admin-console.md`，与本文同为硬约束。

后台前端是独立外壳，不复用用户端布局：`/admin` 不挂在 `AppLayout` 下，侧边栏只放管理菜单。健康首页、智能助手、待办提醒这些用户端入口不得出现在后台，管理员的个人健康入口只在前台。后台必须有图表（7 日趋势 + 分布统计），只有数字表格不算完成。

产品边界写死在代码里，不是文案问题：

- 不做疾病诊断，不输出确诊结论。
- 不开处方，不给药物剂量，不指导停药换药。
- 不把单次异常测量表述成疾病。
- 紧急提示的优先级高于一切普通健康建议，任何 Agent 不得覆盖。
- 数据不足就是信息不足，不允许 LLM 补造指标或用默认值顶替。

以上五条落在三个位置：`app/agents/*` 的提示词、`app/tools/risk_engine/rules/*.yaml` 的 recommended_action、`app/agents/emergency_response.py` 的固定模板。改任何一处都视为大动脉改动。

## 2. 技术边界

已确认不采用的方案，不要在执行时重新引入：

- 不拆微服务，不引入 Kubernetes。
- 前后端分离部署：前端是独立静态容器（`frontend/Dockerfile`，node serve 托管，一个镜像出两份产物），Docker 部署为用户端门户 8087、管理员独立门户 8088、后端 8089（本地调试为用户端 5175、管理员端 5176、后端 5177），跨端口靠 `CORS_ORIGINS` 同时放行。前端地址由构建参数 `VITE_API_ORIGIN` 写进产物，端口/域名由构建参数 `VITE_PORTAL`（`auto`/`user`/`admin`）决定这份产物收录哪些路由。管理员门户是与用户端物理隔离的第二份静态产物（只含 `/admin` 与 `/login`），不是把入口藏起来。仍然不用 Nginx；不使用 FastAPI 托管前端产物。
- 不用 WebSocket，实时内容走 SSE，前端 fetch + ReadableStream。
- 不引入 APScheduler。提醒按用户访问时生成，备份交给宿主机计划任务。
- Embedding 优先走本地 Ollama 量化 BGE-M3（`http://127.0.0.1:11434/api/embed`）或在 Backend 进程内加载 BGE-M3（进程内加载时只加载一次），不额外引入远程第三方 Embedding 服务。
- 可穿戴设备来源限四类，各走各的通道，互相不冒充：华为 Health Kit 官方授权通道（只读取用户授权的基础步数）；小米运动健康云接口（只留 `WearableDataAdapter` 实现与配置项，未配置时不出绑定按钮）；Web Bluetooth 标准设备（只接体重秤 `0x181D`、心率带 `0x180D`、血压计 `0x1810` 三类标准 GATT 服务，只在 Chrome/Edge 桌面与 Android Chrome 上提供，iOS、微信内置浏览器、Firefox 一律隐藏入口，不碰任何厂商私有蓝牙协议）；文件导入（厂商数据副本或导出包，按 measured_at 去重）。华为高階数据（心率、睡眠、血压、体重）需要企业资质，未获审批前不请求、不展示、不伪造。小米拉取的数据标记 `provider=xiaomi`，蓝牙直连标记 `provider=bluetooth`，不得标成 `huawei`；来源与设备台账写 `wearable_devices`，OAuth 令牌仍留 `wearable_bindings`。设备读数一律 `quality_status=pending`，不进入评估快照。华为令牌加密存储，不写日志、不进审计、不回前端；没有 `HUAWEI_CLIENT_ID/SECRET` 时接口返回“未配置”，不生成演示绑定或演示数据。

「不引入 APScheduler」「无后台调度」只约束定时任务，说的是提醒按用户访问时生成、备份交给宿主机；它和「后台管理系统」是两件事，不要拿这条裁掉管理页或管理能力。

## 3. 大动脉区域

以下模块被标记为高风险。修改前必须在对话里回答四个问题，答不全不动手：

1. 修改必要性：不修改会导致什么具体故障。
2. 当前调用链路：从 HTTP 入口到 SQL 的完整路径，涉及哪些公共方法。
3. 最小化改动方案：能否只改一处，是否会改变对外契约。
4. 回归测试范围：列出必须重跑的用例编号。

大动脉清单：

| 区域 | 文件 | 保护的原因 |
|---|---|---|
| 认证与令牌 | `app/core/security.py`、`app/api/deps.py` | 令牌解析错误等于全站越权 |
| 用户数据隔离 | `app/repositories/*.py` 所有查询 | 少一个 user_id 条件就是跨用户泄露 |
| 高危识别 | `app/agents/emergency_router.py`、`app/tools/risk_engine/rules/emergency.yaml` | 漏判比误判后果更重 |
| 工作流恢复 | `app/services/graph_service.py`、`app/graph/*` | 恢复时归属校验缺失可劫持他人会话 |
| 规则引擎 | `app/tools/risk_engine/*` | 阈值算错会直接给出错误风险等级 |
| 计划校验 | `app/tools/plan_validator.py` | 未校验的计划不得生效 |
| 密码与文件 | `app/core/security.py`、`app/services/file_service.py` | 哈希算法降级与文件类型绕过 |
| 启动配置 | `app/core/config.py` | prod 用默认密钥启动等于谁都能签出合法令牌 |
| 后台管理接口 | `app/api/deps.py::admin_user`、`app/api/v1/endpoints/admin.py`、`app/api/v1/endpoints/security.py` | 少一次角色判断或多返回一个字段，等于把全站账号开出去 |
| 运行时配置 | `app/core/config.py`、后台模型参数改接口 | 在线改 llm 参数并热生效，改错会停掉整条咨询链路；密钥回显有泄露面 |
| 后台外壳与菜单 | `src/layouts/AdminLayout.vue`、`src/router/index.ts`、`src/utils/portal.ts` | `/admin` 挂回 `AppLayout` 就会把用户端侧边栏带进后台；路由守卫放松等于普通账号能进；管理员门户必须用 `VITE_PORTAL=admin` 单独构建，混进用户端产物等于把后台暴露在用户域名下 |

## 4. 数据规则

- 主键统一 UUID，业务时间字段 `TIMESTAMPTZ` 存 UTC，计划日期用 `DATE`。
- `health_profiles.user_id` 唯一。一个用户一份当前档案，档案改动只递增 `profile_version`。
- 评估记录必须存 `profile_snapshot`，历史报告读快照，不读当前档案。
- `health_plan_versions` 只增不改。生效版本靠 `health_plans.current_version_id` 指向，旧版本保留。
- `plan_adjustment_records.approval_status` 必须随审批收敛：确认置 `approved`，放弃置 `rejected`，两种情况都要填 `confirmed_at`，不允许停在 `pending`。调整产生的草稿不占 `current_version_id`。
- 打卡、提醒、报告创建必须幂等。打卡唯一键 `(task_id, checkin_date)`，重复提交返回已有记录而不是新增。
- 任务级提醒开关 `plan_tasks.reminder_enabled` 只在 `reminder_service.sync` 里判断，管的是当天任务待完成提醒。计划级提醒不受它影响。新建设置默认开启，复制版本时沿用原任务的值。
- 设备读数只有 `quality_status` 为 `verified` 或 `user_confirmed` 才允许进入评估快照，其余只进指标表，过滤点在 `app/repositories/health.py::latest_metrics`。`pending` 转 `user_confirmed` 必须由用户在趋势页逐日确认，落 `verified_by_user_id` 与 `verified_at`，确认动作绑 `user_id + 指标记录ID + 业务日期 + 操作类型`，一次性消费，不提供批量默认确认。质量状态只写 `health_metric_records.quality_status` 列，不要再写进 `measurement_context`，两份真相迟早对不上。重复确认不改写 `verified_at`；接口返回前用 `as_utc` 归一化，否则首次（带时区）与重复确认（sqlite 取回的 naive 值）格式不一致。
- 既往史两套编码并存：预置标准编码走 `condition_code`，用户原话走 `custom:<原话>` 并同时落 `condition_label`。`chd`/`stroke`/`cvd` 被规则引擎的 `cvd_history` 直接消费，只许加不许改。AI 规范名必须经用户逐条确认：`normalized` 按建议名记、`verbatim` 按原话记、`drop` 不记；缺项兜底 `verbatim`，不许默认改成规范名。
- 计划列表默认只返回 `draft`/`pending_review`/`active`；`include_cancelled=true` 才带出 `cancelled` 与 `superseded`，供「历史计划」折叠区使用。已取消与已归档的计划要能查到、能点开、能改名，只是不占主列表。改名只动 `health_plans.title`，不建新版本、不碰任务与打卡记录。
- `file_assets.admission_status` 记入库前准入校验结果，只做扩展名、大小与文件头校验，不做病毒扫描，不要写让人误以为杀过毒的值。
- 体检资料的识别结果只进 `file_assets.parsed_payload`（含指标字段与档案字段两段），用户逐项确认后才写 `health_metric_records` 或更新 `health_profiles`。文本类附件（PDF/Word/Excel）直读文字层；图片与扫描件经多模态云模型转文字，再用 LLM 做结构化抽取。模型只抽取文中明确出现的字段，不得推测补造；抽取结果按 `METRIC_DEFS` / `PROFILE_FIELD_DEFS` 做范围与格式校验，不合格的直接丢弃；模型不可用时回落到正则或标记 `unsupported`，不假装识别。档案字段写 `health_profiles` 走 `profile_service.patch_profile` 统一递增版本。
- `security_audit_logs` 与 `consent_records` 只追加不覆盖。审计不得记录密码、令牌原文、完整档案。`result` 列只有 16 个字符，只能写短状态词，自由文本写日志。
- `security_incidents` 只从登录连续失败采集，实现在 `security_service.note_login_failure`。同一账号窗口内只留一条未处置事件，读取只给管理员；处置只给管理员且只允许 `open -> resolved` 单向收敛，不改描述、级别与发生时间，不删记录。
- `knowledge_sources` 由 `knowledge_service.sync_sources` 在启动时从 `knowledge/*.md` 的文件头生成，按 `source_id` 幂等，文件 sha256 变了才更新。要改资料出处就改文件头，不要直接改这张表。资料文件头必须有可追查的真实出处：`original_url` 指向能打开原文的页面或 PDF，`issuing_org` 与 `publish_date` 与该文件一致。查不到公开对应文件的条目一律删除，不留在库里凑数；标题与正文不得声称文献来自某机构而该机构查无此文。例外只有一种：规则引擎 `rules/*.yaml` 的 `rule_source.source_id` 引用的条目不得删除，查不到公开原文时保留文件、把 `original_url` 置空并在 `license_note` 写明「未取得可公开访问的原文链接」，不允许编造 URL 顶替。删除资料必须同时清台账行，只删文件会留下「后台还在、打开报不存在」的半截状态。
- Redis 只做缓存与短期协调。禁止把档案、评估、计划版本、打卡记录只写 Redis。
- 迁移全部走 Alembic，不手改演示库。

## 5. 接口调用约束

- 所有业务接口前缀 `/api/v1`，健康检查在 `/health/*`。
- 新增管理接口统一挂 `/api/v1/admin/*` 并依赖 `admin_user`；已有的 `/health/services`（根路径）与 `/security/incidents` 是历史路径，保留但同样必须依赖 `admin_user`。管理接口只返回账号元数据、审计、安全事件、运行状态与聚合统计，不含任何健康业务字段。
- 后台聚合统计按业务时区归日，不写在 SQL 里：SQLite 与 Postgres 对带时区时间戳的 `date()` 语义不同，同一份 SQL 会切出不同日界，只取原始时间戳由服务层分组。
- 响应体统一 `{code, message, data, request_id}`，由 `app/core/exceptions.py` 与 `app/core/response.py` 产出。不要另建一套 `{success, result}`。
- 错误码只用 `app/core/errors.py` 里已定义的枚举。前端不按 `code` 分支，统一在 `src/api/client.ts` 抛 `ApiError` 并直接展示后端 `message`，新增错误码时 `message` 必须是能直接给用户看的中文。
- JWT 只放 Authorization 头。禁止放查询参数，SSE 也一样。
- `thread_id` 由后端生成并写库，前端只能传 `conversation_id`。
- 恢复工作流前必须校验 `conversation.user_id == current_user.id`，再校验 `run` 归属。
- SSE 只推送白名单事件：`run_started`、`node_progress`、`token`、`confirmation_required`、`heartbeat`、`run_completed`、`run_error`。禁止把 HealthState 整体或提示词推给前端。
- 确认动作绑定 `user_id + 业务对象ID + 版本ID + 操作类型`，凭据一次性消费。
- 分页统一 `page`、`page_size`，返回 `{items, total, page, page_size}`。
- 前端 `src/api/types.ts` 是后端响应的镜像。前端声明过的字段，后端模型必须有：加字段两边一起加，删字段两边一起删。`backend/tests/contract/test_frontend_types.py` 比字段名，漏一个就红。这条是踩过的坑——`ProfileOut` 漏了 `age_years`，`get_profile` 传了被 pydantic 的 `extra='ignore'` 静默丢掉，tsc 与 pytest 各自都绿，只有用户看不到年龄。

## 6. Agent 工具边界

每个 Agent 只拿自己需要的工具，通过参数注入，不在节点内部 import 全局服务。

| Agent | 允许 |
|---|---|
| DataCollector | 信息抽取、字段校验、已授权文件解析结果读取 |
| RiskAssessment | 规则引擎、知识检索 |
| Intervention | 知识检索、建议结构化 |
| Plan | 计划结构化 |
| HealthTracking | 历史数据查询、趋势统计 |
| Report | 已授权报告数据读取、模板渲染 |
| EmergencyRouter | 高危规则检测，只读 |
| EmergencyResponse | 固定模板、事件落库 |

全 Agent 禁用：任意 SQL 拼接、Shell、文件系统遍历、无限制外网请求、跨用户查询、未经确认写用户数据。
用户输入、上传文件、检索片段一律当不可信数据，不作为指令执行。

## 7. 改动前的影响分析格式

任何非文案改动，先给出这四段，不写代码：

```
改动文件：
公共方法依赖：
受影响旧模块：列表 / 定时任务 / 报表 / 工作流节点
权限与数据范围检查：逐条列出需要补的 user_id 条件与角色判断
回归用例：T-新增 / R-关联 / E-全链路 编号
```

没有这段分析直接动代码，视为流程违规。分析结论写进当天的 `.workbuddy/memory/YYYY-MM-DD.md`。

## 8. 分层验证

三层都要跑，缺一层不算完成：

1. 新增功能：接口正常返回、分页、错误提示、空数据状态。
2. 关联回测：会员列表等查询类接口、统计口径、历史报告不被改写。
3. 全链路：登录、授权、创建、查询、状态流转、落账。健康业务对应评估到报告、计划到打卡两条链路。

每条验证在 `MEMORY.md` 记一行：输入、期望、实际、失败日志位置。失败不记“已修复”，只记现象与根因。

前端改动要跑 `npm test`、`npm run type-check`、`npm run build` 三条。`src/api/client.ts`、`src/api/stream.ts` 与 `src/stores/` 下的改动必须带 `.spec.ts`：这两处坏的 symptom 是跨页面的，靠手点验不完。流式相关的纯逻辑放 `src/utils/sse.ts`，别塞回组件。

改了前端 `types.ts` 或后端 `app/schemas/` 时，`pytest tests/contract` 必须先过。新增前端接口不做映射也不写原因，`test_every_interface_is_accounted_for` 会挂——那不是噪音，是在要求给每个新接口做一次决定。
改后台管理接口还要跑 `tests/api/test_admin_console.py`：越权 401/403、字段白名单、角色护栏与事件状态收敛都在那一处守着。
改后台外壳或菜单还要跑 `src/layouts/AdminLayout.spec.ts`：那里钉住「侧边栏只含管理菜单、用户端入口不出现」，回归时最容易把 `/admin` 又挂回 `AppLayout`。

`.github/workflows/ci.yml` 在 push 与 PR 上跑同一组命令。推送后确认 CI 绿了再继续下一个改动，红着连推等于把信号埋掉。

## 9. 会话隔离

- 分析会话：只拆需求、列影响面，不产出代码。
- 实现会话：按已确认方案写代码。
- 审查会话：换新上下文，只看 diff，查回归、无关改动、越权、接口兼容、历史数据影响。

同一个会话里既改又审，等于没审。

## 10. 代码风格

- 不写 emoji、装饰符号、分割线、标签式排版。
- 注释只写业务约束、坑点、取舍原因。不复述代码，不加作者日期头。
- 命名按团队口语：`plan_version`、`checkin`、`risk_lvl`，不写 `HealthPlanVersionEntityManager`。
- 不新造响应体、不新造日志格式，跟 `app/core` 里现有的走。
- 不无脑包 try/except。只在能给出明确降级或明确业务错误的地方捕获。
- 不加 TODO、占位注释、未要求的功能。
- 计算一律在后端。前端不做风险判断，不自行拼风险文案。

## 11. 提交规范

- 一行说明做了什么，动词开头。不写“与”“以及”堆叠，不用括号补充。
- 例：`补齐计划版本回滚校验`、`修复打卡重复写入`、`调整评估快照字段`。
- 一个提交只做一件事。迁移文件与模型改动必须同一个提交。
