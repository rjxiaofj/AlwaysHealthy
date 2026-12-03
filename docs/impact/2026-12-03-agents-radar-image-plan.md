# 2026-12-03 管理端 Agent 独立配置 / 首页雷达图 / 助手图片与命名 / 计划页重构

## 一、改动范围与必要性

### 1. 管理端：检索通道默认 BGE + Agent 独立模型端点

现状：`runtime_config` 只允许改 `llm_model / llm_api_key / embedding_backend` 三个全局字段；`AGENT_NAMES` 只回显加载状态，看不到中文名，也无法修改；前端 Runtime 面板只列名字与「已加载/未加载」。

需求：检索通道默认 BGE-M3 + Chroma；Agent 清单显示中文；每个 Agent 可独立配置网址(base_url)、模型名、api_key、温度、超时并实际生效（不填继承全局）。

改动文件：
- `backend/app/core/runtime_config.py`：新增 `agents` 分区持久化（与全局字段共用 `runtime_config.json`），`snapshot()` 增加 agents，新增 `agent_override()` / `set_agent()` / 校验。
- `backend/app/integrations/llm_client.py`：`complete/try_complete` 增加 `agent` 参数，按 Agent 覆盖 base_url/model/key/temperature/timeout。
- `backend/app/agents/risk_assessment.py`、`backend/app/services/document_parser.py`：调用点传 `agent` 名。
- `backend/app/services/admin_service.py`：`AGENT_NAMES` 升级为带中文名/说明/分组的注册表；`agent_status` 返回配置；新增 `set_agent_config`。
- `backend/app/schemas/admin.py`：新增 `AgentConfigPatchIn`。
- `backend/app/api/v1/endpoints/admin.py`：`GET /admin/agents` 扩展返回；新增 `PATCH /admin/agents/{name}`。
- `backend/app/services/graph_service.py`：节点调用传 Agent 名（assess/consult/chat）。
- `backend/.env`、`deployment/.env`、`deployment/docker-compose.yml`：`EMBEDDING_BACKEND` 默认改 `bge`；补 `VISION_*`（豆包）。
- 前端 `AdminView.vue`：Runtime 面板 Agent 清单改为中文卡片 + 编辑弹窗；`api/index.ts`、`api/types.ts` 同步。

公共方法依赖：`runtime_config.snapshot/set_and_persist`、`LLMClient.complete/try_complete`、`admin_service.agent_status`。

受影响旧模块：模型调用全链（风险评估/咨询/闲聊/文书结构化）、后台 Runtime 面板、契约测试 `test_frontend_types`、`test_runtime_config`、`test_admin_console`。

权限与数据范围：`PATCH /admin/agents/{name}` 依赖 `admin_user`；写入不记 key 明文，只记改了哪些字段；不改任何用户数据查询。

### 2. 用户端首页：五维风险雷达图 + 悬浮信息

现状：`DashboardView` 五维用 5 张 tile 平铺，看不到整体形状。

需求：五边形雷达图，鼠标悬浮看维度信息。

改动文件：新增 `frontend/src/components/RadarChart.vue` + `radarGeometry.ts`（纯函数可测）；`DashboardView.vue` 替换五维 tile 区。等级→分值映射在前端只做展示，不重算风险。

### 3. 智能助手：会话按首句命名 + 支持发图

现状：会话标题固定「新的健康对话」；输入只有 textarea。

需求：首条消息落地后按用户输入生成标题；输入框可附图片，图片走豆包多模态识别后进入对话。

改动文件：
- `backend/app/services/conversation_service.py`：新增 `ensure_auto_title`（首条用户消息生成标题）；`list_conversations` 保持。
- `backend/app/services/graph_service.py`：`start_run` 存首条消息后调用 `ensure_auto_title`；`start_run` 增加 `image_ids` 参数，图片先经 `vision` 转文字拼进 content。
- `backend/app/schemas/chat.py`：`MessageIn` 增加 `image_ids: list[UUID]`。
- `backend/app/api/v1/endpoints/conversations.py`：流式接口透传 image_ids；新增图片上传/读取沿用 `file_service`（体检资料复用同一存储）。
- `backend/app/core/config.py`：补 `vision_*`（已存在，确认豆包 base_url）。
- 前端 `ChatView.vue`：输入区加图片选择/预览/删除；`api/index.ts` 加图片上传；`streamMessage` 传 image_ids。

权限与数据范围：图片按 `user_id` 隔离，只能引用本人上传的文件。

### 4. 用户端健康管理：计划页可读性重构

现状：计划详情只有一段文字 + 按日期平铺任务，无总览、无分组、任务描述单薄。

需求：加计划总览（目标/覆盖维度/注意事项/依据来源）、任务按天分组更清晰、任务展示时间/时长/完成标准/具体做法。

改动文件：
- `backend/app/agents/plan.py`：任务模板补 `steps`（具体做法分步）与更细的描述；`build` 输出 `dimensions`（覆盖维度中文名）、`cautions`、`basis`、按星期分布的概览统计。
- `backend/app/services/plan_service.py`：`detail` 透出 content 的 overview 字段到 `PlanOut`。
- `backend/app/schemas/plan.py`：`PlanOut` 增加 `goal / cautions / basis / dimensions`（从当前版本 content 取）。
- 前端 `PlansView.vue`：重构详情区，加总览卡、按周/日分组、任务卡展示 steps；`planLogic.ts` 增加分组与统计纯函数 + 测试。

回归用例：`test_plan_generation`、`test_features::test_nh_04`、`PlansView.spec`、`ChatView.spec`、`test_frontend_types`、`test_admin_console`、`test_runtime_config`。

## 二、大动脉问询回答

- 认证与令牌（`security.py`/`deps.py`）：不改。Agent 配置接口沿用 `admin_user`。
- 用户数据隔离：会话标题生成只用 `conversation.user_id`；图片引用校验 `file_assets.user_id`。不加跨用户查询。
- 高危识别/规则引擎/计划校验：不改逻辑，仅补计划 content 的展示字段，不改校验。
- 运行时配置（`runtime_config.py`、模型参数改接口）：本改动直接扩展它，风险最高的一处。改为「整份校验后落盘」，Agent 覆盖只在调用期读取，不改变热生效路径，失败不留下半截配置。
- 后台外壳与菜单：不改外壳，仅 Runtime 面板内容。

## 三、实现要点

1. `runtime_config.json` 从「纯 str 字典」扩为「str 字段 + agents 子字典」，读取时向后兼容旧文件，写入时合并。
2. Agent 覆盖为空字段一律回退全局，避免「改了一半」导致某个 Agent 无密钥。
3. 图片识别失败（豆包不可用）时对话继续，正文附「图片未识别」说明，不假装读过（沿用项目「数据不足即信息不足」口径）。
4. 会话命名只在标题仍为默认值时触发一次，用户手动命名不被覆盖（当前无手动改名入口，留 `title` 判空）。
