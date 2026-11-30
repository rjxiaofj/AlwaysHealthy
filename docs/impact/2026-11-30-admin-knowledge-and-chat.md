# 后台知识库管理、后台外壳去说明卡、助手闲聊

## 背景

三条独立问题落在同一轮改动里：

1. 管理端只能看到知识库 chunk 数，看不到资料清单，也不能新增、修改、停用、删除资料。管理员要换一份指南只能登录服务器改文件，与「后台不碰数据库即可运维」的定位不符。
2. 后台每个面板顶部那张大标题卡与「管理员不查看任何人的健康档案、评估或计划」副标题占掉一屏首屏高度，不承载任何操作，也不提供任何状态，属于纯装饰。标题卡里的刷新按钮是唯一有用的元素，但它不该独占一整块卡片。
3. 给助手发「你好」，走的是 consult 节点，检索不到片段就直接回「知识库里没有检索到足够相关的资料」，模型完全没有参与。用户感受是「模型不会聊天」。

## 改动文件

后端：

- `app/services/knowledge_service.py`：知识库文件的增删改查、台账同步、索引重建、审计。
- `app/repositories/knowledge.py`：新增按 source_id 删除台账行。
- `app/tools/knowledge_base/retriever.py`：新增 `reload_retriever`；`_parse_document` 跳过 `effective_status=archived` 的资料。
- `app/integrations/chroma_client.py`：`VectorRetriever.refresh()` 重建 collection 与索引。
- `app/schemas/admin.py`：`KnowledgeSourceIn` 写入模型。
- `app/api/v1/endpoints/admin.py`：六个知识库接口，统一挂 `/api/v1/admin/knowledge/*`。
- `app/main.py`：把 `GraphDeps` 挂到 `app.state.graph_deps`，供索引重建后就地替换检索实例。
- `app/agents/supervisor.py`：新增 `small_talk` 意图识别。
- `app/agents/risk_assessment.py`：新增 `chat` 闲聊回复；`consult` 检索为空且有模型时改为带边界的通用解释。
- `app/graph/nodes.py`：新增 `chat_node`。
- `app/graph/main_graph.py`：注册 `chat` 节点与路由。
- `app/services/graph_service.py`：新增节点文案。

前端：

- `src/api/types.ts`：新增 `AdminKnowledgeList`、`AdminKnowledgeDetail`。
- `src/api/index.ts`：`adminApi` 补六个知识库接口与 `KnowledgeSourcePayload` 类型。
- `src/components/AdminKnowledgePanel.vue`：知识库面板（左清单右表单，搜索/状态筛选/新建/修改/停用/删除/重建索引）。
- `src/views/AdminView.vue`：删掉顶部说明卡，刷新按钮改为紧凑工具行，接入知识库面板（知识库面板自己拉数据，不占首屏十路聚合请求）。
- `src/layouts/AdminLayout.vue`：侧边栏新增「知识库」；顶栏删掉副标题。
- `src/router/index.ts`：新增 `/admin/knowledge` 路由。
- `src/components/AppIcon.vue`：新增 `book` 图标。

测试与文档：

- `tests/api/test_admin_knowledge.py`：权限、字段白名单、写入校验、停用后不入检索、删除。
- `tests/unit/test_supervisor_intent.py`：闲聊与健康问题的分流。
- `tests/contract/test_frontend_types.py`：新接口登记。
- `frontend/src/layouts/AdminLayout.spec.ts`、`src/router/admin-route.spec.ts`、`src/views/AdminView.spec.ts`：菜单与面板断言。
- `docs/rules/admin-console.md`：能力清单补知识库一节。

## 公共方法依赖

知识库写入链路：

`POST /api/v1/admin/knowledge/sources` → `admin_user` 依赖 → `knowledge_service.create_source` → 校验 + `_render` 拼文件 → 写临时文件后 `replace` → `knowledge_service._sync_one` → `knowledge_repo.upsert`（`flush` 后回读行）→ `chat_repo.audit` → `commit` → `_apply_retriever`（端点内）→ `reload_retriever`。

索引重建链路：

`admin_service.reload_retriever`（endpoint 内）→ `_retriever = None` 或 `VectorRetriever.refresh()` → `app.state.retriever` 与 `app.state.graph_deps.retriever` 同步替换。图节点通过 `partial(nodes.xxx, deps=deps)` 持有同一个 `GraphDeps` 实例，因此改字段即生效，无需重建图。

闲聊链路：

`POST /conversations/{id}/messages/stream` → `GraphService.start_run` → `safety` 高危检测 → `supervisor.detect` → `small_talk` → `chat` 节点 → `graph_service._finish` 落库。超时预算走 `workflow_timeout_short`（60 秒），闲聊不占用长链预算。

## 受影响旧模块

- 知识库台账：`sync_sources` 仍是唯一写 `knowledge_sources` 的入口，管理端改文件后复用同一函数，不新增第二套同步逻辑。
- 检索通道：`effective_status=archived` 的资料不再进入索引。现有 14 份资料全部是 `active`，检索结果不变。
- 风险评估解释：`assess_node` 的模型开关从 `deps.use_llm` 改为 `deps.llm.ready`。后台在线换密钥后立即生效，不再需要重启；模型不可用时行为与原来一致（回落确定性文案）。
- 咨询回答：检索命中时回答路径不变；检索为空时才多一条「无资料依据的通用解释」分支，且必须声明没有资料支撑。测试环境密钥为空，仍走原来的固定文案。
- 后台布局：`/admin` 仍挂在 `AdminLayout` 下，不回到 `AppLayout`；顶栏标题保留，只删副标题。
- 前台页面：不动。前台各页的大标题卡承担导航与状态（当前档案版本、最近评估时间），不是纯装饰。

## 权限与数据范围检查

- 六个知识库接口全部依赖 `admin_user`，普通账号与未登录访问分别返回 403 / 401。
- 知识库是平台公共资料，不含任何用户健康字段，因此不受 `user_id` 隔离约束；写入动作全部落 `security_audit_logs`，`resource_id` 写 source_id，`result` 只写 `success` / `fail`（列宽 16）。
- 文件写入路径由服务端从 `settings.knowledge_dir` 与规范化后的 source_id 生成，不接收前端文件名。source_id 必须匹配 `^[A-Za-z][A-Za-z0-9_]{2,63}$`，杜绝 `../` 穿越。
- 删除只删 `knowledge/*.md` 与台账行，不触碰 `storage/` 下的用户文件。

## 回归用例

- A-KB-01 未登录访问 `/api/v1/admin/knowledge/sources` → 401。
- A-KB-02 普通账号访问 → 403。
- A-KB-03 新建资料后：文件存在、台账有行、列表可见、chunk 数大于 0、审计 `create_knowledge_source/success`。
- A-KB-04 非法 source_id（`../x`、`x-1`）→ 422，且目录下不新增文件。
- A-KB-05 正文含单独一行 `---` → 422，文件头不被截断。
- A-KB-06 更新标题后 checksum 变化、import_date 递增、旧正文被替换。
- A-KB-07 停用资料（`effective_status=archived`）后该资料不再出现在检索结果里。
- A-KB-08 删除资料后文件消失、台账行消失、审计留痕。
- U-CHAT-01 「你好」→ `small_talk`；「你好，我血压 150/95」→ `assessment`。
- E-CHAT-01 发「你好」→ 收到非空回复，不再返回「知识库里没有检索到足够相关的资料」。
- R-01 原有 56 项用例全绿（评估、计划、打卡、报告链路不受影响）。