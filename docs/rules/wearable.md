# 可穿戴接入

## 范围

只接华为 Health Kit 一条通道。其他厂商仍只保留 `WearableDataAdapter` 接口形状，不实现真实拉取。

当前只读取基础步数（scope `https://www.huawei.com/healthkit/step.read`）。心率、睡眠属于高阶数据，个人开发者账号无法申请，未审批前不请求、不展示、不伪造；代码里不出现这两个 scope。

## 授权

- 采用 OAuth2 授权码模式。授权页由华为托管，后端只生成一次性随机 state。
- state 是随机值，库里只存 `sha256`，10 分钟过期，回调成功或失败都立即删除；URL 里不携带用户身份，避免把任何 JWT 放进查询参数。
- 回调凭 state 反查 `user_id`，不接受前端传 user_id。
- `code` 只在回调里换一次 token；失败或用户取消都回跳用户端并带可读提示，不把 code/token 写日志。
- access/refresh token 用 Fernet 加密存 `wearable_bindings`，密钥由 `JWT_SECRET` 派生。换 `JWT_SECRET` 等于所有绑定失效，需要重新授权。
- 令牌只在同步时解密，不返回前端、不写审计、不进日志。

## 数据

- `wearable_bindings`：一个用户对一个厂商一条，唯一约束 `(user_id, provider)`。`status` 只表达授权可用性，不表达设备在线。
- 步数按业务时区归日，写入 `health_metric_records`，`metric_code=steps`，`source_type=wearable`，`quality_status=pending`。
- 每日记录的 `measured_at` 固定为业务日结束，重复同步命中同一行并覆盖值，不新增重复记录。
- `steps` 不在 `SNAPSHOT_METRICS` 里，设备读数又是 `pending`，所以步数不进入评估快照；趋势页可以看。
- 解绑只删绑定行与令牌，不删除已同步的指标记录。

## 配置

`HUAWEI_CLIENT_ID`、`HUAWEI_CLIENT_SECRET`、`HUAWEI_REDIRECT_URI`、`HUAWEI_FRONTEND_REDIRECT`、`HUAWEI_SCOPE`、`HUAWEI_API_BASE`、`HUAWEI_WAF_COOKIE`、`HUAWEI_SYNC_DAYS`。

没有 client id/secret 时 `configured=false`，个人信息页显示「未配置」，不出现绑定按钮，也不生成演示绑定或演示数据。

## 回归

- `backend/tests/api/test_huawei_wearable.py`：未配置、未绑定、伪造 state、换 token 加密落库、状态不泄露令牌、步数按日聚合与幂等、403 收敛、解绑。
- `backend/tests/unit/test_runtime_config.py`：缺向量依赖时拒绝 bge、启动回落 keyword。
- 前端 `ProfileView.spec.ts`：未配置/未绑定/已绑定三种状态与回调提示。