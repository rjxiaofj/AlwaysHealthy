# 2026-12-19 全栈红队测试与四轨道并行安全加固

## 背景

针对 AlwaysHealthy 执行全栈只读红队安全测试（RT-1 认证与越权、RT-2 后台/运行时/知识库/文件、RT-3 高危熔断/医疗红线/规则引擎/工作流、RT-4 前端安全/可穿戴/计划状态机/部署），共实测确认去重后 **1 Critical / 18 High / 16 Medium / 18 Low / 4 Info** 项发现，并按四条 100% 文件互斥的轨道并行完成加固与三层验证。

## 核心加固项

1. **认证、令牌、启动配置与部署（`eb90ef6`）**
   - 生产环境统一规范 `ENV`/`APP_ENV`（不区分大小写），强制 `JWT_SECRET` 长度至少 32 字节并拒绝空串与公开占位值，拒绝公开管理员邀请码与 `CORS_ORIGINS=*`。
   - Refresh Token 改为原子条件 `UPDATE` 轮换，消除并发一换多竞态。
   - JWT 强制 `exp`/`iat`/`sub`，畸形 `sub` 返回 401；补齐停用账号登录/刷新与错误管理员邀请码审计；登录用户名剥离换行控制符；登录失败 10 次触发锁定并将 Argon2 移入线程池。
   - `ensure_profile` 落库提交避免新用户档案 ID 漂移；SQLite 开启 `PRAGMA foreign_keys=ON`；前后端 Dockerfile 切换非 root 用户；清理模板中的公开管理员邀请码与弱默认凭据。
2. **后台管理、运行时配置、知识库与文件解析（`69cdba5`）**
   - 知识库 `source_id` 全部入口统一正则校验、拒绝 Windows 保留设备名与目录逃逸；`applicable_population` 纳入 `---` 拦截；`original_url` 限定 `http(s)://`；`update_source` 异常回滚原文件；frontmatter 改为行锚定切分并容错跳过损坏文件；向量通道 `_sync` 清理已停用/删除旧切片。
   - 运行时 `base_url` 增加 SSRF 校验（拦截本机/私网/云元数据 IP，保留 `ALLOW_PRIVATE_LLM_BASE_URL` 开关），`LLMClient` 关闭重定向；模型 `id` 限制长度与字符并在锁内原子写配置。
   - 模型卡片 CRUD 纳入后台审计清单与 CSV 导出；`_csv_cell` 拦截前导空白/`\t`/`\r` 公式注入；最后管理员校验原子化；审计日期严格校验 `YYYY-MM-DD` 返 422。
   - Office 文件准入增加 ZIP 压缩炸弹与结构校验、PDF 尾标记校验；体检 `birth_date` 实日期解析拒未来日期、`occupation` 限长 64；预览响应加 `X-Content-Type-Options: nosniff`；聊天带图限数并在流结束 `finally` 清理临时图片。
3. **临床高危熔断、医疗红线、规则引擎与工作流（`b19a1e9`）**
   - 高危熔断对输入做 NFKC 与标点/零宽字符归一化，扩充临床急症与心理危机口语变体与同现组合，并接入血压/血糖/血氧危急数值直检；`metabolic.yaml` 补齐严重低血糖高危规则；`data_collector` 补齐血氧抽取；`profile_validator` 与 `rule_matcher` 拒 `NaN`/`Infinity`。
   - 规则引擎正式执行 `excluded_conditions`（医生限制活动、非空腹采血）；五维全「信息不足」禁止兜底「保持当前习惯」与生成 14 天计划。
   - 确认卡补答与计划修改反馈均过安全熔断；`final_check` 只扫本轮用户输入与反馈，不扫上轮助手回复，命中紧急事件去重落库 `EmergencyEvent`。
   - 扩展医疗后置护栏覆盖中文数词剂量、停换减药与诊断变体，全量接入 `assess`、`consult`（含无检索片段分支）、`meal_plan` 与 `plan_validator`（含过敏原与断食/极限运动拦截）；提示词用 `<untrusted_data>` 隔离外部数据。
   - `resume_run` 校验 `approval_type`/`business_id`/`version_id` 与 `run.meta` 一致；图节点延迟至 `validate_plan` 通过后再落草稿；`adjust_node` 不再节点内直写库；`run.meta["error"]` 脱敏；SSE 递归过滤嵌套内部键。
4. **越权隔离、计划状态机、可穿戴门禁、输入上限与前端重定向（`687ba71`、`89198f4`、`d6c67a4`）**
   - `POST /tasks/{task_id}/taste-feedback` 补齐 `plan_repo.task_of` 用户归属校验，跨用户与不存在统一 404；身体感受反馈 `plan_id` 补齐归属校验。
   - `approve` 校验 `plan.status` 与 `plan_validator.validate`，阻断脏草稿生效与已取消计划复活；`cancel` 收敛未决草稿与调整记录；`patch_task`、`shift`、`replace_day_meals` 补齐状态机、日期校验与 `confirmed_at`。
   - 手动指标录入强制 `source_type="manual"`、`quality_status="valid"` 并剥离保留键；已确认设备读数再次回传改值时重置 `pending` 并清确认凭据；去重纳入 `provider`；蓝牙限标准 GATT 三类指标；`pending_metrics` 落实时间窗过滤；趋势/报告/Agent 统计排除未确认设备读数；华为回调日志清洗换行与截断。
   - 补齐请求 Schema 文本长度与字典大小上限；修复 `frontend/src/utils/redirect.ts` 反斜杠与控制字符开放重定向绕过；修复 `change_card_service.diff_tasks` 合并计数口径。

## 验证结果

- 后端全量 `pytest`：**1,400 passed**（含契约测试、四份新增红队套件与全链路 E2E）。
- 前端三项验证：`npm test`（38 文件 431 passed）、`npm run type-check`（0 错误）、`npm run build`（通过）。
