# 可穿戴接入

## 范围

设备来源分四类，各走各的通道，不互相冒充：

| 来源 | provider | 通道 | 当前状态 |
|---|---|---|---|
| 华为官方 | `huawei` | Health Kit 云侧 OAuth2 | 已实现，只读基础步数 |
| 小米 | `xiaomi` | 小米运动健康云接口 | 只留 `WearableDataAdapter` 实现与配置项，未配置不出按钮 |
| 蓝牙标准设备 | `bluetooth` | Web Bluetooth，标准 GATT | 体重秤 `0x181D`、心率带 `0x180D`、血压计 `0x1810` |
| 文件导入 | `file` | 厂商数据副本或导出包 | 按 `measured_at` 去重进同一条落库通道 |

不接任何厂商私有蓝牙协议。GitHub 上基于华为账号 ID 作配对密钥的第三方方案不引入：手表同一时刻只能连一个应用，会跟官方 App 抢蓝牙，浏览器侧也没有现成实现。

华为高阶数据（心率、睡眠、血压、体重）需要企业资质，个人开发者账号申请不到；未获审批前不请求、不展示、不伪造，代码里不出现这些 scope。

## 表结构

两张表，不要合并：

- `wearable_bindings`：只装 OAuth 凭证。一个用户对一个云侧厂商一条，唯一约束 `(user_id, provider)`，`provider` 只取 `huawei` / `xiaomi`。`access_token_enc`、`refresh_token_enc` 非空；`status` 只表达授权可用性，不表达设备在线。
- `wearable_devices`：装设备台账，四类来源都进这张表。字段 `user_id`、`provider`、`device_name`、`device_model`、`external_id`、`status`（待授权/已连接/已暂停/已解绑）、`capability`（steps/heart_rate/sleep/weight/blood_pressure 数组）、`last_sync_at`、`last_error`。

分表的理由：`access_token_enc` 在 `wearable_bindings` 上是 NOT NULL，蓝牙设备与文件导入没有令牌，塞不进去。硬塞就得让令牌列可空，那等于给「无令牌也能插一行」开口子。

## 授权（华为）

- 采用 OAuth2 授权码模式。授权页由华为托管，后端只生成一次性随机 state。
- state 是随机值，库里只存 `sha256`，10 分钟过期，回调成功或失败都立即删除；URL 里不携带用户身份，避免把任何 JWT 放进查询参数。
- 回调凭 state 反查 `user_id`，不接受前端传 `user_id`。
- `code` 只在回调里换一次 token；失败或用户取消都回跳用户端并带可读提示，不把 code/token 写日志。
- access/refresh token 用 Fernet 加密存 `wearable_bindings`，密钥由 `JWT_SECRET` 派生。换 `JWT_SECRET` 等于所有绑定失效，需要重新授权。
- 令牌只在同步时解密，不返回前端、不写审计、不进日志。

小米同构：OAuth2 授权码、state 一次性、令牌加密、配置项缺失时 `configured=false`。

## 端点

四组来源各自独立，前端不假设「一个接口能覆盖全部厂商」。

华为（云侧 OAuth2）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/wearables/huawei` | 授权状态。返回 `configured`/`bound`/`scope`/`last_sync_at`，不返回令牌 |
| GET | `/wearables/huawei/authorize` | 生成一次性 state 并回跳华为授权页 |
| GET | `/wearables/huawei/callback` | 接收授权码换 token，加密落 `wearable_bindings`，回跳用户端 |
| POST | `/wearables/huawei/sync` | 拉步数，按业务日归并写入 `health_metric_records`，`quality_status=pending` |
| DELETE | `/wearables/huawei` | 解绑并删令牌，不动已同步的指标记录 |

小米（骨架，配置齐了才可用）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/wearables/xiaomi` | 与华为同构，未配置时 `configured=false`，前端不出现按钮 |
| GET | `/wearables/xiaomi/authorize` | 同构的授权入口；`XIAOMI_*` 缺失时直接返回未配置错误 |

蓝牙与文件导入：

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/wearables/bluetooth/ingest` | 浏览器读到的一条标准 GATT 读数，按 `measured_at` 去重后落库 |

设备台账（四类共用）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/wearables/devices` | 当前用户的设备清单，可按 `provider` 过滤；含 `capibility` 能力标签 |
| DELETE | `/wearables/devices/{device_id}` | 移除设备台账行，不删已同步读数 |
| GET | `/wearables/pending` | 近 30 天待确认读数，逐条列给趋势页 |
| POST | `/wearables/pending/{metric_id}/confirm` | 单条确认，转 `user_confirmed` 并记 `verified_by_user_id`/`verified_at`；凭据一次性消费 |

`GET /wearables/devices` 与 `GET /wearables/pending` 是趋势页数据来源；个人中心不再请求任何 `/wearables/*`。

## 蓝牙

- 只走 Web Bluetooth，只在桌面 Chrome/Edge 与 Android Chrome 上提供。iOS Safari、微信内置浏览器、Firefox 没有这个 API，前端先 `navigator.bluetooth` 能力检测，不支持就隐藏入口，不放假按钮。
- 只接三类标准 GATT 服务：`0x181D` 体重秤、`0x180D` 心率带、`0x1810` 血压计。不接任意手环的自定义服务。
- 配对不经后端，浏览器直接连设备；读到的值走 `POST /wearables/bluetooth/ingest`，后端按 `measured_at` 去重后写 `health_metric_records`，`source_type=wearable`、`provider=bluetooth`、`quality_status=pending`。
- 蓝牙设备不需要令牌，因此不进 `wearable_bindings`，只进 `wearable_devices`。

## 数据

- 步数按业务时区归日，写入 `health_metric_records`，`metric_code=steps`，`source_type=wearable`，`quality_status=pending`。
- 每日记录的 `measured_at` 固定为业务日结束，重复同步命中同一行并覆盖值，不新增重复记录。
- 设备读数一律 `pending`，不直接进评估快照。用户在趋势页逐日确认后转 `user_confirmed`，落 `verified_by_user_id`、`verified_at`，这时才进快照。
- 确认动作绑定 `user_id + 指标记录ID + 业务日期 + 操作类型`，一次性消费。不提供「全部确认」，避免把用户没看过的数据直接放行。
- `steps` 不在 `SNAPSHOT_METRICS` 里，即使确认也不参与风险判定，只在趋势页展示。
- 未确认读数在趋势图上以虚线或灰色呈现，标注「未参与评估」。
- 解绑只删绑定行与令牌，不删除已同步的指标记录。

## 配置

华为：`HUAWEI_CLIENT_ID`、`HUAWEI_CLIENT_SECRET`、`HUAWEI_REDIRECT_URI`、`HUAWEI_FRONTEND_REDIRECT`、`HUAWEI_SCOPE`、`HUAWEI_API_BASE`、`HUAWEI_WAF_COOKIE`、`HUAWEI_SYNC_DAYS`。

小米：`XIAOMI_CLIENT_ID`、`XIAOMI_CLIENT_SECRET`、`XIAOMI_REDIRECT_URI`、`XIAOMI_API_BASE`、`XIAOMI_SCOPE`。

没有对应 client id/secret 时 `configured=false`，页面显示「未配置」，不出现绑定按钮，也不生成演示绑定或演示数据。蓝牙不需要配置项，但仍受浏览器能力检测约束。

## 回归

- `backend/tests/api/test_huawei_wearable.py`：未配置、未绑定、伪造 state、换 token 加密落库、状态不泄露令牌、步数按日聚合与幂等、403 收敛、解绑。
- `backend/tests/api/test_wearable_devices.py`（10 项）：蓝牙回传建台账且不建 binding、同设备重复回传复用一行并合并能力标签、同分钟覆盖不新增、未知指标与超界值 422、设备清单只给本人、删设备不动已同步读数、跨用户删 404。
- `backend/tests/api/test_wearable_confirm.py`（9 项）：`pending` 不进快照、确认后进快照、确认落 `verified_by_user_id` 与 `verified_at`、确认后从待确认清单消失、连点不改写确认时刻、跨用户确认 404、手动录入的指标拒绝确认、路由表里不存在批量确认端点。
- `backend/tests/unit/test_runtime_config.py`：缺向量依赖时拒绝 bge、启动回落 keyword。
- 前端 `TrendsView.spec.ts`（10 项）：四类来源并列、华为未配置/已配置/已绑定、小米未配置时显示缺哪个变量、待确认读数逐条确认、设备清单按来源过滤、蓝牙不支持时不假装成功。
- 前端 `ProfileView.spec.ts`：华为卡迁走后个人中心不再请求 `/wearables/huawei`，设备接入只在趋势页出现。

## 落库注意

`confirm_metric` 只在 `quality_status == pending` 时改状态，重复确认不改写 `verified_at`。接口层统一按 UTC 序列化 `verified_at`：首次确认是带时区的值，重复确认从 sqlite 取回的是 naive 时间，不归一化的话同一端点两次返回格式不一致。

测试里读确认后的状态要 `session.expire_all()`：`expire_on_commit=False` 加上身份映射，同一个 session 手里的对象会一直返回确认前的旧属性，看起来像「确认没生效」。