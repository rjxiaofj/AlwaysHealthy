# 华为 Health Kit 接入与 Docker 同步

日期 2026-12-01。性质：用户明确要求开始做华为手表绑定，并同步更新 Docker；这条改动推翻了 `AGENTS.md` 第 2 节原先“不接真实可穿戴厂商接口”的约定，先改规则再改代码。

> 历史记录，不是现行口径。文中「只接华为 Health Kit 一条通道」已被后续改动推翻：设备来源现分华为 / 小米 / 蓝牙 / 文件导入四类，设备台账拆到 `wearable_devices`，读数需用户逐日确认才进评估快照。现行规则见 `AGENTS.md` 第 2 节与 `docs/rules/wearable.md`。本文保留当时的决策过程，不改写。

## 范围与边界

- 只接华为 Health Kit 一条通道，其他厂商仍只保留 `WearableDataAdapter` 接口形状。
- 只读取用户已授权的基础步数（`https://www.huawei.com/healthkit/step.read`）。心率、睡眠属于高阶数据，个人开发者账号无法申请，当前不请求、不展示、不伪造；读取通道留适配位置。
- 设备读数一律 `quality_status=pending`，进入指标表但不进入评估快照（`repositories/health.py::_counting_for_assessment` 已有过滤）。
- 没有 `HUAWEI_CLIENT_ID/SECRET` 时接口返回“未配置”，不生成演示绑定、不生成演示数据。
- 华为 access/refresh token 用 Fernet 加密后存库，密钥由 `JWT_SECRET` 派生；不写日志、不进审计、不回前端。

## 改动文件

后端：

- `app/core/config.py`：华为客户端、回调地址、scope、API 地址、同步窗口配置。
- `app/core/crypto.py`：新增令牌加解密，密钥由 `JWT_SECRET` 派生。
- `app/db/models.py`：新增 `wearable_bindings` 与 `wearable_oauth_states`，一个用户一个厂商一条绑定，OAuth state 只存哈希。
- `migrations/versions/5c7f9a1e4b20_可穿戴绑定.py`、`9d2e8b3a6c41_可穿戴授权状态.py`：建表、唯一约束与索引。
- `app/integrations/huawei_health.py`：OAuth2 授权码、刷新令牌、数据采集器查询/创建、步数采样集分页读取、纳秒时间戳与 `steps_delta` 归一。
- `app/services/wearable_service.py`：授权链接、回调换 token、状态、解绑、同步步数；按业务日期聚合每日步数并幂等覆盖。
- `app/api/v1/endpoints/wearables.py`：`GET /wearables/huawei`、`GET /wearables/huawei/authorize`、`GET /wearables/huawei/callback`、`POST /wearables/huawei/sync`、`DELETE /wearables/huawei`。
- `app/api/v1/router.py`：注册路由。
- `app/tools/metrics.py`：新增 `steps` 指标（不进评估快照）。
- `requirements.txt`：新增 `cryptography`。
- `app/core/runtime_config.py`、`app/tools/knowledge_base/retriever.py`：`bge` 在缺依赖时拒绝切换并在启动时回落 keyword，修掉容器反复重启。

前端：

- `src/api/types.ts`、`src/api/index.ts`：绑定状态类型与五个接口。
- `src/views/ProfileView.vue`：华为卡片改为真实状态（未配置/未绑定/已绑定/同步/解绑），只在已配置时显示绑定按钮。
- `src/views/TrendsView.vue`：指标列表补“步数”。

部署：

- `deployment/docker-compose.yml`：华为环境变量透传。
- `deployment/.env.example`、`backend/.env.example`：华为配置模板。
- `README.md`：华为接入前提、回调地址、scope 审批与 Docker 重建说明。

## 公共方法依赖

- `WearableReading` 与 `WearableDataAdapter`：字段口径与质量状态仍由既有适配层约束。
- `wearable_service.sync`：唯一写设备读数的入口；按 `user_id + metric_code=steps + source_type=wearable + measured_at` 更新，不新增重复行。
- `AppError`/`Conflict`：配置缺失、未绑定、令牌失效都走现有错误体，不新造响应格式。
- `runtime_config.set_and_persist`：增加依赖探测后再持久化；启动加载时对不可用的 `bge` 回落。

## 受影响旧模块

- 指标表：多出 `steps` 记录，`quality_status=pending`，不进评估快照；趋势图新增一个指标。
- 评估、计划、打卡、提醒：不读 `steps`，口径不变。
- 后台运行时配置：切 `bge` 前探测依赖，失败返回 409 中文提示；已落盘的不可用配置在启动时被忽略。
- Docker：新增 Python 依赖与华为环境变量；数据迁移由启动命令自动执行。

## 权限与数据范围检查

1. 五个接口全部依赖 `current_user`，绑定查询按 `user_id + provider`。
2. 回调只接受带一次性随机 state 的跳转，state 在 `wearable_oauth_states` 里只存 `sha256`，10 分钟过期、用过即删；URL 不携带用户身份，不接受前端传 user_id。
3. 令牌加密存储，接口只返回状态、scope、到期时间、最近同步时间，不返回 token。
4. 解绑删除本人绑定行；同步只写本人指标。
5. 后台不新增任何健康字段，华为配置只进环境变量，不回显 secret。
6. Docker 环境变量不写进仓库 `.env`，只写 `.env.example`。

## 回归用例

- 新增：W-HW-01 未配置时 authorize 返回 409 且不带 URL；W-HW-02 未绑定查状态返回 bound=false；W-HW-03 state 过期/伪造被拒；W-HW-04 回调换 token 成功写入加密令牌；W-HW-05 同步步数按天聚合且重复同步不翻倍；W-HW-06 解绑后状态回到未绑定；W-HW-07 他人回调 state 不能绑到当前用户。
- 新增：CFG-BGE-01 缺依赖切 bge 返回 409，不落盘；CFG-BGE-02 启动读到不可用 bge 时回落 keyword。
- 关联：RT-05 数据范围；NH-04 计划链路；评估快照不因 pending 设备读数变化。
- 部署：docker compose build/up 后 `/health/live` 200、`alembic upgrade head` 到新版本、用户端 8085 与管理员端 8086 可访问。

## 实施结果

- 后端全量 pytest 449 passed；前端 vitest 268 passed、type-check/build 通过，totalJs 112.9 kB 在 115 kB 预算内。
- 迁移在临时 SQLite 与容器里的 Postgres 都到 `9d2e8b3a6c41`；`wearable_bindings` 与 `wearable_oauth_states` 已建。
- Docker 首次构建卡在 `pypi.org` 连接超时，后端 Dockerfile 增加 `PIP_INDEX_URL` 构建参数并默认清华源，compose 与 `.env.example` 同步；重建后三个容器 healthy，8085/8086/8087 均可访问。
- 容器启动不再加载旧的 bge 配置：`runtime_config.json` 不进入镜像，缺依赖时启动回落 keyword，后台再切 bge 返回 409。
- 真实华为联调未做：没有 App ID/Secret 与已审批 scope，OAuth 换 token 与步数读取用假客户端覆盖。拿到凭据后填 `HUAWEI_CLIENT_ID`、`HUAWEI_CLIENT_SECRET`、`HUAWEI_REDIRECT_URI`，重建后端并确保回调地址与华为开发者联盟登记值一致。