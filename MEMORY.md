# MEMORY

本文件记录每次验证的输入、期望、实际与失败位置。只记事实，不记结论性评价。
维护规则见 AGENTS.md 第 8 节。

## 2026-11-04 首次搭建验证

环境：Windows，Python 3.13.12，Node 22，SQLite 本地库，CHECKPOINTER=memory。

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| U-01 | 规则引擎 39 岁男性 118/76 BMI22.9 睡眠7.5 运动4 | 总体低风险 | 低风险，非紧急 | 无 |
| U-02 | 收缩压 140 舒张压 90 | 心血管中风险并命中 CV_SBP_140 | 中风险，命中两条 140/90 规则 | 无 |
| U-03 | 收缩压 165 舒张压 102 | 心血管高风险，紧急程度需尽快就医 | 高风险，需尽快就医 | 无 |
| U-04 | BMI 23.9 与 24 与 28 | 低 中 高 三档 | 与预期一致 | 无 |
| U-05 | 睡眠时长缺失 | 睡眠维度信息不足，总体信息不足 | 与预期一致，缺失项列出平均睡眠时长 | 无 |
| U-06 | BMI 29 且心理量表缺失 | 总体仍为高 | 高，未被缺失维度拉低 | 无 |
| U-07 | 计划 6 天 | 校验失败并提示 7 到 30 天 | 失败，错误文案正确 | 无 |
| U-08 | 任务完成标准写"按处方每天 20 毫克" | 校验失败 | 失败，命中禁止表述 | 无 |
| U-09 | 文本"胸痛而且喘不上气" | 命中两条高危规则 | 命中 EM_CHEST_PAIN 与 EM_DYSPNEA | 无 |
| U-10 | 文本"最近睡眠不太好" | 不命中 | 空结果 | 无 |
| U-11 | 文本"体重140斤" | 体重 70 公斤 | 首次抽出 140，正则贪婪导致；修正为拒绝 斤 结尾后为 70 | tests/unit/test_data_collector.py 曾失败 |
| A-01 | 注册后重复注册同名 | 409 AUTH_USER_EXISTS | 符合 | 无 |
| A-02 | 刷新令牌使用两次 | 第二次 401 | 符合；曾因 sqlite 无时区比较报 TypeError，已加 as_utc | backend/app/services/auth_service.py |
| A-03 | 无令牌访问 /assessments | 401 AUTH_UNAUTHORIZED | 符合 | 无 |
| F-01 | 描述一串身体数据后发消息 | 返回 confirmation_required，画像确认 | 符合，systolic_bp 150 进入摘要 | 无 |
| F-02 | 确认画像后恢复 | 生成评估与计划草稿，再次要求确认 | 符合，plan_id 与 version_id 返回 | 无 |
| F-03 | 确认计划后恢复 | run_completed，计划 active，报告落库 | 符合，计划 active，报告 1 份 | 无 |
| F-04 | 同一任务同一天打卡两次 | 返回同一条记录，状态更新 | 符合，第二次 status 改为 partial | 无 |
| F-05 | 用户 B 读取用户 A 的计划 | 404 且不含内容 | 符合 | 无 |
| F-06 | 输入"现在突然胸痛，喘不上气" | 直接紧急提示，不进入普通流程 | 符合，回复含 120 与急诊 | 无 |
| F-07 | 计划确认后访问提醒 | 至少一条今日任务提醒 | 4 条 | 无 |
| M-01 | alembic upgrade head | 建表成功 | 成功；首次生成时 Text 未加前缀导致 NameError，已改 sa.Text | migrations/versions/ebfa31c139b9_initial_schema.py |
| M-02 | downgrade base 后再 upgrade head | 可重复执行 | 成功 | 无 |
| B-01 | 前端 vite build | 构建成功 | 成功，echarts 按需引入后主包体积下降 | 无 |
| B-02 | vue-tsc --noEmit | 无类型错误 | 无输出 | 无 |
| S-01 | uvicorn 启动并访问 / 与 /health/live | 200，返回前端页面 | 符合 | 无 |

汇总：`pytest` 56 项通过，前端类型检查通过，构建通过。

## 2026-11-04 用例按编号重组

把原来混在 `tests/api/test_flow.py` 的流程用例按 docs/impact 的编号拆开，公共流程片段移到 `tests/helpers.py`。

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| NH-02 | 档案填 1990-01-01 女 165 60 | BMI 22.0，版本递增 | 符合 | 无 |
| NH-03 | 只有身高体重后发起评估 | 总体信息不足，不是低风险 | 符合；初版断言写成了中或高，属用例错误 | tests/api/test_features.py 曾失败 |
| NH-03 | 补睡眠运动盐摄入吸烟与收缩压 150 | 总体中或高风险，五维齐全 | 高 | 无 |
| NH-04 | 计划确认后同日打卡两次 | 同一条记录，状态更新为 partial | 符合 | 无 |
| NH-04 | 计划调整一次 | 生成 2 号草稿，1 号保持 active | 符合 | 无 |
| NH-05 | 收缩压 148 132 128 分三天录入 | 趋势 3 点，latest 128，change -20 | 符合；首次三条同一时间戳导致顺序不定 | tests/api/test_features.py 曾失败 |
| NH-05 | 收缩压录入 400 | 422 拒绝 | 符合 | 无 |
| NH-06 | 报告详情与导出 | 含章节与免责说明，导出为 markdown | 符合 | 无 |
| NH-07 | 计划生效后访问提醒 | 至少一条 task_due，标记已读成功 | 符合 | 无 |
| RT-01 | 两次评估后按 page_size 1 翻页 | total 2，两页 id 不同 | 符合 | 无 |
| RT-02 | 调整后比对版本列表与详情 | 两边一致，active 版本等于 current_version_id | 符合 | 无 |
| RT-03 | 生成报告后改体重与腰围 | 历史报告内容不变 | 符合 | 无 |
| RT-04 | 连续访问提醒三次并标记已读 | 条数与 id 不变，read_at 有值 | 符合 | 无 |
| RT-05 | 用户 B 读用户 A 的计划任务报告会话 | 全部 404 RESOURCE_NOT_FOUND | 符合 | 无 |
| RT-05 | 无令牌访问业务接口 | 401 AUTH_UNAUTHORIZED | 符合 | 无 |
| E2E-01 | 注册到画像确认计划确认到报告 | 五维评估 active 计划 assessment 报告 | 符合 | 无 |
| E2E-02 | 计划生效打卡后取周期总结 | 完成数至少 1，完成率大于 0 | 符合 | 无 |
| E2E-03 | 高危文本 | 无 confirmation，含 120 与急诊，无评估与计划 | 符合 | 无 |
| E2E-04 | 两次中断两次恢复 | 评估计划报告各一条，重复确认计划返回 409 | 符合 | 无 |

## 2026-11-04 补 P0 缺口

对照 FDE 1.5.1 与 9.2 的页面清单，补四处未落地的功能。影响分析见 `docs/impact/2026-11-04-completion-gaps.md`。

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| NH-08 | 先授权健康数据处理再撤回 | 两条记录都在，最近一条为 revoked | 符合，标签回填为健康数据处理 | 无 |
| NH-08 | 提交 consent_type 为 ad_targeting | 422 | 符合 | 无 |
| NH-09 | 设备读数 quality_status 为 pending | 不进入评估快照 | 符合 | 无 |
| NH-09 | 设备读数 quality_status 为 verified | 进入评估快照 | 符合 | 无 |
| NH-09 | 单位与指标定义不符 | 构造时报错 | 符合，bpm 与 kg 混用被拒 | 无 |
| NH-10 | 测量时间写成三天后 | 422 INVALID_HEALTH_DATA | 符合；改动前是 500 INTERNAL_ERROR | app/services/tracking_service.py 曾抛裸 ValueError |
| NH-11 | 用错误密码登录 | 写一条审计，结果为 fail | 符合，审计里没有密码 | 无 |
| S-02 | 启动服务访问 / 与 /health/live | 200 | 符合 | 无 |
| S-03 | 登录后取周期总结 | 返回周期、完成率、提示 | 符合，任务 3 项完成 0 | 无 |
| S-04 | 提交身体感受反馈 | 200 并落库 | 符合 | 无 |
| S-05 | 未带令牌访问 /api/v1/plans | 401 | 符合 | 无 |
| B-03 | 前端类型检查与构建 | 无错误 | 通过，ProfileView 产物 13.08 kB | 无 |
| NH-09 | 同一适配器连续拉取两次 | 第二次写入 0 条 | 符合 | 无 |
| B-04 | 顶部提醒入口点击 | 进入健康首页查看未读 | 改动前跳到个人中心，那里没有提醒列表 | frontend/src/layouts/AppLayout.vue |
| M-03 | 初始迁移是否含授权与审计表 | 建表语句齐全 | 符合 | 无 |
| RT-02 | 先生效一份计划再生效第二份 | 旧计划与其版本都不再是 active | 改动前旧计划状态变了但版本仍是 active | app/services/plan_service.py |

汇总：`pytest` 69 项通过。

## 2026-11-04 部署配置

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| D-01 | 解析 docker-compose.yml | 四个服务三个命名卷 | 符合，日志锚点复用正常 | 无 |
| D-02 | 核对 compose 变量与环境示例 | 变量都有声明 | 符合，八个变量齐全 | 无 |
| D-03 | 下载 Docker Desktop 安装包 | 623MB | 六分钟到 13MB，代理限速，已提供续传脚本 | E:\Docker\installer |
| D-04 | 检查安装条件 | 可静默安装 | 当前会话非管理员，wsl.exe 被安全策略拦截 | 未执行安装 |
| D-05 | 核对 compose 变量与环境文件 | 八个变量都能取到 | 改动前 env 带 BOM，`POSTGRES_PASSWORD` 键名被污染 | deployment/.env |
| D-06 | 校验下载到的安装包 | 官方签名有效 | 签名 Valid，签发者 Docker Inc，版本 4.98.0.245422，623748528 字节 | 无 |
| D-07 | 用 ParseFile 解析四个 ps1 | 语法通过 | 报错，文件是无 BOM 的 UTF-8，5.1 按 GBK 解码吃掉了引号 | deployment/scripts |
| D-08 | 单独跑 fetch-installer.ps1 | 已下完时跳过 | 改动前会拿 416 后抛下载失败；curl 进度写 stderr 也会被 Stop 打断 | deployment/scripts/fetch-installer.ps1 |
| D-09 | docker 不在 PATH 时跑 start.ps1 | 明确报错 | 改动前 `$LASTEXITCODE` 为空会被当成成功 | deployment/scripts/start.ps1 |
| D-10 | prod 用默认密钥构造 Settings | 拒绝启动 | 已拦截；dev 与显式密钥两条分支正常 | 无 |
| M-04 | 临时库执行 upgrade head | 28 张表 | 符合，27 张业务表加 alembic_version | 无 |
| M-05 | 同一库执行 downgrade base | 只剩 alembic_version | 符合，无残留表 | 无 |
| M-06 | 降级后再 upgrade head | 可重复升降 | 符合 | 无 |
| M-07 | alembic check 比对模型与迁移 | 无差异 | 输出 No new upgrade operations detected | 无 |
| M-08 | Postgres 上 upgrade head 到 downgrade base 再 upgrade | 可重复升降 | 符合，两个版本依次应用与回滚，重建后 28 张表，check 仍无差异 | 无 |

## 2026-11-05 容器实跑

本机装好 Docker Desktop 4.98.0 之后第一次真起 compose，逐项记录。

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| C-01 | 拉基础镜像 | 四个都下来 | 改动前卡在 `auth.docker.io` 不可达，报 failed to fetch oauth token | 已补 pull-base-images.ps1 |
| C-02 | 构建镜像 | 两阶段都成功 | 符合，npm ci 5 秒，vite 产出 dist，pip 装完 77 秒 | 无 |
| C-03 | 起 redis | 绑定宿主 6379 | 改动前被本机原生 redis-server 占住，报 bind forbidden | 改成只 expose |
| C-04 | 起 backend | 绑定宿主 8080 | 改动前被上一会话遗留的 uvicorn 占住，已停止该进程 | 无 |
| C-05 | Postgres 上跑迁移 | 建出初始 schema | 符合，public 下 32 张表：27 业务表加 alembic_version 加 4 张检查点表 | 无 |
| C-06 | 检查点切 postgres | setup 成功 | 日志输出 checkpointer ready backend=postgres | 无 |
| C-07 | 容器内跑 smoke_check | 全流程通过 | 认证、档案、两段确认、35 个任务的计划、评估、报告、4 条提醒、高危拦截都走通 | 无 |
| C-08 | 校验接口中文 | 正常 UTF-8 | 计划标题 `14天健康管理计划` 长度 9，未被破坏 | 无 |
| C-09 | 越权访问 /health/services | 拒绝 | 普通账号返回 403 需要管理员权限 | 无 |
| C-10 | compose 三容器健康 | 全部 healthy | backend、postgres、redis 都是 healthy | 无 |
| C-11 | 重建镜像后重启 | 新代码生效，冒烟仍通过 | 符合，认证、两段确认、35 个任务、评估、报告、提醒、高危拦截全部走通 | 无 |

## 2026-11-05 资料解析

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| R-01 | 中文检验单文本 | 抽出台账里的指标 | 识别 9 项，总胆固醇不在指标表被忽略 | 无 |
| R-02 | 用 mg/dL 记的血脂血糖 | 换算成 mmol/L | 符合，140 转 7.78，158 转 4.09，42 转 1.09 | 无 |
| R-03 | 数值超出取值区间 | 丢弃 | 心率 999、体重 3、腰围 500 都不出现 | 无 |
| R-04 | 同一编码在两处出现 | 取原文靠前的一条 | 改动前按规则表顺序，尾部历史值会顶掉本次结果，已改成按位置取 | document_parser.parse_text |
| R-05 | 空白 PDF 上传 | 记 unsupported 并说明没有文字层 | 符合 | 无 |
| R-06 | 损坏的 PDF | 记 failed 不抛 500 | 符合 | 无 |
| R-07 | 重复确认同一份资料 | 不产生重复记录 | 首次 applied=2，第二次 applied=0 skipped=2 | 无 |
| R-08 | 确认资料里没有的编码 | 拒绝 | 422 INVALID_HEALTH_DATA | 无 |
| R-09 | 他人文件读识别结果与确认 | 404 | 符合 | 无 |
| R-10 | 容器内 Postgres 实测 | 迁移应用，指标可查 | 迁移 1a2e2622add0 应用成功，趋势接口返回 148 与 7.8 | 无 |

汇总：`pytest` 92 项通过。测试库改成每次运行前删除重建，`init_models` 只建缺失的表，不删库会跑在旧结构上。

## 2026-11-05 计划改期

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| S-01 | 未开始计划推后 3 天 | 起止日期与任务日期一起平移 | 符合，任务最早日期等于新开始日期，最晚不超过新结束日期 | 无 |
| S-02 | 改期后的版本记录 | 任务不变，旧版本置 superseded | 标题集合一致，新版本 active，旧版本 superseded | 无 |
| S-03 | 新开始日期早于今天 | 拒绝 | 422 INVALID_HEALTH_DATA | 无 |
| S-04 | 新开始日期与当前相同 | 拒绝 | 422 | 无 |
| S-05 | 已经开始两天后再改期 | 拒绝并提示逐条调整 | 409，消息含「已经开始」 | 无 |
| S-06 | 当前版本已有打卡再改期 | 拒绝 | 409，消息含「打卡」 | 无 |
| S-07 | 他人计划改期 | 404 | 符合 | 无 |

前端入口在 `PlansView.vue`，按开始日期不早于今天、当前版本任务全未打卡粗判是否显示，最终拦截以后端为准。`vue-tsc --noEmit` 与 `npm run build` 通过。

## 2026-11-05 单任务改期

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| T-01 | 把当天任务挪到明天 | 只改任务日期 | 符合，详情里任务日期变成新值 | 无 |
| T-02 | 提交与当前相同的日期 | 不报错也不重复处理 | 返回 200，日期不变 | 无 |
| T-03 | 改到昨天 | 拒绝 | 422 INVALID_HEALTH_DATA | 无 |
| T-04 | 改到计划结束日之后 | 拒绝 | 422，消息含「周期」 | 无 |
| T-05 | 已打卡任务再改日期 | 拒绝 | 409，消息含「打卡」 | 无 |
| T-06 | 整体改期后动旧版本任务 | 拒绝 | 409，消息含「旧版本」 | 无 |
| T-07 | 改他人任务日期 | 404 | 符合 | 无 |

`patch_task` 先把任务连同计划与版本一次查出，再做归属与版本校验。打卡按 `(task_id, checkin_date)` 唯一，日期挪走会让完成记录对到空日子，所以有打卡直接拒。`pytest` 99 项通过。

## 2026-11-05 任务提醒开关

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| W-01 | 新建计划后的今天任务 | 默认开启提醒并生成当天提醒 | 今天三个任务的 `reminder_enabled` 都是 true，`task_due` 条数与任务数一致 | 无 |
| W-02 | 关掉全部任务的提醒 | 清掉历史后不再生成 | 符合，清空后重新拉取为空 | 无 |
| W-03 | 只把其中一个任务的提醒打开 | 只补这一条 | 符合，条数 1 且 `related_object_id` 是打开的那个任务 | 无 |
| W-04 | 提交 25:00 作为提醒时间 | 拒绝 | 422 | 无 |
| W-05 | 提交 08:30 | 保存成功 | 符合 | 无 |

改动前 `reminder_enabled` 只是列和入参，`reminder_service.sync` 不读，开关等于摆设。现在只挡 `task_due`，计划级的两条提醒不受影响；复制版本沿用原任务的值。本机演示库是老结构，该列默认 false，重建库即可。`pytest` 102 项通过。

## 2026-11-05 重新评估闭环

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| X-01 | 调接口登记重新评估 | 写一条审计 | 改动前调用 `health_repo.audit`，该模块没有这个方法，抛 AttributeError 接口 500 | tracking_service.reassessment_request |
| X-02 | 把用户填的原因写进审计 | 能落库 | 改动前 `result=reason[:120]`，列是 varchar(16)，Postgres 报 value too long for type character varying(16) | 同上 |
| X-03 | 原因不足 2 字 | 拒绝 | 422 | 无 |
| X-04 | 正常登记 | 200 且审计 result 为 requested | 符合，容器 Postgres 上实测写入成功，length 9 | 无 |
| X-05 | 未登录调用 | 401 | 符合 | 无 |
| X-06 | 登记后按当前档案生成新评估 | 200，历史评估与报告不动 | 符合，容器里返回 200 并新写入一条评估，报告列表里前几次的报告都还在 | 无 |

这两个缺陷只在真库上暴露：SQLite 不校验 varchar 长度，`health_repo` 的错误又因为没人调用而潜伏，105 项用例全绿时它们都在。审计的 `result` 只能写 `success`、`fail`、`requested` 这类短词，原因写日志。前端把周期收尾入口接上了，计划结束或只剩两天时出现。

## 2026-11-05 计划状态与取消

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| Y-01 | 取消 active 计划 | 状态变 cancelled | 符合 | 无 |
| Y-02 | 取消后再打卡 | 拒绝 | 409，消息含「不能打卡」 | 无 |
| Y-03 | 已过结束日的计划取消 | 拒绝 | 409，消息含「已结束」 | 无 |
| Y-04 | 取消他人计划 | 404 | 符合 | 无 |

取消逻辑原先写在路由层，这次收进 `plan_service.cancel`，与 `adjust`、`shift` 分层一致，路由里清掉两个已不用的导入。前端把打卡、调整、取消按钮都按计划状态收口：非 active 计划只显示任务与只读标记，避免点了才弹 409。`pytest` 109 项通过。

## 2026-11-05 打卡清理提醒

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| Z-01 | 今天两个任务都有未读提醒，打卡其中一个 | 只有这条变已读 | 符合，另一个仍 read_at 为空 | 无 |
| Z-02 | 打卡后重复访问提醒列表 | read_at 不被改写 | 符合，两次值一致 | 无 |
| Z-03 | 另一个用户的一条未读提醒 | 不被本用户的同步动到 | 符合 | 无 |
| Z-04 | 容器 Postgres 上走完整流程 | 打卡后提醒落库标记 | 符合，两条未读变一条，提醒列表冒烟通过 | 无 |

原来 `sync` 只在生成时看打卡状态，已生成的「今日任务待完成」不会因为任务完成而消失。现在按 `user_id` 加当天去重键精确查未读行标 `read_at`，不删行，提醒页仍可查。首页今日任务也加了直接打卡按钮，打卡后重新拉数据。`pytest` 111 项通过。

## 2026-11-05 提醒中心

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| N-01 | 点顶部「待办提醒」 | 进提醒中心 | 改动前链回首页，未读数只在布局挂载时算一次，标已读不更新 | layouts/AppLayout.vue |
| N-02 | 在三个页面之间标已读 | 顶部数字同步 | 符合，列表与未读数都读同一份 store | 无 |
| N-03 | 布局与首页同时拉提醒 | 只发一次请求 | 符合，`load` 合并同一个 inflight Promise | 无 |
| N-04 | 两个并发 GET /reminders | 都 200 且不重复生成 | 符合，另在 `sync` 的 commit 上兜底 IntegrityError，撞 `dedup_key` 就回滚放弃本次写入 | 无 |
| N-05 | 容器 Postgres 实跑 | 冒烟通过，SPA 路由可达 | 符合，`/reminders` 返回 200 HTML，镜像内包含 RemindersView 与 store 的 chunk | 无 |

新增 `views/RemindersView.vue`、`stores/reminders.ts` 与 `/reminders` 路由。Dashboard 的未读列表与标已读也改走 store，不再自己拉一份。后端只加了并发写入兜底，接口字段没动。`pytest` 112 项通过。

## 2026-11-05 阶段跟踪报告

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| P-01 | 周期还没结束就生成报告 | 拒绝 | 409，消息带结束日期 | 无 |
| P-02 | 结束的周期生成报告 | 200，落总结与报告 | 符合，`report_type=tracking`，三个章节齐全，summary 的 `period_end` 为昨天 | 无 |
| P-03 | 重复点击生成 | 返回同一份 | 符合，report id 相同，`tracking_summaries` 只有一行 | 无 |
| P-04 | 取消的计划生成报告 | 拒绝 | 409 | 无 |
| P-05 | 他人计划生成报告 | 404 | 符合 | 无 |
| P-06 | 导出阶段报告 | 含完成率与任务数 | 符合，Markdown 里出现「任务完成率」 | 无 |
| P-07 | Postgres 上跑新迁移 | 约束建立 | 符合，`a7d3e5c9f1b2` 应用，`alembic check` 无差异，`downgrade -1` 后再 upgrade 正常 | 无 |
| P-08 | 容器内走完整链路 | 未结束 409，结束后 200 | 符合，演示账号实测两次调用同一 id，`tracking_summaries` 落一行 | 无 |

`build_tracking_report` 之前写完零调用，`tracking_summaries` 表建了不写，周期结束没有任何留存物。现在 `POST /plans/{id}/report` 把总结与报告一起落库，计划页收尾区有入口，个人中心的报告列表能回看与导出。`pytest` 117 项通过。

## 2026-11-05 身体感受历史

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| Q-01 | 提交两条感受后拉列表 | 倒序返回两条 | 符合，第二条在前，字段完整 | 无 |
| Q-02 | 把一条记录时间改到 40 天前 | 7 天窗口看不到，90 天窗口看得到 | 符合 | 无 |
| Q-03 | 另一个账号拉列表 | 空列表 | 符合 | 无 |
| Q-04 | 容器 Postgres 上提交并查询 | 两条都返回 | 符合，`days=7` 与 `days=90` 都是两条 | 无 |

原先只有写入没有读取，`feedbacks_between` 定义后零调用。现在 `GET /tracking/feedback` 按天数窗口返回，趋势页底部列出历史，随观察范围刷新。感受不参与风险分级的口径在接口注释与页面文案里都写了。`pytest` 120 项通过。

## 2026-11-05 紧急提示记录

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| V-01 | 该用户两条紧急事件，时间相差一天 | 新的在前 | 符合，第二条是昨天的「胸痛」 | 无 |
| V-02 | 命中规则是对象数组 | 原样带出 | 符合，`matched_rules[0].rule_id` 可读 | 无 |
| V-03 | 另一个账号拉列表 | 空列表 | 符合 | 无 |
| V-04 | 容器 Postgres 上用演示账号拉列表 | 返回真实触发记录 | 符合，8 条，级别都是紧急，`matched_rules` 为 `EM_CHEST_PAIN` 与 `EM_DYSPNEA` | 无 |
| V-05 | 容器内跑冒烟脚本 | 对话触发紧急提示后能查到这条 | 符合，脚本末行输出 `emergency-events 200 8 紧急` | 无 |

`emergency_events` 建表后只写不读，用户被提示过「立刻就医」却查不到任何记录。现在 `GET /profiles/me/emergency-events` 倒序返回最近 20 条，个人中心列出触发原因、时间与级别，并写明这不代表诊断、不改变当时的处置建议。返回体不带 `conversation_id` 与 `run_id`，避免把其他会话标识暴露到个人页。`pytest` 122 项通过。

顺带改了两处过期文案：个人页底部「演示环境使用模拟数据」与事实不符，改成模型不可用时回落到本地规则文案；`AGENTS.md` 里指向不存在的 `src/api/errors.ts`，改成实际存在的 `src/api/client.ts` 并写明前端不按 `code` 分支。

## 2026-11-05 知识来源台账

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| KB-01 | 启动后拉台账列表 | 条数与 knowledge 目录文件数一致 | 符合，8 条 | 无 |
| KB-02 | 查高血压指南那条 | 机构、版本、发布日期、维度都对 | 符合，中国高血压防治指南修订委员会、2024、2024-08-01、cardiovascular | 无 |
| KB-03 | 连续调两次同步 | 第二次不改库 | 符合，返回 0，行数仍是 8 | 无 |
| KB-04 | 未登录访问 | 401 | 符合 | 无 |
| KB-05 | 容器 Postgres 上重建镜像启动 | 台账落库且幂等 | 符合，首次 `knowledge_synced=8`，重启后 `knowledge_synced=0`，表内 8 行 | 无 |
| KB-06 | 报告页查看资料来源 | 列表可展开，字段可读 | 符合，镜像内 `ReportDetailView` chunk 含该区块，接口返回 8 条 | 无 |

`knowledge_sources` 建库时就有，字段与文件 YAML 头几乎一一对应，却一行没写过，报告里的「医学依据」只到标题与版本。现在启动时把文件头同步成台账，按 `source_id` 幂等，文件 sha256 变了才更新，`import_date` 记最近一次实际改动。报告页底部可展开台账，标明每份资料的机构、版本与发布日期。检索通道只多了一个 `load_document` 复用，chunk 结构没变。`pytest` 125 项通过。

## 2026-11-05 调整的确认出口与反馈

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| AD-01 | 调整后看详情 | 有待确认版本，能确认 | 改动前草稿无入口：后端不改 `current_version_id`，前端 `canApprove` 还要求 `pending_review`，确认按钮不出现，`approve()` 传的还是旧版本 | views/PlansView.vue |
| AD-02 | 确认待确认版本 | 版本生效，详情带调整信息 | 符合，`adjustment.status=approved`，`feedback` 为空 | 无 |
| AD-03 | 提交反馈后回读 | 详情带这句话 | 符合 | 无 |
| AD-04 | 同一条记录再提交一次 | 覆盖不追加 | 符合，只剩最后一句 | 无 |
| AD-05 | 对未生效版本提交反馈 | 拒绝 | 409 `RESOURCE_CONFLICT` | 无 |
| AD-06 | 放弃调整草稿 | 只作废这一版，计划仍在跑 | 符合，计划 `active`，`current_version_id` 不变，版本 `cancelled`，记录 `rejected` | 无 |
| AD-07 | 放弃初次计划草稿 | 计划取消 | 符合，计划 `cancelled` | 无 |
| AD-08 | 同一草稿放弃两次 | 拒绝 | 409 | 无 |
| AD-09 | 他人计划提交反馈 | 404 | 符合 | 无 |
| AD-10 | 容器 Postgres 上走完整流程 | 调整、确认、反馈、再调整、放弃 | 符合，`plan_adjustment_records` 两行：`approved` 带反馈，`rejected` 无反馈，两条 `confirmed_at` 都非空 | 无 |

`user_feedback` 之所以一直为空，不是没人写，是依赖的确认动作走不到。现在待确认版本从 `versions` 里找 `status=draft`，不再看计划状态；确认与放弃两个出口都给了，放弃调整不会把整个计划带走。`reject_version` 按来源分流，返回值从 `None` 改成一句结论供提示用，图流程的调用不看返回值所以不受影响。`pytest` 135 项通过。

## 2026-11-05 待确认版本可删任务

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| AF-01 | 调整后看待确认版本 | 返回任务清单 | 改动前 `detail` 只给当前版本任务，前端只能从 `versions` 推测草稿，拿不到草稿任务 | services/plan_service.py::detail |
| AF-02 | 删掉一条待确认任务 | 任务数减一 | 符合，35 条变 34 条 | 无 |
| AF-03 | 删完两条再确认 | 生效版本跟着减少 | 符合，33 条生效，删掉的两条不在其中，`pending_version` 变 null | 无 |
| AF-04 | 删到只剩一条再删 | 拒绝 | 409 `RESOURCE_CONFLICT` | 无 |
| AF-05 | 删已生效版本的任务 | 拒绝 | 409 | 无 |
| AF-06 | 删不存在的任务 | 404 | 符合 | 无 |
| AF-07 | 删他人计划的待确认任务 | 404 | 符合 | 无 |
| AF-08 | 容器 Postgres 上走完整流程 | 删两条后确认 | 符合，35 → 33，返回体 `pending_version` 为 null | 无 |

`adjust` 是原样复制任务，用户写「任务太多想减到两项」也不会有一条任务变少，原因只是记在库里。现在 `detail` 直接返回 `pending_version` 与它的任务清单，待确认视图里可以逐条删，确认后按删除后的结果生效。删的是草稿里的新行，原版本任务与打卡都不动。`pytest` 141 项通过。

## 2026-11-05 指标质量状态单一真相

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| MQ-01 | 设备读数入库后查库 | 列被写入，JSON 里不再有状态 | 改动前列恒 `valid`、状态藏在 `measurement_context`，过滤读 JSON | integrations/wearable.py::ingest |
| MQ-02 | `pending` 设备读数 | 不进评估快照 | 符合，按列判断 | 无 |
| MQ-03 | 手工录入不带状态 | 列写 `valid` | 符合 | 无 |
| MQ-04 | 请求体传非法状态 | 拒绝 | 422 `INVALID_HEALTH_DATA` | 无 |
| MQ-05 | 只改 JSON 不改列 | 不因 JSON 写了 verified 就放行 | 符合，按未核验处理 | 无 |
| MQ-06 | 容器 Postgres 上降级再升级 | 历史行按 JSON 回填到列 | 符合，`pending` 与 `verified` 各自归位，文件列同步改名回填 | 无 |

原来同一个状态存在列与 JSON 两处，列恒 `valid`，过滤读 JSON。谁按列过滤都会把消费级设备的估算值当已验证数据算进风险等级。现在列是唯一真相，`context` 退回纯设备上下文，接口传状态要过校验。迁移 `c4f8a1d6e2b9` 按方言分支回填历史行。`pytest` 153 项通过。

## 2026-11-05 文件准入状态

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| FA-01 | 正常 PDF 上传 | 记通过准入 | 符合，`admission_status=passed` | 无 |
| FA-02 | 文件头不符的 PDF | 拒绝且不落库 | 400 `FILE_REJECTED`，该用户无文件记录 | 无 |
| FA-03 | 历史行 | 从 skipped 回填为 passed | 符合 | 无 |
| FA-04 | 容器实测正常与伪造两种上传 | 与用例一致 | 符合，库里只有通过准入的两行 | 无 |

`scan_status` 固定写 `skipped`，看起来像没检查，其实扩展名、大小、文件头三道校验一直都有。改名为 `admission_status` 并写 `passed`，迁移 `d9b2c7e4a1f3` 同时改默认值与回填。

## 2026-11-05 登录失败聚合为安全事件

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| SI-01 | 连续 4 次错密码 | 不产生事件 | 符合 | 无 |
| SI-02 | 第 5 次错密码 | 产生一条 `login_bruteforce` | 符合，`severity=medium`、`status=open` | 无 |
| SI-03 | 继续错 3 次 | 不新增 | 符合，窗口内只有一条 | 无 |
| SI-04 | 两个账号各自连错 | 各一条互不覆盖 | 符合 | 无 |
| SI-05 | 普通用户访问事件接口 | 403 | 符合 | 无 |
| SI-06 | 管理员访问 | 200 且能读到该条 | 符合 | 无 |
| SI-07 | 容器实测 6 次错密码 | 只落一条 | 符合，改管理员后接口能读到 | 无 |
| SI-08 | 账号含下划线的两组失败 | 各自一条互不覆盖 | 符合，`u_a_b` 与 `uXaXb` 都只各自一条，去重改用 `startswith(..., autoescape=True)` | 无 |

第一次实现时阈值永远触发不了：本次失败的审计还没提交，统计差一条。现在统计前先 `flush`。`security_incidents` 从空壳变成有采集、有查询、有权限边界，且没有把越权 404 这种噪声拉进来。`pytest` 153 项通过。

## 2026-11-05 前端测试骨架

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| FT-01 | 已登录请求 `/conversations` | 头带 `Bearer a1`，返回 envelope 的 `data` | 符合 | 无 |
| FT-02 | 带令牌请求遇 401 | 刷新一次并重放原请求，共 3 次 fetch | 符合，令牌更新为 new，`/profiles/me` 出现两次 | 无 |
| FT-03 | 401 且刷新接口也 401 | 清空令牌并抛原请求错误，不重放 | 符合，2 次 fetch | 无 |
| FT-04 | 刷新成功但重放后再 401 | 不再刷新，直接抛错 | 符合，3 次 fetch 终止 | 无 |
| FT-05 | `retry: false` 遇 401 | 不尝试刷新 | 符合，1 次 fetch | 无 |
| FT-06 | 409 `RESOURCE_CONFLICT` | 错误码、状态、消息、detail 原样带出 | 符合 | 无 |
| FT-07 | 502 且响应体不是 JSON | 兜底 `INTERNAL_ERROR` 与「请求失败 502」 | 符合 | 无 |
| FT-08 | 两个页面同时调 `store.load()` | 只发一次请求，两者都拿到同一批数据 | 符合，`list` 调用 1 次，`loading` 期间为 true | 无 |
| FT-09 | 连续两次 `load()` | 第二次重新请求，不被 inflight 卡死 | 符合，2 次 | 无 |
| FT-10 | `load()` 失败后再调 | loading 归位，重试成功 | 符合，loading 为 false 后二次加载拿到 1 条 | 无 |
| FT-11 | 三条提醒两条未读，标已读其中一条 | 未读数 2 变 1，列表行 `read_at` 就地更新 | 符合 | 无 |
| FT-12 | 标已读接口报错 | 本地状态不动，异常向上抛 | 符合，未读数仍 2 | 无 |
| FT-13 | 标不存在的 id | 不报错，未读数不变 | 符合 | 无 |
| FT-14 | 两个请求同时收到 401 | 只调一次 `/auth/refresh`，各自重放 | 符合，刷新 1 次、fetch 5 次 | 无 |
| FT-15 | 并发 401 且刷新接口也 401 | 两路都失败，刷新只 1 次且不重放 | 符合，fetch 3 次，令牌清空 | 无 |
| FT-16 | 刷新成功后令牌再次过期 | 能再刷新一次，不被上次的 refreshTask 卡住 | 符合，第二次刷新后令牌为 new-2 | 无 |
| FT-17 | 变异：去掉 `if (!refreshTask)` 去重 | FT-14 与 FT-15 应失败 | 两项均失败，`expected 2 to be 1` | frontend/src/api/client.ts::refreshAccess |
| FT-18 | 变异：`finally` 里不把 `refreshTask` 归零 | FT-16 应失败 | 失败，另有 4 项连带失败 | frontend/src/api/client.ts::refreshAccess |

前端此前只有类型检查与构建两道静态关。`client.ts` 是全站唯一出口，`reminders` 的 `inflight` 合并只写在注释里，两条约束都没有测试守着。初版 spec 用 `tokens.save({...} as never)` 绕过缺字段，等于把「调用方少传字段」这个真实风险静默掉，改成完整 `TokenPayload` 工厂。`reminders` 的 `inflight` 是模块级变量，用例之间会残留，每个用例前 `vi.resetModules()` 重新 import。`npm test` 16 项通过，`vue-tsc` 与 `vite build` 均无变化。

并发刷新这组用例做过变异验证：去掉 `if (!refreshTask)` 去重，FT-14 与 FT-15 均报 `expected 2 to be 1`；把 `finally` 里的 `refreshTask = null` 去掉，FT-16 失败并连带 4 项失败。两处源码改动均已复原，`git diff` 为空。

## 2026-11-05 任务时间可以清空

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| T-08 | 已有时间的任务传 `scheduled_time=null` | 时间被清掉 | 改动前服务端用 `is not None` 判断，null 被当成没传，时间删不掉 | plan_service.patch_task |
| T-09 | 只改提醒开关，请求体不带时间字段 | 时间保持原值 | 符合 | 无 |
| T-10 | 前端把时间输入框清空后保存 | 请求体带 `scheduled_time: null` | 改动前 `editTime.value && ...` 让清空被判成没改，界面提示「日期、时间与提醒都没有变化」 | PlansView.reschedule |
| T-11 | 变异：服务端改回 `is not None` | T-08 应失败 | 失败，清空后仍是 08:30 | plan_service.patch_task |
| T-12 | 变异：前端改回「值非空才算改」 | T-10 对应单测应失败 | 失败，`expected false to be true` | views/planLogic.ts::buildTaskPatch |

任务没有时间表示任意时间，所以「清空」是合法操作。语义改成看字段是否出现：不出现是不改，显式传 null 是去掉。前后端两侧都有同一个坑，前端那句 `editTime.value &&` 和 后端那句 `is not None` 都得换掉，只改一侧会得到「点保存没反应」或者「点了报没变化」。

## 2026-11-05 测试库路径改成绝对路径

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| DB-01 | 从仓库根跑两次 pytest | 第二轮不受上一轮数据影响 | 改动前 `DATABASE_URL` 是 `./test_alwayshealthy.db`，实际落在仓库根；conftest 删的是 `backend/` 下那个，等于没清库，第二轮 `taskmover` 注册报 409，`other.json()['data']` 抛 TypeError | tests/conftest.py |
| DB-02 | 修完连跑两次全量 | 两轮都 156 项通过 | 符合，库文件固定落在 `backend/test_alwayshealthy.db` | 无 |

从 `backend/` 目录跑一直是好的，从仓库根跑才暴露，所以这个坑之前没被发现。凡是写死用户名的用例（`taskmover`、`shifttaker` 等六处）第二轮都会撞唯一键。

## 2026-11-05 计划页判定逻辑抽成纯函数

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| PL-01 | 三天任务乱序到达 | 按日期升序分组，同日内保持原序 | 符合 | 无 |
| PL-02 | 跨月跨年日期 | 仍按时间先后 | 符合 | 无 |
| PL-03 | 结束日与今天同一天 | 剩 0 天 | 符合 | 无 |
| PL-04 | 已结束、跨月、跨年边界 | 天数含负数都算对 | 符合 | 无 |
| PL-05 | 整体改期：draft / completed / cancelled | 一律不可改 | 符合 | 无 |
| PL-06 | 整体改期：开始日期在昨天 | 不可改 | 符合 | 无 |
| PL-07 | 整体改期：当天开始 | 可改 | 符合 | 无 |
| PL-08 | 整体改期：任一任务 completed / partial / skipped | 不可改 | 符合，三种都拦住 | 无 |
| PL-09 | 重新评估：completed 不论剩几天 | 可发起 | 符合 | 无 |
| PL-10 | 重新评估：active 剩 2 天 / 3 天 | 前者可，后者不可 | 符合 | 无 |
| PL-11 | 待确认版本配 draft 计划 | 不算调整草稿 | 符合，否掉会取消计划而不是作废版本 | 无 |
| PL-12 | 三个字段同时改 | 请求体三个字段都带 | 符合 | 无 |

`PlansView.vue` 里六处判定与任务分组原本是内联 computed，模板与逻辑缠在一起，只能靠点页面验。抽到 `views/planLogic.ts` 后由 29 条单测守着，组件只剩取值与渲染。抽的过程里发现 T-10 那个清空时间的缺陷，纯函数化本身就是为了让这种分支能被断言。

## 2026-11-05 CI

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| CI-01 | `pytest -q`，工作目录 `backend` | 156 项通过 | 符合，28.7 秒 | 无 |
| CI-02 | `npm ci`，工作目录 `frontend` | 锁文件与 package.json 一致，装完可跑 | 符合，158 个包 | 无 |
| CI-03 | 干净安装后跑 test / type-check / build | 三条都过 | 符合，45 项、无类型错误、构建 7.6 秒 | 无 |
| CI-04 | PyYAML 解析 `.github/workflows/ci.yml` | 两个 job，步骤顺序正确 | 符合 | 无 |
| CI-05 | 连续 push 两次 | 只跑最后一次 | 靠 `concurrency.cancel-in-progress` 实现，未实测 | 无 |
| CI-06 | 推送后第一次真实运行（run #1，`8125819`） | 两个 job 都绿 | 符合，backend 51 秒、frontend 25 秒，每一步 success | 无 |

测试写完却没人自动跑，等于靠记性。上一轮 conftest 路径那个问题只在「从仓库根连跑两次」时才暴露，人工很少这么跑，所以潜伏到现在。CI 用 Python 3.13（对齐 `backend/Dockerfile` 的 `python:3.13-slim`）与 Node 22（`vitest@5.1.0` 要求 `^22.12.0`）。依赖用 `npm ci` 不用 `npm install`：后者会顺手改锁文件，把锁文件漂移这个信号吞掉。

## 2026-11-05 档案保存没落库

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| PF-01 | PATCH 设职业为「教师」，再用另一个请求 GET | 能读到「教师」 | 改动前读回 None，`patch_profile` 只有 `flush()` 没有 `commit()`，请求结束事务被回滚 | profile_service.patch_profile |
| PF-02 | 清空生日、职业、体重 | 三个字段变 null | 改动前 `elif value is not None` 把显式 null 当没传，接口 200 但值不变 | profile_service.patch_profile |
| PF-03 | 清空生活方式里的睡眠时长 | 该键从 JSON 里消失 | 改动前 `merged.update` 会把老值覆盖成 null，键还留着 | profile_service.patch_profile |
| PF-04 | 只传 sex，不带其他字段 | 职业与睡眠时长保持 | 符合 | 无 |
| PF-05 | 已经是 null 的字段再清一次 | 档案版本不变 | 改动前每次保存都涨一版，因为 lifestyle 恒被当成改动 | profile_service.patch_profile |
| PF-06 | 真实改一个字段 | 版本 +1 | 符合 | 无 |
| PF-07 | 传空的 lifestyle | 版本不变，原值保留 | 符合 | 无 |
| PF-08 | 添加既往史后用另一个请求读 | 能读到该条记录 | 改动前 `add_history` 也只 flush，记录随事务丢弃 | profile_service.add_history |
| PF-09 | 变异：把 `commit()` 改回 `flush()` | PF-01 至 PF-07 应有失败 | 4 项失败，`assert None == '教师'` | profile_service.patch_profile |
| PF-10 | 前端清空某个生活方式项后保存 | 请求体带该键且值为 null | 改动前用 `if (form.value.sleep_hours)` 过滤，空值直接不进请求体 | views/profileLogic.ts::buildProfilePatch |
| PF-11 | 数值填非数字 | 报错提示，不静默清空 | 改动前 `Number('一百七')` 得 NaN，序列化成 null 后被当成清空 | 同上 |
| PF-12 | 变异：lifestyle 只发非空子键 | PF-10 相关断言应失败 | 3 项失败 | views/profileLogic.ts::buildProfilePatch |

会话依赖只 yield 不提交，写操作必须由 service 自己 commit。`profile_service` 是唯一全程零 commit 的 service，其余（plan 13 处、graph 7 处、auth 4 处）都有。前端与后端对「空值」的理解也不一致：前端省略键，后端用 `is not None` 过滤，两边合起来等于清空操作永远无效。`pytest` 166 项通过。

旧用例 `test_nh_03` 开头先写身高 175 体重 88（BMI 28.7）再断言「信息不足」，它一直是绿的，因为那次写入根本没落库。修好提交后 BMI 被正确算成「高」，用例才红。现在改成不预写档案，断言空档案下是信息不足。

## 2026-11-05 业务日期按东八区

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| TZ-01 | `2026-11-04T17:30Z`，即东八区 11-05 01:30 | 业务日期是 11-05 | 改动前前后端都用 UTC 日期，得到 11-04 | DashboardView 今日任务、PlansView today、后端 14 处 `date.today()` |
| TZ-02 | 东八区 23:30 | 仍是当天，不跳到明天 | 符合 | 无 |
| TZ-03 | 不带时区的 naive datetime（sqlite 取回） | 按 UTC 解释，不当本地时间再 +8 | 符合 | 无 |
| TZ-04 | 东五区 `2026-11-05T09:00-05:00` | 换算后是东八区 22:00，仍 11-05 | 符合 | 无 |
| TZ-05 | 前端清空测量时间后提交 | 提示「选择测量时间」 | 改动前 `new Date('').toISOString()` 抛 RangeError，提示里是英文 Invalid time value | TrendsView.submit |
| TZ-06 | 跑在 UTC 的 CI 上跑时区用例 | 仍然证明走东八区 | 用例显式传 +8 偏移，不依赖机器时区 | 无 |

`toISOString()` 是 UTC，`date.today()` 在容器里也是 UTC，两者在凌晨 0 点到 8 点都落后一天。受影响的是今日任务列表、距结束天数、改期最小日期、打卡日期、每日任务提醒。后端换成 `business_today()`（固定 +8，不依赖 tzdata），前端加 `utils/datetime.ts`，测试里 23 处同步换口径。`pytest` 172 项通过。

## 2026-11-05 档案年龄来源

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| AG-01 | 档案无年龄无生日 | 只提示填生日 | 符合 | 无 |
| AG-02 | 有生日 | 显示年龄并注明按生日算 | 符合 | 无 |
| AG-03 | 只有对话里报的年龄（`birth_date` 为空） | 也要显示，并提示补生日 | 改动前表单只编辑 `birth_date`，这个年龄在个人中心完全看不到 | ProfileView 基础信息 |
| AG-04 | GET 档案响应里有没有 `age_years` | 应该有这个键 | 改动前 `ProfileOut` 没有该字段，`get_profile` 传了也被 pydantic 默认的 `extra='ignore'` 静默丢掉，值从来没到过前端 | schemas/health.py::ProfileOut |

`get_profile` 返回的 `age` 是 `age_of(birth_date) or age_years`，两条来源合成一个值，前端靠 `birth_date` 有没有值判断来源即可，不需要后端加字段。没有开放「直接编辑年龄」的入口，避免生日与年龄两个来源打架。

## 2026-11-05 跨零点翻页与输入法回车

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| CD-01 | 23:50 挂载首页 | 日期是当天 | 符合 | 无 |
| CD-02 | 23:59:40 挂载，推到 00:00:10 后走 30 秒 | 日期翻到第二天 | 改动前 `today` 在 setup 时算一次，页面挂着永远不变 | DashboardView 今日任务、PlansView today |
| CD-03 | 08:00 挂载，走 60 秒 | 日期不变 | 符合，值没变就不写入，不触发重渲染 | 无 |
| CD-04 | 两个页面同时用 | 同一份日期，只起一个定时器 | 符合，`vi.getTimerCount()` 为 1 | 无 |
| CD-05 | 依次卸载 | 最后一个卸载后定时器清零 | 符合 | 无 |
| CD-06 | 卸载后改系统时间再挂载 | 立即对齐，不沿用旧值 | 符合 | 无 |
| IME-01 | 中文输入法组字时按回车 | 不发送 | 改动前 `@keydown.enter.exact.prevent` 一样触发，既打断选词又把半截输入发出去 | ChatView 输入框 |
| IME-02 | 普通回车 | 发送 | 符合 | 无 |
| IME-03 | Shift 加回车 | 换行不发送 | 符合 | 无 |

`useToday()` 是模块级单例，三十秒对一次 `localToday()`，另接 `visibilitychange` 对齐（后台标签页定时器会被节流）。引用计数控制启停，第一个挂载启动、最后一个卸载停止。定时器对齐到零点整的收益只有半分钟，没做。

## 2026-11-05 登录态过期与首屏读失败

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| SE-01 | 带令牌 401，`/auth/refresh` 也 401 | 回调调 1 次，两个令牌清空 | 改动前只清令牌不通知，`AppLayout` 的 `ensureUser` 抛出成未处理拒绝，后面的 `reminders.load()` 不执行 | api/client.ts::api、layouts/AppLayout.vue |
| SE-02 | 三个请求同时过期 | 回调只调 1 次 | 改动前一个请求弹一条，布局加页面能叠一屏 | api/client.ts::notifySessionExpired |
| SE-03 | 登录接口自己返回 401（密码错，请求不带令牌） | 回调不调 | 靠 `headers.Authorization` 判断，否则密码错一次就被当成过期、刚填的用户名被冲掉 | LoginView 调用方 |
| SE-04 | 刷新成功但重放仍 401 | 回调调 1 次 | 符合 | 无 |
| SE-05 | 重新登录（`tokens.save`）后再次过期 | 回调能再调，累计 2 次 | 一次性开关在 `tokens.save()` 里复位 | api/client.ts::tokens.save |
| SE-06 | 首页 `Promise.all` 里任一路挂掉 | 弹提示说读失败 | 改动前只有 `finally` 没有 `catch`，页面只剩「还没有评估结果」「还没有指标记录」这类空状态，文案在说「你没填」 | DashboardView.load、TrendsView.load |
| RD-01 | `?redirect=/plans` | 跳 `/plans` | 符合 | 无 |
| RD-02 | `?redirect=//evil.com` | 回首页 | 改动前 `router.push('//evil.com')`，浏览器当协议相对地址跳外站 | LoginView.submit |
| RD-03 | `?redirect=https://evil.com` 或 `javascript:` 开头 | 回首页 | 改动前原样进路由 | 同上 |
| RD-04 | 参数出现多次（vue-router 给数组） | 取第一个 | 改动前 `router.push(数组)` 行为不可预期 | 同上 |

会话过期的通知走回调注册（`setSessionExpiredHandler`），不让 api 层 `import router` 造成环。`stores/auth.ts` 里没人用的 `loggedIn` 一并删掉：它读的是 `localStorage`，不是响应式数据，这个 computed 没有依赖，算一次就永久缓存，真拿来当登录态用会在登录后一直显示未登录。

## 2026-11-05 前后端字段一致性守卫

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| CT-01 | 每个映射过的接口，逐条比 `types.ts` 字段与模型字段 | 前端字段全部存在于模型 | 改动前没人比这一层：`ProfileOut` 漏 `age_years`，pydantic `extra='ignore'` 静默丢掉，tsc 与 pytest 各自都绿 | tests/contract/test_frontend_types.py |
| CT-02 | `types.ts` 新增接口不登记 | 红，提示加进 `MAPPED` 或 `NO_MODEL` | 一开始就抓到被我漏掉的 `ReportSection` | 同上::test_every_interface_is_accounted_for |
| CT-03 | 表里登记的接口已从 `types.ts` 删掉 | 红，提示清表 | 符合 | 同上 |
| CT-04 | 解析出的接口数量 | 大于 20 | 符合，解析器被写法绊住时能发现 | 同上::test_types_file_is_found |
| CT-05 | `GET /profiles/me` | `age_years` 在响应里 | 符合（AG-04 的现场） | 同上::test_profile_response_keys |
| CT-06~10 | feedback / consents / knowledge / plans / assessments 五个 dict 响应 | 键与前端声明一致 | 符合，都加了非空断言，空列表不算通过 | 同上 |

解析器不引 TypeScript 编译器：去行注释、按 `export interface` 定位、大括号配对取 body、只在深度 0 抓 `key:`，泛型接口单列。只比一个方向（前端字段减模型字段为空），后端多给不算问题。变异验证：删 `ProfileOut.age_years`，CT-01 与 CT-05 同时红。`pytest backend` 173 → 205 项。

## 2026-11-05 图表改按需加载

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| CH-01 | 新账号第一次进 `/`，没有任何指标 | 不下载 echarts | 改动前静态引入，跟路由 chunk 一起请求 466.48 kB（gzip 157.25），下完只显示「还没有指标记录」 | DashboardView、TrendsView |
| CH-02 | 有指标时进首页 | 正常出图 | 符合，chunk 在组件挂载时才请求 | 同上 |
| CH-03 | 按需加载的那一瞬间 | 布局不塌 | 外层 `min-h-[260px]` 占位，`v-if` 从组件挪到外层 | 同上 |

首屏 JS 从约 590 kB（gzip 202.6）降到约 129 kB（gzip 50.6）。拆包本身让入口从 115.65 涨到 117.78 外加 2.63 kB 的 API chunk，合计多约 4.8 kB，换来 466 kB 移出首屏。这一层没有自动化覆盖：要真验得用浏览器测试统计首屏请求，当前没这套设施。

## 2026-11-05 确认阶段消息重复

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| CM-01 | 只走到画像确认 | 一条 confirm，以「已记录」开头 | 符合 | 无 |
| CM-02 | 再走到计划确认 | 两条 confirm，内容不同，第二条含「计划」 | 改动前第二条与第一条一字不差：`_stream()` 用 `values["reply"]` 补全，而 plan 这一段 assess/intervene/plan/plan_validator 都不写 reply，拿到的是 data_collector 的旧文案 | app/services/graph_service.py::_stream、_mark_waiting |

两个 `interrupt()` 本来就各自带了阶段 `message`，`_mark_waiting` 一直没用。改成 `fresh_reply or payload["message"]`：本段有新回复用新回复（保住画像阶段的「已记录：…」），没有就用阶段提示。变异验证：改回 `text = reply`，CM-02 红、CM-01 绿。后端 205 → 207 项。

## 2026-11-05 流式请求加固

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| SS-01~06 | 完整帧、半截帧、CRLF、多行 data、无 event、空块 | 切帧结果正确 | 改动前切帧写在 `readStream` 的 while 里，一条都没有单测 | api/stream.ts |
| SS-03 | 上游把分隔符改成 `\r\n\r\n` | 仍能切出事件 | 改动前 `indexOf('\n\n')` 一个都找不到（`\r\n\r\n` 里没有相邻两个 `\n`），整条流零事件、缓冲区涨到流结束 | 同上 |
| SS-09 | 流请求返回 401 | 续期后重放 | 改动前 `postStream` 走裸 fetch，没有 `api()` 那层续期。令牌 120 分钟一过，聊天直接失败，同页其他请求却都正常 | api/stream.ts::postStream |
| SS-10 | 401 且续期失败 | 抛后端中文 message | 改动前 `throw new Error(text)`，`text` 是整个 `{code,message,request_id}` 包，用户气泡里看到一串 JSON | api/stream.ts::readStream |
| SS-12 | 错误体不是 JSON | 退回「请求失败 502」 | 符合 | 无 |

切帧逻辑抽到 `utils/sse.ts`（`splitSseFrames` / `parseSseFrame`），先 CRLF 归一化再切，最后一段不完整的留在 `rest`。`refreshSession()` 从 client 导出复用模块级 `refreshTask`，并发仍只刷一次。变异验证：去掉归一化 SS-03 红，短路 401 分支 SS-09 红。前端 89 → 103 项。端到端在浏览器里跑了一次真实对话（DeepSeek + 真实 SSE），回复完整。顺带给 `TrendsView` 两栏 grid 加 `items-start`，左栏图表卡片不再被右栏撑高。

## 2026-11-05 导航高亮

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| NV-01 | 停在 `/trends` | 只有「趋势」亮 | 改动前首页永远亮着：`router-link-active` 是包含匹配，`/` 是所有路径的前缀 | frontend/src/utils/nav.ts |
| NV-02 | 停在 `/` | 只有首页亮 | 同上，且首页与所在栏目同时亮两个 | 同上 |
| NV-03 | 停在 `/plans/12` | 「计划」亮 | 符合（包含匹配本来对，但不能靠它） | 同上 |
| NV-04 | 停在 `/plansomething` | 计划不亮 | 符合，按 `/` 边界比，不是纯 `startsWith` | 同上 |
| NV-05 | 目标或当前路径带尾斜杠 | 判定不变 | 符合，两边都先裁尾斜杠 | 同上 |
| NV-06 | `route.path` 为空 | 按 `/` 处理 | 符合 | 同上 |
| NV-07 | 停在 `/login` | 一个都不亮 | 符合 | 同上 |

不再用 vue-router 的两个内置类，`isNavActive(currentPath, target)` 自己比：根路径只能精确相等，其余按「相等或 `/` 前缀」判，两边先裁尾斜杠。样式从 `.nav-item.router-link-active` 换成 `.nav-item.is-active`，两处 `RouterLink`（桌面侧栏与移动底栏）都绑 `:class`。变异验证：`isNavActive` 改回 `startsWith`，NV-01 与 NV-04 同时红。前端 103 → 110 项。

## 2026-11-05 流式超时与离开页面中止

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| ST-01 | 服务端连着不吐任何字节 | 45 秒后主动断开并说清原因 | 改动前 `reader.read()` 一直 pending，`fetch` 不会自己结束，页面永远转圈 | api/stream.ts::readWithIdle |
| ST-02 | 每 30 秒来一个事件，累计 60 秒 | 不断，两个事件都收到 | 符合，计时按「距上次收到数据」重置，不是总时长 | 同上 |
| AB-01 | `{name:'AbortError'}` | 认出来 | 符合 | utils/abort.ts |
| AB-02 | 普通 `Error` | 不算取消 | 符合 | 同上 |
| AB-03 | `null` / 字符串 | 不抛，返回 false | 符合 | 同上 |

`ChatView` 里模块级 `controller` 加 `startStream()`：重发与切页都先 `abort()` 掉上一条，否则晚到的 token 会拼进新消息；`onBeforeUnmount` 置 `destroyed` 再 abort，`finally` 里 `refreshMessages()` 加 `if (!destroyed)` 守卫，不在已卸载组件上发请求；`catch` 用 `isAbortError` 过滤，用户自己取消不弹红色提示。`reader.cancel()` 在超时分支里调，别让连接挂着。变异验证：`IDLE_TIMEOUT_MS` 45s 改 90s，ST-01 挂（`Test timed out in 5000ms`），复原。前端 110 → 115 项。

## 2026-11-05 前端可空性守卫

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| NC-01~24 | 每个映射接口，逐字段看模型注解里有没有 `None` | 有的必须在前端声明里允许 null | 一放开就抓到 `EvidenceSource` 的 `source_id`/`title`/`version`：规则引擎给的必填，LLM 拼进来的可能只有 `source_id`，模板里 `source.title` 拿到 null 直接 TypeError | tests/contract/test_frontend_types.py::test_frontend_allows_null_when_model_can |

`_top_level_fields` 从「返回字段名集合」改成「返回 {字段名: (类型文本, 是否可选)}」，顺带把上一次的 CT 用例跟着改。`_allows_none` 用 `get_args` 查 `NoneType`，`Any` 与无注解不算。只做一个方向：模型可为 None → 前端必须允许；反过来前端写得宽松不拦，那是声明保守不是缺陷。`Record<`、`{`、`unknown`、`any` 这类结构性类型跳过。改完 `vue-tsc` 报 `AssessmentView` 的 `:key="source.source_id"` 不接受 null，改成 `source.source_id || index`。后端 207 → 231 项。

## 2026-11-05 测试不再真的调用模型

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| OF-01 | `get_settings().llm_api_key` | 空 | 改动前读到 `backend/.env` 里的真密钥，`GraphDeps.use_llm=True`，整条评估链路都去打 DeepSeek：单用例五次调用、各 1.5~2 秒，一轮 563.10s | tests/conftest.py |
| OF-02 | 无密钥时 `try_complete` | 返回 `None`，不抛 | 符合，所有调用方靠这个约定回落到确定性文案 | app/integrations/llm_client.py |

CI 上一向是绿的、只要 25 秒，因为 `.env` 不入库、密钥为空；本地是唯一例外。`conftest.py` 在导入 `app.*` 之前加 `os.environ["LLM_API_KEY"] = ""`，环境变量优先级高于 `.env`，两边从此走同一条确定性路径。新增 `tests/unit/test_offline.py` 两条守卫：密钥被改回来就红、`try_complete` 的 `None` 约定不能变。本地 563.10s → 33.10s，后端 231 → 233 项。

## 2026-11-05 趋势图改手写 SVG

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| SG-01 | 没有指标点 | 不画空坐标系，给「暂无可画的数据」 | 符合 | components/chartGeometry.ts::buildChart |
| SG-02 | 容器宽度还没量出来 | 不画 | 符合，宽度小于左右留白直接返回空布局，刻度不会挤成一团 | 同上 |
| SG-03 | 混进 `NaN` | 过滤掉，路径里不出现 NaN | 符合，否则整条 `d` 作废、图整个不显示 | 同上 |
| SG-04 | 只有一次测量 | 点落在画布中间 | 符合，否则贴在左边缘看着像渲染坏了 | 同上 |
| SG-05 | 纵轴刻度 | 包住所有数据且首尾在画布内 | 符合，按 1/2/2.5/5/10 取整 | niceDomain |
| SG-06 | 所有值相同 | 纵轴撑开，线不贴底边 | 符合，上下各撑 10% | 同上 |
| SG-07 | 曲线首尾 | 就是第一个和最后一个测量值 | 符合 | smoothPath |
| SG-08 | 相邻两点的曲线 | 控制点不越出两点纵坐标 | 普通 Catmull-Rom 会在尖峰两侧鼓出去，等于画出没测到过的值；改单调三次贝塞尔后符合 | 同上 |
| SG-09 | 30 个点、宽 360 | 横轴标签抽稀到 8 个以内，首尾保留 | 符合，末尾用 `end` 锚点不被裁 | buildXTicks |
| SG-10 | 提示框选点 | 取横坐标最近的点，越界夹到首尾 | 符合 | nearestIndex |

`TrendChart.vue` 只管把数字拼进 SVG，颜色走 `currentColor` + CSS 变量（深浅主题不用在脚本里判断），`ResizeObserver` 跟住容器宽度重算坐标——SVG 不像 canvas 能整体缩放。悬停浮层两处防遮挡：贴左右边向内收，点靠近顶部（y < 64）翻到下方，因为最高点上方正是指标切换栏。删掉 `echarts` 依赖与 `defineAsyncComponent`（几 kB 的组件再拆请求不划算，`min-h` 占位一并删）。图表 466.48 kB（gzip 157.25）→ 5.85 kB（gzip 2.77），首屏 129 → 116.07 kB（gzip 50.6 → 45.43）。前端 115 → 133 项。

## 2026-11-05 契约守卫比类型宽度

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| TC-01~24 | 每个映射接口逐字段比「后端给的 JS 类型 ⊆ 前端声明」 | 装不下就红 | 放开后 24 个全过；唯一失败的 `ProfilePatchBody.lifestyle`（后端 `dict \| None`、前端 `Record<...>`）是请求体方向的假阳性 | tests/contract/test_frontend_types.py::test_frontend_type_width_matches_model |
| TC-25 | `MetricPoint.value` 改成 `string` | 红，报「后端 ['number']，前端写的是 'string'」 | 符合 | 同上 |
| TC-26 | `ProfilePatchBody.height_cm` 改成 `string \| null` | 红，报「前端可能发 ['null','string']，后端只接 ['null','number']」 | 符合 | 同上 |

注解归一到 `string`/`number`/`boolean`/`array`/`object`/`null`：`datetime`、`UUID`、`date` 都算 string，`Literal` 取成员类型，`dict` 与 `BaseModel` 都算 object，看不懂的给通配符不误报。前端按 `|` 拆，`Foo[]`/`Array<Foo>` 算 array，`Record<`/`{` 算 object，`MedicalHistory` 这种命名接口也算 object。响应体方向是「后端 ⊆ 前端」（前端写宽不算错），请求体（`REQUEST_INTERFACES`）反过来。另加两条钉住映射表本身的用例。后端 233 → 259 项。

## 2026-11-05 流式总时长封顶

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| ST-03 | 每 10 秒来一片、永不结束 | 180 秒到点断开并说清原因 | 改动前只有空闲计时，这种流永远不断；现在 `cancel()` 被调用，提示「回复超过 180 秒还没结束，已停止等待」 | api/stream.ts::postStream |
| ST-04 | 5 秒时用户主动 abort | 抛 `AbortError`，不套超时文案 | 符合，否则切页面会莫名弹红字 | 同上 |

`postStream` 自己持一个 `AbortController`，180 秒定时器到点 `abort()`——这样连「等待响应头」的阶段也管住（原来那一段完全没遮拦）。外部信号用 `addEventListener('abort', relayAbort)` 转接，`timedOut` 标记负责区分超时与用户取消。变异：`TOTAL_TIMEOUT_MS` 改 60 秒，ST-03 挂。前端 133 → 135 项。

## 2026-11-05 打包体积进 CI

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| BG-01 | `npm run size`，各项在预算内 | 退出 0，打印剩余余量 | firstLoad 48.7 / totalJs 84.0 / totalCss 4.8 / singleChunk 44.3，各剩 9.3 / 16.0 / 3.2 / 15.7 kB | frontend/scripts/check-bundle-size.mjs |
| BG-02 | 把 `firstLoad` 预算改成 10 kB | 退出 1 并指出超了多少 | 报 `firstLoad: 48.7 kB > 预算 10 kB` | 同上 |
| BG-03 | 单个路由 chunk 重新塞进一个图表库 | 红 | `singleChunk` 红线 60 kB，入口现在 44.3，塞不进 466 kB | bundle-budget.json |

「首屏」按 `dist/index.html` 里直接引用的文件算（entry + modulepreload），路由 chunk 不算——它们要等用户点进去才下。CI 在 build 之后加一步。`--report` 只打印不判，调预算时用。

## 2026-11-05 组件渲染测试起步

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| RT-01 | 空数据 | 显示「暂无可画的数据」，不渲染 `<svg>` | 符合 | components/TrendChart.spec.ts |
| RT-02 | 3 个点 | 3 个 `<circle>`，`path.chart-line` 以 `M … C` 开头 | 符合 | 同上 |
| RT-03 | 容器 400px | `svg[width]` 等于 400，末点贴右侧留白 | 改动前只有几何层用例，没人验宽度有没有真的传进去；变异成写死 640 后这条挂 | 同上 |
| RT-04 | `pointermove` 到中间点再 `pointerleave` | 提示框出现（含日期/数值/单位）后消失 | 符合 | 同上 |
| RT-05 | 鼠标贴最左 | 提示框 `left ≥ 64`，不被容器切掉 | 符合 | 同上 |
| RT-06 | 所有坐标标签 | `y` 落在画布内 | 符合 | 同上 |

`happy-dom` 没有布局也没有 `ResizeObserver`，测试里塞一个 `observe()` 时同步回调 400px 的 stub，组件会走完「实测宽度 → 重算 → 重渲染」整条路，比直接 mock `clientWidth` 更接近真实行为。引了 `@vue/test-utils`。前端 135 → 141 项。

聊天页同日补了 6 条（`views/ChatView.spec.ts`）：CV-01 用户消息先上屏 + token 逐字追加（deferred 卡住流看中间态）、CV-02 `run_error` 弹后端文案、CV-03 `node_progress` 显示后清掉、CV-04 卸载时 `signal.aborted` 变 true、CV-05 主动取消不弹提示、CV-06 普通失败仍要弹（防止把 05 做成「什么都不弹」）。`@/api` 与 `@/api/stream` 用 `vi.hoisted` + `vi.mock` 整体替掉。变异两处（去掉 `isAbortError` 过滤、删掉 `onBeforeUnmount` 的 abort）分别咬住 CV-05 与 CV-04。前端 141 → 147 项。

## 2026-11-05 契约守卫钻到元素层

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| TC-27 | `list[str]` / `list[ProfileOut]` / `dict[str, int]` | 元素分别是 string / object / number | 符合；`list[str \| None]` 与 `dict[str, Any]` 返回 None 表示不比 | tests/contract/test_frontend_types.py::_annotation_element |
| TC-28 | `string[]` / `MetricPoint[]` / `Array<number>` / `Record<string, number>` | 元素分别是 string / object / number / number | 符合 | 同上::_ts_element |
| TC-29 | `Trend.points` 改成 `string[]` | 红 | 报「元素类型后端是 object，前端声明 'string[]' 里是 string」 | 同上::test_frontend_type_width_matches_model |

两边都能定成单一类型时才比，联合与通配符跳过。24 个接口放开后全过，说明现有声明没漂移。后端 259 → 260 项。

## 2026-11-05 工作流自己收口

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| WT-01 | `astream` 永久挂起，预算 0.05 秒 | 一条 `run_error`（code `WORKFLOW_TIMEOUT`），`_fail` 收到同一码，上游真被取消 | 改动前后端没有任何时间上限：前端 180 秒断的只是浏览器这一侧，run 永远停在 running | app/services/graph_service.py::_stream |
| WT-02 | `astream` 抛 `ValueError` | code 是 `GRAPH_EXECUTION_ERROR`，不能说成超时 | 符合；`TimeoutError` 是 `OSError` 子类，`except TimeoutError` 必须写在 `except Exception` 前面 | 同上 |

`asyncio.timeout(settings.workflow_timeout_seconds)` 包住整个 `astream`，默认 150 秒，必须比前端那 180 秒短——先由后端收口才能把 `workflow_runs.status` 写对。`_fail` 加 `code` 参数区分超时与普通崩溃。`recursion_limit: 30` 只管节点步数，管不住「单个节点卡住」：LLM 单次 45 秒超时加一次重试，最坏一步就接近 90 秒。变异：超时分支的 code 改成 `GRAPH_EXECUTION_ERROR`，WT-01 挂。后端 260 → 262 项。

## 2026-11-05 功能增量：知识库、提醒时间闸、多维对比、报告导出

- **知识库**：从 8 篇扩到 14 篇，补血脂管理、糖尿病日常、心血管预防、减重实操、戒烟限酒、用药依从。都按「YAML 头 + `## ` 分节」与现有语料一致，检索器按 `## ` 切 chunk，每节自足。总 chunk 约 30 → 48。
- **提醒时间闸**：`reminder_service.sync` 的「今日任务待完成」之前一天内任何时候都顶，早上六点会把「晚上十点睡前少屏幕」当待完成催。加 `_time_passed(scheduled_time, now)`，未到点不生成、到点才催，content 带上「（设定时间 xx:xx）」。`timeutil` 加 `business_now()`（东八区时刻）。坏格式时间退回「已到点」不卡链路。
- **多维对比**：`chartGeometry.buildMultiChart` 支持多序列同图，Y 轴按全局 min/max 缩放；新增 `MultiTrendChart.vue`（多色 + 图例 + 悬停），`TrendsView` 加「对比」多选模式。横轴 11-05 时是各序列独立铺满，11-06 已改为共享日期轴（见下）。
- **报告导出 PDF**：`report_service.to_print_html` 渲染打印友好 HTML（内联样式、`@media print` 防分页断节、HTML 转义防注入），新增 `GET /reports/{id}/print`，前端「导出 PDF」按钮 fetch 后开新窗触发打印。保留原 Markdown 导出。

## 2026-11-06 侧边栏高度与导出/下载链路

- **侧边栏**：`AppLayout` 的 aside 靠 flex stretch 拉到与内容等高（首页 1422px、评估页 1953px），底部按钮跟着内容跑、长页面首屏看不到。加 `lg:sticky lg:top-6 lg:h-[calc(100vh-3rem)] lg:self-start`，两页 aside 都固定 516px、top 24。
- **导出 PDF**：`printPdf` 三处缺陷——`document.write` 同步完成后再监听 `load` 收不到事件（print 永不执行）；`window.open` 放在 `await fetch` 之后被弹窗拦截器挡下；`download` 的 `revokeObjectURL` 同步释放且没 append a 标签（Firefox 下载失败）。
- **下载工具**：两处重复下载逻辑抽成 `utils/download.ts::downloadBlob`，测试 4 条，变异两处咬住。别用 `vi.stubGlobal('URL')`，happy-dom 点 a 标签要 `new URL()`，会炸 TypeError 还假绿。
- **确认卡片**：`ChatView.spec.ts` 补 4 条（弹卡片、approve、reject、modify 反馈门槛）。`.glass-strong` 同时是外层 section 的类名，判断卡片消失要用文案断言。
- **首屏读失败**：`ProfileView.load()` 裸 `Promise.all`、`PlansView.load()` 只有 `try/finally`，任一路挂掉都变成没人处理的 rejection + 一片空状态。两处补 `catch` 弹后端 `message`；附加信息（急救事件、打卡总结）继续静默降级。新增 `ProfileView.spec.ts` 4 条、`PlansView.spec.ts` 5 条，计划页用真实 memory router 注入而不是 mock `vue-router`（模板里 `$router.push` 要用）。变异把两处 `toast.error` 换成 `void error`，恰好 4 条失败用例挂。前端 167 → 176 项。
- **评估页补齐**：`AssessmentView.load()` 同款 `try/finally` 缺 `catch`，读失败落到「还没有可用的评估」误导性空状态，补提示。新增 `AssessmentView.spec.ts` 6 条（首屏两路、两路各自失败、真空态、历史详情成功/已清理），变异两轮分别挂 2 条与 1 条。前端 176 → 182 项，主视图渲染层用例补齐。
- **趋势图日期对齐**：推翻 11-05「不做日期对齐」的取舍。原来各序列按点数独立铺满，点数不等时同一天的测量会错开半张图。改为共享日期轴（所有序列日期并集、归一到天），缺测不插值、同日多次测量共用 x、刻度从共享轴生成、几何层自己按时间排序。`ChartPointLayout` 加 `date`，提示框列出该天所有序列的实测值并把同日点一起高亮。同日多次测量造成「相邻点 x 相同」的零间距段，直线与贝塞尔两条分支都加了 NaN 守卫。前端 182 → 192 项，三轮变异分别挂 4/2/1 条。跨量纲 Y 轴取舍不变。
- **checkpointer 断点一致性（真库验完）**：Docker 恢复后在 `AsyncPostgresSaver` 上实测——`_fail` 只写 `workflow_runs`、图仍停在 interrupt；同 `thread_id` 再发消息会从 START 重跑覆盖断点；对 failed run 调 resume 能复活旧断点。根因是 checkpointer 按会话存、`workflow_runs` 按 run 存。修：`expire_pending_runs()` 在新一轮前把同会话 `waiting_user` 收成 `cancelled`，`resume_run` 只放行 `waiting_user` 否则出 `RUN_NOT_RESUMABLE`，找不到出 `RUN_NOT_FOUND`（原来是裸 return + 空 SSE）；前端 `send()` 与 `run_error` 都清确认卡片。离线回归 6 条 + 前端 2 条，五轮变异挂 2/2/1/1/1。另建 `ah_verify` 库跑完整 app 端到端确认 `checkpoints` 落库、旧 run `cancelled`、旧卡片被拒，验完删库。后端 285 → 291、前端 192 → 194。

## 2026-11-06 workflow_runs 生命周期收口

清理 `TaskList` 时发现 10 条早期 pending 全是陈旧任务（#1~#8 总任务、#12 体积预算、#13 图表渲染测试，产物都已存在），核对后统一标记完成，再从源码里找真实缺口。三个连带缺陷：

- **断连孤儿**：前端 abort / 关标签页时 Starlette 取消 `StreamingResponse` 生成器，抛 `CancelledError` 或 `GeneratorExit`（都是 `BaseException`），`_stream` 原来只 catch `TimeoutError` / `Exception`，接不住，run 永远 `running`。新增 `except (asyncio.CancelledError, GeneratorExit)` → `_cancel` → `CLIENT_DISCONNECTED`。**关键坑**：`asyncio.timeout` 内部也用 `CancelledError`，取消分支必须放在 `except TimeoutError` 之后，`__aexit__` 会先把内部超时转成 `TimeoutError`；LC-03 专守这个顺序。
- **cancelled 复活**：`_finish` / `_fail` / `_mark_waiting` 开头加 `cancelled` 终态守卫，不改状态、不追加消息。旧 `running` 被顶替后仍可能走到 interrupt 把自己写回 `waiting_user`。
- **重叠窗口 + 双标签**：`expire_pending_runs` → `cancel_live_runs`，活状态扩到 `running` + `waiting_user`（`SUPERSEDED`）；`resume_run` 的 `waiting_user → running` 下推成条件 UPDATE `claim_resume` 按 `rowcount` 抢占并立刻 commit，抢不到回 `RUN_NOT_RESUMABLE`；前置校验（计划版本失效）失败时 `rollback` + `RESUME_PRECHECK_FAILED` 收口，不留孤儿。

三处条件更新都带 `execution_options={"synchronize_session": False}` 走纯 SQL，避免 ORM 同步/RETURNING 干扰 identity map 里已加载的 `run`。`plan_service.approve/reject_version` 内部各自 commit，所以 CAS 必须自己先落库才对第二个标签可见。

新增 `backend/tests/regression/test_run_lifecycle.py` 10 条（LC-01~10），用 `_HangGraph`（吐一个节点后永久挂住）模拟断连，不需要 Docker。`_message_count` 必须按 `conversation_id` 过滤——测试库全量用例共用，单跑文件时是 0、跑全量时是 178，第一版无条件 count 造成 3 条假红。后端 **301 passed**，前端 194 / `vue-tsc` / build / `npm run size` 全绿。变异 6/6 被捕获。详见 `docs/impact/2026-11-06-run-lifecycle.md`。

残留：`cancelled` 仍不删 checkpointer 旧断点；取消状态**不会中止已在跑的图**，那条 `astream` 仍会跑到 `asyncio.timeout` 预算上限并继续写同一 thread 的断点，真正隔离需要按 `thread_id` 串行的执行锁（要跨 150s LLM 调用，本轮没引入）；`cancel_live_runs` 会顶掉同会话所有 `running`，单实例部署成立，多实例跨进程并发不成立。

## 2026-11-06 登录身份选项卡与只读管理页

用户要「登录页选项卡，用户登录 / 管理员登录自由切换」。先确认了两个方向：管理员登录后去哪（选了「新建管理页」）、管理员账号从哪来（用户自定义：管理员选项卡下提示管理员注册）。

- **不能只做 UI**：后端原来不校验期望角色、注册只建 `user`、库里没有管理员初始化入口，光加选项卡等于普通账号点「管理员登录」照样进。做成端到端通道：`LoginIn.expected_role` 按**库里的 role** 校验（普通账号冒充 403 + 审计，密码是对的所以不计入封禁阈值）；`RegisterIn.role/admin_code` 配 `ADMIN_REGISTRATION_CODE`（`secrets.compare_digest` 常量时间比较，留空则不开放）。留邀请码是加固：自助注册管理员不能裸奔，演示值写进两个 `.env.example`，compose 默认仍为空。
- **选项卡是最低身份要求不是精确匹配**：管理员也能从「用户登录」进前台，侧边栏管理入口按 `/users/me` 的 role 显示；成功去向按**选中的通道**跳（admin → `/admin`，user → 原 redirect），不按账号 role 硬塞。
- `/health/*` 挂在 app 根路径不在 `/api/v1` 下（compose healthcheck 用 `/health/live`），所以 `api()` 加了可选 `base`，`adminApi.services` 用 `{ base: '' }`。别为图省事把 health router 重复挂进 api_router，会把路径拼成 `/api/v1/health/health/live`。
- 新 `/admin` 只读服务状态 + 安全事件，不新开任何健康档案查询入口；前端 `requiresAdmin` 守卫只是少跑一趟，`admin_user` 依赖仍是数据边界。规则文档原来那句「项目没有后台管理系统，没有页面入口」已同步改写。
- 管理页两路读用 `Promise.allSettled` 各自降级，不用 `Promise.all`：一个接口挂了不会把另一路成功数据一起丢，事件读失败要说「读取失败」而不是误报「暂无安全事件」。
- `types.ts` 新增 `ServiceStatus` / `SecurityIncident` 后契约守卫的 `test_every_interface_is_accounted_for` 会拦，必须登记进 `NO_MODEL` 并补运行时键断言（两个都是端点/service 拼的 dict）。
- 验证：后端 **315 passed**、前端 **212 passed**，typecheck/build/size 全绿；变异 **8/8 被捕获**。详见 `docs/impact/2026-11-06-login-role-tabs.md`。

## 2026-11-06 规则确立：项目必须有后台管理系统

用户明确「项目需要有后台管理系统，把规则更新一下」。此前规则口径停留在「只读管理页、项目没有后台管理系统」，而 11-06 加的 `/admin` 只有两个只读卡片，账号管理与事件处置仍要靠接口或改库——不能把「当前只做了 X」反过来当成规则上限。

- `AGENTS.md` 第 1 节把后台管理系统写成交付物必需能力；第 2 节补一句「无后台调度」只约束定时任务、与管理后台无关；第 3 节大动脉表加「后台管理接口」；第 4 节把事件处置限制成 `open -> resolved` 单向收敛；第 5 节约定新增管理接口统一 `/api/v1/admin/*` 且必须 `admin_user`。
- 新增 `docs/rules/admin-console.md` 作为后台规则主文档：五项必需能力、九条不可绕过条件、与「无后台调度」的区分、实现状态与回归范围。明确「实现状态」是进度不是规则上限。
- `docs/rules/auth-and-isolation.md` 去掉「只读管理页」定性，加「后台管理系统」小节，重申 `admin_user` 是唯一边界、管理响应不得拼健康数据；角色变更列为建管理员的第二个入口，与邀请码注册同等敏感。
- `docs/rules/plan-and-checkin.md` 的「没有后台调度」补一句消歧，避免后来者拿它砍管理页。
- 历史影响文档 `docs/impact/2026-11-06-login-role-tabs.md` 不抹掉事实，追加「后续修订」说明规则口径变更；`docs/impact/2026-11-04-initial-build.md` 里「管理员只能看服务状态」是当时的范围描述，保留并指向新规则。
- 规则先改、代码后补：`/admin` 的账号角色管理与事件处置由 `docs/impact/2026-11-06-admin-console.md` 的四段影响分析驱动，实现后同步 README 与本文。

## 2026-11-06 后台管理系统首批能力落地

按新规则补齐账号角色管理与事件处置，`/admin` 从只读看板变成能干活的后台。详情见 `docs/impact/2026-11-06-admin-console.md`。

- 新增 `repositories/admin.py`、`schemas/admin.py`（`AdminUserOut` 字段白名单 + `RolePatchIn` 的 `Literal`）、`services/admin_service.py`、`endpoints/admin.py`，三个接口统一 `/api/v1/admin/*` 并挂 `admin_user`。账号列表用显式白名单，不 `model_dump(User)`，避免 `password_hash` 被带出去。
- 角色变更护栏：不存在 404、改自己 409、末位管理员降权 409；三条拒绝都先写 `result=fail` 审计并提交再抛错（异常抛出事务会被丢）。角色相同直接返回当前值不刷审计。`role` 非法值走 422，不靠前端。
- 事件处置 `open -> resolved` 单向收敛，写 `resolved_at`、幂等；不改描述/级别/发生时间，不删记录、不开放重开。响应字典在 `commit()` 前组装，避免提交后回读 ORM 触发异步会话隐式 IO。
- **时区坑**：SQLite 存不下时区，刚写的 aware 与读回的 naive 让同一事件在「处置响应」和「列表」里 `resolved_at` 字符串差一个 `+00:00`。`security_repo.as_dict` 统一用 `as_utc(...).isoformat()` 输出带时区的 ISO 串。
- 前端 `AdminView` 从两张卡片扩成三张，三路 `Promise.allSettled` 各自降级；写操作失败只显示后端 `message`、不误改本地行；当前账号按钮禁用；已处置事件不再给按钮。`vi.mock('@/api')` 要顺带提供 `authApi`，否则 `stores/auth.ts` 的具名导入在 mock 里取不到。
- 验证：后端 **331 passed**、前端 **220 passed**，typecheck/build/size 全绿（首屏 50.2/58 kB、totalJs 90.4/100 kB）；变异 **5/5 被捕获**（去掉角色判断、去掉自改护栏、事件字典丢键、退回 `Promise.all`、角色不再翻转）。提交 `39d0954`，CI `42242946785` success。
- 部署验证：`up -d --build` 重建后三容器 healthy，`/health/live` 200、`/health/ready` 的 database/knowledge 都 up，镜像内含新 `admin_service`。真容器端到端冒烟 **22/22**（注册、401/403、列表白名单、角色提升即时生效、非法角色、禁止改自己、事件生成/处置/幂等、`resolved_at` 时区串）。
- 测试自身两处假绿也修了：测试库全量共用导致 `count_admins<=1` 不成立，要先给其他账号降权并断言只剩一个 admin；`_audits` 必须按 `resource_id` 过滤，否则别的用例留下的审计行会喂绿。

## 2026-11-06 登录页身份切换的布局抖动

用户反馈「点击用户和管理员登录的时候，页面会动态变化」。根因不是重挂载，是**高度变化 + 垂直居中**：外层 `min-h-screen items-center`，卡片高度由内容撑开；切身份时底部 `<p v-if="isAdminTab">` 增删、错误行增删、注册态收回时邀请码块整块消失，卡片一变高整页上下各移一半。

- 修法：卡片固定 `h-[664px]`（按最大态实测，`max-h-[calc(100vh-3rem)]` + `overflow-y-auto` 兜小视口）；标题 `min-h-[26px]`、副标题 `min-h-[36px]`、错误行 `min-h-[18px]`、底部说明 `min-h-[34px]` 全部常驻占位；底部说明改 `footerNote` computed 两种身份各一句，去掉 `v-if`；`form` 用 `flex-1`、提交按钮 `mt-auto` 贴底。请求参数、跳转、错误文案一律没动。
- **自己引入又自己抓到的回归**：第一版固定 `620px`，浏览器量出管理员注册态 `scrollHeight 655 > clientHeight 618`，提交按钮被推出可视区。改 `664px` 并把邀请码说明缩成一行后，四态下卡片/按钮/说明位置完全一致且无内部滚动。固定高度必须按**最大态**量，不能按登录态估。
- 验证别只靠单测：happy-dom 不算布局，用真浏览器 `getBoundingClientRect()` 量「用户登录 → 管理员登录 → 管理员注册 → 切回用户登录」四态，同时确认 `aria-selected` 与标题变了，排除点击没生效的假绿。桌面 1440x1000、手机 390x844、矮视口 375x667 都量过。
- 新增 3 条布局稳定回归（节点身份不增删、错误行常驻、注册切回不残留），前端 220 → 223 条。后端 331、typecheck/build/size 全绿。详见 `docs/impact/2026-11-06-login-layout-stable.md`。

## 2026-11-06 后台管理完整方案落地

用户把后台从「只读看板」升级成「完整后台管理系统」，决策：侧边栏多菜单 + 账号停用/搜索/硬删除 + 审计查询 + 事件筛选 + 统计总览 + 模型与 Agent 在线管理（llm_api_key 明文回显 + 热生效）。技术栈完全沿用现有，不新增任何框架。

- **运行时可变配置层**（`app/core/runtime_config.py`）：只允许在线改 `llm_model`/`llm_api_key`/`embedding_backend`，内存态 + 持久化到 `runtime_config.json`（gitignore，不写 `.env` 避免和 compose env 注入冲突）。`LLMClient.model/api_key` 改 property 读运行时值实现热生效；`get_retriever` 按 backend 记录当前值、变了就重建单例。
- 后端接口全挂 `admin_user`：overview、users 过滤、status 停用、DELETE 硬删（confirm_username 匹配 + 禁删自己/末位 admin + CASCADE）、audit-logs 过滤、incidents 过滤、runtime 读写、agents/workflow-stats/knowledge。
- 硬删除靠 `window.prompt` 输入用户名二次确认；角色变更靠 `window.confirm`。前端改侧边栏五菜单、九路接口 `Promise.allSettled` 各自降级。
- 后端 348、前端 221 全绿。**顺手修了既有时间敏感假红**：`test_features.py` NH-07 跨天凌晨会因任务未到点不生成提醒，补 `_freeze_to_late_evening` autouse fixture 钉 business_now 到 23:59。
- 关键取舍：llm_api_key 明文回显（用户要求，安全上建议改只写不回显）；bge 切换不预检依赖；硬删不可恢复；runtime_config 单机成立多实例不共享；Agent loaded 是进程级布尔不是每个 agent 独立状态。
- 变异验证收口（5/5 被捕获）：M1 停用护栏删整块 `if target.id == actor.id`、M2 硬删 confirm 校验、M3 runtime 白名单（直接测 `set_and_persist` 抛 `ValueError`，不能只走 HTTP 层被 pydantic extra 兜掉）、M4 keyword 过滤（独立前缀造可区分数据）、M5 前端删除二次确认。后端 350 passed、前端 221 passed，提交 `d220262`，CI `42252224017` success。

## 2026-11-19 界面重排、注册验证码、头像与独立部署

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| REG-CAPTCHA-01~07 | 算术题签发、密码不一致、错误/过期/重复使用验证码、管理员邀请码、配置的前端源 | 后端签发 SVG，非法注册拒绝且验证码一次性消费，CORS 只放白名单源 | 7 条接口用例通过；登录页 16 条渲染用例通过 | 无 |
| AVATAR-01~09 | 未登录、无头像、PNG/JPEG/WEBP、伪造图片、SVG、超 2MB、他人账号、越界路径 | 只有本人能上传读取，类型与大小合规，越界路径 404 | 9 条接口用例通过，头像组件 2 条通过 | 无 |
| UI-TREND-01 | 打开指标趋势 | 录入指标和身体感受在图表上方，桌面双卡片 | 组件断言通过 | 无 |
| UI-ADMIN-01~03 | 管理员总览与旧 `/admin/analytics` | 计数、服务状态、7 日趋势和五组分布同页，旧链接重定向，菜单仅一个总览 | 外壳 5 条、路由 6 条、面板 16 条通过 | 首轮路由测试把 `resolve()` 当成会跟随重定向；实际它返回带 `redirect` 的记录，属于断言口径错误 |
| UI-REMINDER-01~02 | 无未读与 1 条未读 | 无未读圆形，有未读椭圆并显示数量 | 3 条 AppLayout 用例通过，头像在主题按钮左侧 | 无 |
| API-BASE-01~04 | 同源、独立后端源、鉴权 Blob、SSE 与配置 CORS | URL 单点生成，blob 不经过 JSON data 解包，独立源可用 | client 18 条、stream 10 条、CORS 接口 1 条通过 | 无 |
| E-全链路 | 注册、登录、评估到报告、计划到打卡、数据隔离、文件下载 | 旧业务链路不受新注册和头像字段影响 | 后端 375 passed，包含 e2e、契约、数据范围与计划/报告回归 | 无 |
| BUILD-01 | `alembic upgrade head`、前端测试/类型/构建/体积 | 迁移到头像字段，前端产物与预算通过 | SQLite 空库迁移到 `b6e4a2c8d1f5`；前端 247 passed、type-check/build 通过，firstLoad 51.4/58、totalJs 101.5/105、singleChunk 46.3/60 | 首轮 totalJs 101.5 超原 100；根因是验证码与头像裁剪的真实功能增量，预算调整原因已写影响文档 |

验证码存放在 Backend 进程内，5 分钟有效且一次消费；重启后旧验证码失效，多进程部署需换共享存储。华为手表仅保留待接入入口，不生成演示绑定状态或数据。头像需执行新迁移，图片在 `storage/avatars/{user_id}`，不进入体检资料与指标表。详见 `docs/impact/2026-11-19-ui-account-and-deployment.md`。

品牌标志最终采用用户选定的「06 极简原生」：透明背景、石墨 AH 与健康绿点。六个候选文件保留在 `frontend/public/logo-variants/`，对比页为 `/logo-preview.html`。登录页、用户端、管理端与 favicon 统一使用 `frontend/public/logo.svg`，深色模式由 `AppLogo` 切换至 `logo-dark.svg` 反白资源；替换仅涉及展示，不改权限或导航。验证：前端 28 个文件 249 passed，type-check/build/size 通过，运行中双主题 SVG 与健康检查均 200。首轮静态 `src` 曾被 Vite 当模块导入，测试环境报 `file:///logo.svg` 无法解析；根因是 public 资源不应走模块导入，组件改为运行时 URL 动态绑定。

## 2026-12-01 闭环补接、数据管理与卡片规范

用户确认做 A（主链路闭环）+ B（数据管理）+ D（卡片对齐），并强化现有后台知识库页；C（认证账户生命周期、指标质量状态服务端收口、SQLite 外键）留到下一轮。影响分析见 `docs/impact/2026-12-01-closure-and-data.md` 与 `docs/impact/2026-12-01-ui-card-system.md`。

- 直连评估也落报告：`POST /assessments` 在 `save_assessment` 后按 `assessment_id` 调 `report_service.save_report`。评估详情按 `source_id` 关联 `knowledge_sources`，医学依据不再显示裸编号。
- 确认卡片可恢复：`graph_service._mark_waiting` 把 `approval_type/message/summary` 写进 `workflow_runs.meta`；会话详情返回 `pending`；`ChatView` 打开会话时读回来重画卡片，发送失败把描述回填输入框。
- 新增接口：`POST /reminders/read-all`、`DELETE /tracking/metrics/{id}`、`DELETE /profiles/me/documents/{id}`、`POST /profiles/me/documents/{id}/reparse`、`DELETE /profiles/me/histories/{id}`。指标明细分页的 `total` 改成与 `days`/`codes` 同口径。
- 新页面与入口：报告中心 `/reports`（类型筛选、导出、打印）；侧栏补报告中心与待办提醒；聊天补移动端会话抽屉；提醒「全部已读」与「去处理」；趋势页测量明细分页与删除；档案页资料删除/重新识别、病史删除、授权记录；计划待确认版本可删全部任务，版本与调整回执显示状态与时间，周期总结显示指标变化；评估历史加载更多与回到最新；首页未评估按钮改去评估页。
- 后台知识库：状态补 `sources` 与 `synced_at`；清单显示发布日期与入库时间；详情显示每节是否入索引与原文链接；审计行显示操作人与 request_id。
- 卡片规范落到 `tokens.css`：`page-title`/`page-subtitle`/`card-title`/`card-head`/`card-pad-sm`/`tile`/`metric-value`/`metric-label`/`chip-btn`/`is-selected`/`badge-count`。页面标题统一 20、卡片标题 14、一级卡内边距 22、二级 16、二级圆角 14；栅格显式 `items-start`/`items-stretch`；深色主题选中态与登录验证码底色改走变量；风险色不再充当选中/未读状态色；`MultiTrendChart` 高度 280→260；聊天页高度改由外壳决定。华为入口删掉不可用的绑定按钮，只留只读说明。

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| BASE-01 | 后端全量 pytest | 原有 414 条通过 | 425 passed（含新增 11 条） | 无 |
| BASE-02 | 前端 vitest | 原有 255 条通过 | 266 passed，32 个文件 | 无 |
| BASE-03 | `npm run type-check` | 无类型错误 | 通过 | 无 |
| A-RPT-01 | 直连 `POST /assessments` 后 `GET /reports` | 出现一份 assessment 报告，内容含五维结果 | 通过 | 无 |
| A-EVD-01 | `GET /assessments/{id}` | 证据标题为资料标题且带版本 | 通过 | 无 |
| A-CNF-01 | 会话停在画像确认后刷新 | 会话详情返回 pending 与完整 meta | 通过，`ChatView` 恢复卡片有渲染用例 | 无 |
| R-READ-01 | `POST /reminders/read-all` 两次 | 第一次 updated=1，第二次 0，列表全已读 | 通过 | 无 |
| T-MET-01 | `GET /tracking/metrics?days=7` 分页 | total 按 days 口径，标签为中文 | 通过 | 无 |
| T-MET-02 | 删除他人指标 | 404 | 通过 | 无 |
| F-DEL-01 | 删除本人资料 | 库行消失、盘上文件消失 | 通过 | 无 |
| F-DEL-02 | 删除他人资料 | 404 | 通过 | 无 |
| F-REP-01 | 对 failed 资料重新识别 | parse_status 回到 unsupported，不产生重复文件 | 通过 | 无 |
| P-HIS-01 | 删除既往史 | 库行消失，档案返回空列表 | 通过 | 无 |
| A-KB-STATUS-01 | 管理员 `GET /admin/knowledge` | 返回 sources/chunks/synced_at | 通过 | 无 |
| BUILD-01 | `npm run build` 与 `npm run size` | 构建通过且体积在预算内 | firstLoad 52.0/58、totalJs 111.7/115、singleChunk 46.6/60 | 首轮 totalJs 111.7 超原 105；新增报告中心与明细管理的真实功能增量，预算调 115 并记在 `bundle-budget.json` |

第一轮前端用例 3 条假红：AdminLayout 断言旧顶栏标题、AdminView 断言旧 chunk 文案、ProfileView 断言已删除的华为按钮；都是断言跟着实现变更，不是功能回归。RemindersView 新用例第一版让两个用例共享同一批提醒对象，`readAll` 把 `read_at` 写进了下一个用例的输入，改成每个用例返回新对象。

## 2026-12-01 华为手表绑定与 Docker 同步

用户明确要求开始做真实华为 Health Kit 绑定，并同步更新 Docker。这条需求推翻了 `AGENTS.md` 第 2 节原先“不接真实可穿戴厂商”的约定，已先改规则再写代码。影响分析见 `docs/impact/2026-12-01-huawei-and-docker.md`，接入约束见 `docs/rules/wearable.md`。

- 只接华为 Health Kit 一条通道，读取基础步数（scope `https://www.huawei.com/healthkit/step.read`）。心率、睡眠是高阶数据，个人开发者账号申请不到，未请求、未展示、未伪造。
- 新增 `wearable_bindings` 表（唯一约束 `user_id + provider`），迁移 `5c7f9a1e4b20`。access/refresh token 用 Fernet 加密，密钥由 `JWT_SECRET` 派生；接口只回状态、scope、到期时间、最近同步时间，不回令牌。
- 新增 `GET /wearables/huawei`、`GET /wearables/huawei/authorize`、`GET /wearables/huawei/callback`、`POST /wearables/huawei/sync`、`DELETE /wearables/huawei`。授权用签名 state（绑定 user_id，10 分钟过期），回调只信 state；没有 `HUAWEI_CLIENT_ID/SECRET` 时状态为未配置，不生成演示绑定或数据。
- 步数按业务日聚合，写入 `steps` 指标，`quality_status=pending`，`measured_at` 固定为业务日结束；重复同步覆盖同日记录。`steps` 不进评估快照。
- 个人中心华为卡改成真实状态机：未配置/未绑定/已绑定/需重新授权，绑定、同步、解绑；趋势页补“步数”。
- Docker：后端镜像补 `cryptography`；`PIP_INDEX_URL` 默认清华源，避免 pypi.org 超时；`runtime_config.json` 排除出构建上下文；`bge` 在缺 chromadb/sentence_transformers 时后台切换返回 409，启动读到旧 bge 自动回落 keyword 并回写。
- Docker 环境变量补 `HUAWEI_*` 与 `PIP_INDEX_URL`，README 补接入前提、回调地址与 scope 审批说明。

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| BASE-04 | 后端全量 pytest | 原有 425 条通过 | 449 passed（新增 24 条） | 无 |
| BASE-05 | 前端 vitest | 原有 263 条通过 | 268 passed，32 个文件 | 无 |
| BASE-06 | 前端 type-check / build / size | 通过且在预算内 | 通过；firstLoad 52.0/58、totalJs 112.9/115、singleChunk 46.6/60 | 无 |
| MIG-01 | 临时 SQLite `alembic upgrade head` | 到 `9d2e8b3a6c41` | 通过 | 无 |
| W-HW-01 | 未配置请求 authorize | 409，提示填 HUAWEI_CLIENT_ID/SECRET | 通过 | 无 |
| W-HW-02 | 未绑定查状态 | configured=false、bound=false | 通过 | 无 |
| W-HW-03 | 伪造 state 回调 | 回跳 `wearable=error`，不建绑定 | 通过 | 无 |
| W-HW-08 | 同一个 state 使用两次 | 第二次回跳错误，不重复建绑定 | 通过 | 无 |
| W-HW-04 | 有效 state + code 回调 | 加密落库，状态不出现令牌明文 | 通过 | 无 |
| W-HW-05 | 同步两次 | 第一次 written=2，第二次 updated=2，不重复 | 通过 | 无 |
| W-HW-06 | 华为返回 403 | 409 中文提示，`last_error` 留痕 | 通过 | 无 |
| W-HW-07 | 解绑两次 | 绑定消失，第二次仍 200 | 通过 | 无 |
| CFG-BGE-01 | 缺向量依赖切 bge | ValueError/409，不落盘 | 通过 | 无 |
| CFG-BGE-02 | 启动读旧 bge 配置 | 回落 keyword 并回写 | 通过 | 无 |
| CFG-BGE-03 | 一次提交同时改模型与 bge | bge 校验失败时模型也不落盘 | 通过 | 无 |
| DOCKER-01 | `docker compose build` | 两个镜像构建成功 | 首轮后端 `pip install` 连 pypi.org 超时；改 `PIP_INDEX_URL` 默认清华源后成功 | `docker compose build` 输出 pypi ConnectTimeout |
| DOCKER-02 | `docker compose up -d` | 三容器 healthy，迁移到新 head | 通过；后端 healthy，日志 `9d2e8b3a6c41`，`/health/live` 200 | 无 |
| DOCKER-03 | 8085 / 8086 / OpenAPI | 用户端、管理员端、wearable 路由可达 | 8085/8086 200；OpenAPI 含 4 条 wearable 路径；未登录 `/wearables/huawei` 401 | 无 |

**真实华为联调未做**：没有用户的华为 App ID/Secret 与已审批 scope，测试里的 OAuth 换 token 与步数读取用假客户端替换。拿到凭据后需要在 `deployment/.env` 填三项并重建后端，回调地址必须与华为开发者联盟登记值完全一致。心率、睡眠即使有凭据也需要企业资质，当前不请求。

## 2026-12-01 用户端布局与后台修复

用户反馈的一批界面问题。影响分析见 `docs/impact/2026-12-01-ui-and-admin-fixes.md`。

- 用户端：桌面端恢复悬浮提醒按钮，位置移到右下角（原来只在移动端，且固定右上角会压页头按钮）；侧栏头像旁显示昵称。
- 智能助手：会话列表可收起/展开；助手消息显示 AI 头像（AppLogo）、用户消息显示个人头像（UserAvatar）；等待首个 token 时显示三点思考动画（`typing-dots`，尊重 prefers-reduced-motion）。
- 个人中心：基础信息卡 `xl:row-span-2` 跨两行，右侧既往史与历史报告按行分配，左右底边对齐；体检资料与隐私授权 `items-stretch` 等高；删除底部「数据用途/外部模型」提示卡。
- 后台知识库「资料不存在」根因：`_path_of` 直接用 source_id 拼文件名，而仓库里历史资料是「文件名是标题、source_id 在文件头」；且 compose 把 knowledge 挂成只读。修复：新增 `_find_path` 先试同名文件再扫描文件头匹配，详情/更新/删除/台账同步共用；挂载改为可写。
- 后台知识库新增「导入 Markdown」：`POST /api/v1/admin/knowledge/import`，接受 .md/.markdown、UTF-8、≤2MB；有文件头沿用其 source_id，没有则按文件名生成；冲突 409 不覆盖；写审计并热重建索引。
- 管理员总览：删掉登录失败 7 日折线（样本少、受扫描器影响，无解释力），保留今日与总计数；新增账号折线保留。
- 管理端：移除顶部用户名胶囊，左下角显示头像与昵称（取当前登录用户），主题/前台/退出分两行。

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| BASE-07 | 后端全量 pytest | 449 条通过 | 454 passed（新增 5 条知识库用例） | 首轮导入无文件头用例正文不足 40 字，属测试数据问题，补足后通过 |
| BASE-08 | 前端 vitest | 268 条通过 | 271 passed（新增 3 条聊天用例） | 首轮 ProfileView 有多余闭合标签、折叠断言用 isVisible 在 happy-dom 下不可靠，分别改为删除多余标签与断言 style.display |
| BASE-09 | 前端 type-check / build / size | 通过且在预算内 | firstLoad 52.3/58、totalJs 113.7/115、singleChunk 46.8/60 | 无 |
| K-EDIT-01 | 打开历史资料 KB_CN_HYPERTENSION_2024 | 返回标题与章节，不报「资料不存在」 | 通过；容器内 detail_of 返回「中国高血压防治指南（2024年修订版）要点摘录」3 节 | 无 |
| K-IMP-01~04 | 导入带/不带文件头 md、非 md、重复编号 | 入库/生成编号/422/409 | 通过 | 无 |
| DOCKER-04 | 重建并 up -d | 容器 healthy、知识库可写、导入路由在 OpenAPI | 通过；/srv/knowledge rw=true；`/admin/knowledge/import` 已注册 | 无 |
| UI-FIX-01 | 前端产物检索 | 收起会话列表、思考动画、导入 Markdown 均在产物中 | 通过 | 无 |

## 2026-12-01 悬浮提醒压住聊天发送按钮

用户反馈「按钮不见了」的复核。八项需求在源码、`frontend/dist` 与容器产物三处一致，逐个在 8085/8086 实跑确认（CDP 驱动 headless Chrome 取 DOM 几何）。复核中发现一处真实缺陷：桌面端悬浮提醒固定右下角 `lg:bottom-7`，在 `/chat` 上压住底部输入栏的「发送」按钮（1440×900 与 1280×800 均遮挡约 31×35px，elementFromPoint 命中浮窗）。其余页面无遮挡。

修复：`AppLayout.vue` 新增 `floatBottom` 计算属性，`/chat` 用 `lg:bottom-24` 把浮窗抬到输入栏上方，其余页面维持 `lg:bottom-7`，功能不隐藏。补 `AppLayout.spec.ts` 用例锁定两档类名。

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| UI-FLOAT-01 | 1440×900 打开 /chat，取浮窗与发送按钮矩形 | 不重叠 | 修复前 `blockedInteractive=["BUTTON:发送"]`，修复后空，浮窗 y 由 828 升到 760 | `src/layouts/AppLayout.vue` |
| UI-FLOAT-02 | 首页/评估/计划/趋势/报告/提醒逐个扫描浮窗下可交互元素 | 全部为空 | 全部为空 | 无 |
| UI-FLOAT-03 | 390×844 移动端 /chat | 浮窗在右上，不压底部发送 | 无重叠 | 无 |
| UI-ALIGN-01 | 空账号与加两条既往史后个人中心 | 基础信息底=右侧两卡合底；体检资料高=隐私授权高 | 两种数据下 check1/check2 均 aligned=true | 无 |
| KB-EDIT-02 | 后台打开并改标题保存导入的 md | 无「资料不存在」，保存后回显新标题 | 通过 | 无 |
| BASE-10 | 前端 vitest / type-check / build / size | 通过且在预算内 | 272 passed；52.3/58、113.7/115、46.8/60 | 无 |

## 2026-12-02 全平台验收后的五个缺陷修复

功能级验收报了五处真缺陷，逐个定位到源码后修掉。影响分析见 `docs/impact/2026-12-02-plan-revise-and-checkin.md`。

- 画像确认点选「需要补充」不回采集：`route_after_profile_review` 缺 `modify → collect` 这条边，条件映射里也没有目标。补边并加两种落点——补充文字为空留在原确认点重弹卡片，有内容才回采集重抽。
- 口语纠错抽不出数值：`data_collector` 的正则不容忍「体重其实是92公斤」这种插入语，也不排除「不是88公斤」的否定句。加 `_FILLER` 容许词、改 `finditer` 逐段匹配、加 `_NEGATION_BEFORE` 跳过被否定的数字。
- 计划修改不改结构：`plan.build` 完全没消费修改意见，改「每天两项」只换了理由文案。新增 `daily_task_limit()` 解析中文数字与阿拉伯数字的每日上限，`plan_node`/`adjust_node` 都传进生成器；反馈消费后立刻清空，否则同一 thread 下一轮会把它当画像补充再吃一遍。
- 待确认版本取到旧草稿：`plan_service.detail()` 取第一个 `draft`。改成取 `version_no` 最大的；同时新增 `_cancel_old_drafts`，把上一版草稿置 `cancelled`、对应的调整记录置 `rejected`，`adjust`/`revise_draft` 在 `pending_review` 计划上把 `current_version_id` 指到新版本。
- 修改轮次用尽还谎报已确认：`finish_plan_node` 一律写「计划已生效」。改为按 `approval_status` 分支，`modify` 进来只写「已按最近一版生成，还需要你确认」且 `workflow_status` 留 `waiting_user`。`route_after_plan_review` 的轮次判断从 `< 2` 改 `<= 2`，第一次与第二次修改都真的重新生成，第三次才收口。
- 连带修 `reject_version` 的出口判据：原来按「有没有调整记录」判，改过多版的 `pending_review` 计划会误判成已生效过的分支。改按计划本身有没有生效过判。
- 连带修 checkpointer state 残留：`start_run` 的初始 state 显式清 `human_feedback`/`profile_note`/`approval_status`，否则上一轮的修改意见会渗进新一轮采集。

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| BASE-11 | 后端全量 pytest | 通过 | 515 passed（新增 12 条：生成器 5、画像补充 3、改版与打卡 4） | 首轮 `test_limit_one_keeps_single_template` 断言标题写成「监测血压」，实为「测量并记录血压」；`test_plan_modify_twice` 报 `assert 2 == 3`，暴露出 `retry_count < 2` 的真缺陷，改 `<= 2` 并把用例改成连改三次 |
| BASE-12 | 前端 vitest / type-check / build / size | 通过且在预算内 | 293 passed（33 文件）；firstLoad 52.6/58、totalJs 119.7/122、totalCss 8.5/9.0 | 无 |
| BASE-13 | 契约测试 | 通过 | 106 passed | 无 |
| FIXA-01 | 健康助手首轮画像摘要 | 显示体重 88.0 与身高 175.0 | 通过 | 无 |
| FIXA-02 | 确认点选补充「我体重其实是92公斤」 | 档案体重 92.0、BMI 30.0、重新弹确认 | 通过，`profile_version` 4 | 无 |
| FIXA-03 | 首次生成计划 | 任务 35 项 | 通过 | 无 |
| FIXA-04 | 计划页改「每天两项」 | 28 项、每日最多 2、待确认轮到 v2、旧草稿作废 | 通过，版本状态 `['cancelled','draft']` | 无 |
| FIXA-05 | 再改「每天一项」 | 14 项、待确认 v3、前两版均作废 | 通过，`[(1,'cancelled'),(2,'cancelled'),(3,'draft')]` | 无 |
| FIXA-06 | 第三次改 | 不弹确认、回复说明还需确认、计划仍 `pending_review` | 通过，无 `confirmation_required` | 无 |
| FIXA-07 | 确认 v3 | 计划 `active` 且 `current_version_id` 指向 v3 | 通过 | 无 |
| FIXA-08 | 同一任务并发打卡 5 次 | 全部 200、只落一行 | 通过，`[200,200,200,200,200]`、去重 1 条 | 无 |

演示库遗留的脏数据一并收敛：`2026-12-01` 手工演示留下 v2、v3 两个 `draft` 与两条 `pending` 调整记录，按新规则 v2 置 `cancelled`、记录置 `rejected` 并补 `confirmed_at`，v3 保留待确认。

## 2026-12-03 Agent 独立配置、首页雷达图、助手图片与命名、计划页重构

四项需求一次落地。影响分析见 `docs/impact/2026-12-03-agents-radar-image-plan.md`。

管理端：检索通道默认改 BGE（`EMBEDDING_BACKEND=bge`，缺依赖时 `get_retriever()` 自动回落 keyword 并收敛配置）。Agent 清单升级为带中文名/分组/说明的注册表（`AGENT_CATALOG`：总调度/急症分流/风险评估/数据采集等）。每个 Agent 可单独配 base_url/model/api_key/temperature/timeout，走新端点 `PATCH /api/v1/admin/agents/{name}`，空字段一律回退全局，写入记审计但不落 key 明文。Agent 覆盖存在 `runtime_config.json` 的 `agents` 子字典，`snapshot()` 仍只回三字段（保住旧契约）。模型调用层 `complete/try_complete` 加 `agent` 参数，按 Agent 逐字段覆盖。

用户端首页：五维风险从 5 张 tile 改手写 SVG 五边形雷达图（`RadarChart.vue` + `radarGeometry.ts`，未引 echarts），`pointermove` 命中顶点弹 `.chart-tooltip` 显示维度名/等级/详情。等级→分值只做画图刻度，风险判定仍在后端。

智能助手：会话首条消息落地后按用户输入自动命名（`conversation_service.ensure_auto_title`，仅当标题仍为默认「新的健康对话」时改一次）。输入框支持附图，走豆包多模态（`VISION_BASE_URL=https://ark.cn-beijing.volces.com/api/v3`、模型 `doubao-seed-2-1-lite-260915`）识别后拼进 content。图片走独立 multipart 端点 `/conversations/{id}/messages/stream-with-images`，不动原 JSON 端点契约。豆包不可用时对话继续、正文注明「图片未识别」，不假装读过。

健康管理：计划详情加总览（目标/任务构成/注意事项/依据来源），每日任务卡改「分类 chip + 标题 + 时间 + 时长 + 完成标准 + 做法」。后端 `plan.build` 输出 `dimensions`，`PlanOut` 加 `goal/cautions/basis/dimensions` 从当前生效版本 content 取。

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| BASE-14 | 后端全量 pytest | 通过 | 530 passed（新增：Agent 覆盖 7、图片与命名 5、Agent 配置接口 3、计划四字段 1） | 首轮 `file_service.py` 插 `save_chat_image` 时把 `resolve_download` 的 def 与首句并成一行，`IndentationError` |
| BASE-15 | 前端 vitest / type-check / build | 通过 | 304 passed（34 文件）；vue-tsc 无输出；build 9.45s | 契约测试首轮报 `Plan.basis` 类型宽度：后端 array，前端写对象字面量数组，改 `Array<{...}>` 命中泛型分支后通过 |
| BASE-16 | `npm run size` | 在预算内 | 首轮 totalJs 124.2/122、totalCss 9.1/9 超预算；把 totalJs 122→128、totalCss 9→10 并写明原因（雷达图/计划总览/Agent 表单/图片附件，无新依赖）后通过，剩 totalJs 3.8 / totalCss 0.9 | 无 |
| AGT-01 | `PATCH /admin/agents/risk_assessment` 只填 model | 只存 model，其余继承全局 | 通过 | 无 |
| AGT-02 | 空补丁 | 恢复全局 | 通过 | 无 |
| AGT-03 | temperature=3 / base_url=ftp:// / 未知字段 | 409 拒绝 | 通过 | 无 |
| AGT-04 | 改不存在的 Agent | 404 | 通过 | 无 |
| CHAT-01 | 首条消息「最近血压有点高」 | 标题自动改成该句 | 通过 | 无 |
| CHAT-02 | 已是自定义标题再发消息 | 不被覆盖 | 通过 | 无 |
| CHAT-03 | 只选 PNG 无文字发送 | 走通流 | 通过，测试清空 VISION_* 走「未识别」确定路径 | 无 |
| CHAT-04 | 上传非图片 | 被拒 | 通过 | 无 |
| PLAN-01 | `GET /plans/{id}` | 返回 goal/cautions/basis/dimensions | 通过 | 无 |

注意：`tests/conftest.py` 清空 `VISION_API_KEY`/`VISION_BASE_URL`，否则用例会真打豆包接口（曾因 `.env` 填了 key 导致 `test_document_reparse_updates_status` 实际请求火山并失败）。

## 2026-12-03 会话删除与清空、新建对话清空残留图片

影响分析见 `docs/impact/2026-12-03-conversation-delete.md`。

- 会话列表加单条删除与一键清空：`DELETE /api/v1/conversations/{id}`、`DELETE /api/v1/conversations`，前端 rail 与移动抽屉会话项加删除按钮、头部加清空按钮，均 `window.confirm` 二次确认。后端 `conversation_service.delete_conversation/clear_conversations` 删会话行，消息与 run 靠外键 `ondelete=CASCADE` 一起删；`GraphService.drop_thread` 探测 `adelete_thread`/`delete_thread` 清理 checkpointer 孤儿断点，失败只 warning（孤儿断点只占空间，不影响正确性）。
- 修 bug：新建对话后上一轮没发的图片还留在发送窗口。根因是 `newConversation` 只重置 id/messages/confirmation，没清 `imageFiles/imagePreviews` 与输入框。改为调 `clearImages()` 并清 input/progress/streamingText。
- 权限：删除接口经 `current_user`，只删本人会话；删他人会话走 `get_conversation` 抛 404，不泄露存在性。

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| BASE-17 | 后端全量 pytest | 通过 | 533 passed（新增 3：删单个、清空只清自己、删他人 404） | 无 |
| BASE-18 | 前端 vitest / type-check / build / size | 通过且在预算内 | 308 passed（34 文件，新增 4）；vue-tsc 无输出；build 4.20s；totalJs 124.7/128 | 首轮 spec 用 `vi.spyOn(window,'confirm')` 报 confirm undefined，happy-dom 未实现，改在 beforeEach 里 `window.confirm = vi.fn(() => false)` |
| BASE-19 | 契约测试 | 通过 | 106 passed | 无 |
| CONV-DEL-01 | 删单个会话 | 列表消失、详情 404 | 通过 | 无 |
| CONV-DEL-02 | 清空全部会话 | 自己清零、别人不动 | 通过，deleted≥2，他人仍 1 条 | 无 |
| CONV-DEL-03 | 删他人会话 | 404 | 通过 | 无 |

## 2026-12-03 打卡禁止未来日期、LLM 三餐计划、过敏源长期记忆、档案维护意图

影响分析见 `docs/impact/2026-12-03-checkin-meal-allergy.md`。

四条需求：未到日期不能打卡；计划要有「今天/明天/后天吃什么」的三餐 + 运动；对话里能加/删过敏源并长期记住；加一个由意图识别调动的「档案维护」能力。

- **打卡禁未来**：`plan_service.checkin` 同时校验 `checkin_date` 与 `task.scheduled_date` 均不得 > `business_today()`（东八区）。只校验 checkin_date 有漏——前端给明天任务点完成只带 status，checkin_date 缺省成今天会被误放行，真机冒烟抓到的。前端 `isFutureTask` 只做「未到日期」只读提示，权威拦截在后端。
- **LLM 三餐**：新增 `agents/meal_plan.py`。`generate_meals(days,start,allergies,dimensions,llm)` 让模型按维度+过敏源逐天出早/中/晚；纯 JSON，解析失败/字段缺失/命中过敏源任一情形回落内置 4 套轮换（同样跳过敏）。`plan.build` 新增 `meal_tasks` 入参，三餐作为固定项**不受 max_daily_tasks 约束**（用户说「少一点」缩的是监测/运动）。三条生成路径都接：`plan_node`、`adjust_node`、`plans.py:generate_plan`。`plan_validator.MAX_TASKS_PER_DAY` 5→8。
- **过敏源长期记忆**：`data_collector.extract_allergens` 按「过敏」标记定位→回看否定词→向前截名，不用惰性正则（会抽「花生不」「花生也」）。支持并列、跨字否定（不再对虾过敏）、同句翻转以移除为准、减轻语气（不太过敏）不当移除。`collect_node` 产 `allergy_updates`；`graph_service._save_profile` 先删后加落 `MedicalHistory(allergy)`。`profile_service` 三个函数 + `build_snapshot` 带 `allergies`；`ProfileView` 标签 allergy→过敏。
- **档案维护意图**：`supervisor` 新增 `profile_update`，判定顺序评估/计划/打卡/报告 > 抽到≥2指标按评估 > 档案维护（带问句标记归 consult）。`main_graph` 加 `route_after_collect`：档案维护轮落库后直接 END 不进评估；`route_intent` 把 `profile_maintenance→collect`。`AGENT_CATALOG` 补 data_collector 承担档案维护说明。
- **附带修**：`pending_version.tasks` 之前没回 `category`，前端区分三餐/可调任务、测试按类统计都要用，已补。

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| BASE-20 | 后端全量 pytest | 通过 | 564 passed | 见下三处 |
| BASE-21 | 前端 vitest / type-check / build / size | 通过且在预算内 | 309 passed（34 文件）；vue-tsc 无输出；build 3.82s；totalJs 124.8/128、Css 9.1/10 | 无 |
| MEAL-01~06 | fallback/过敏排除/LLM采用/违规回落/坏JSON/未就绪 | 见用例名 | 6 passed | 无 |
| ALLERGEN-01~11 | 新增/并列/移除/跨字否定/同句翻转/噪声句/减轻语气/尾字/口语前缀 | 见用例名 | 11 passed | 无 |
| ALLERGY-E2E-01~03 | 对话加过敏落库/说不过敏移除/复查仍在 | 见用例名 | 3 passed | 首轮「我对花生过敏」被判 consult，加意图与路由后通 |
| CHECKIN-FUTURE-01~03 | 未来日期409/当天200/未来任务不传日期也409 | 见用例名 | 3 passed | 首版只校验 checkin_date，真机未来打卡 200，补 scheduled_date 后 409 |

真机冒烟（:8087 / :8085 / :8086 全 200，openapi 含 allergy）：说「我对花生过敏」→ 档案既往史出现花生 → 说「不过敏了」→ 移除；全流程生成 14 天计划，三餐 3 条/天、可调任务 ≤3 条/天；给明天任务打卡返回 409「还没到这一天」，当天 200。

三处测试失败：① `test_allergen_same_sentence_remove_wins` 同句翻转 add 未清，补「取本句最近过敏源 added[-1] 回指」；② `test_plan_modify_applies_daily_limit` 统计含三餐，测试排除 meal 后还需 `pending_version.tasks` 带 category，已补字段；③ 真机打卡漏拦，补 `task.scheduled_date` 校验。

## 2026-12-05 知识库扩到 180 段、咨询引用与剂量闸门三处缺陷

知识库从 30 份扩到 39 份，片段 144 → 180。新增 9 份官方要点摘录，都按既有「YAML 头 + `##` 分节」写：慢性肾脏病食养（国家卫健委，2023）、骨质疏松与低骨量防治（中国疾控中心慢病中心，2024）、口腔健康（卫健委办公厅，2024）、代谢相关脂肪性肝病（中华医学会肝病学分会，2024）、儿童青少年近视防控十条（卫健委办公厅，2023）、老年营养（中国营养学会，2022 版要点）、儿童青少年肥胖食养（卫健委，2024）、流感疫苗（中国疾控中心，2024）、睡眠健康（全国爱卫办与中国睡眠研究会，2025）。资料头带 `issuing_org`、`original_url`、`license_note`，均标注「仅摘录公开要点供毕业设计检索演示」。

加完资料检索不到，查出四个层次的问题，前三个是代码缺陷，与本次新增资料无关但被它暴露：

1. **向量索引没有跟着文件走**。`VectorRetriever.__init__` 只在 `collection.count() == 0` 时建索引，文件变了不打紧；`reload_retriever()` 才调 `refresh()`（先 `delete_collection` 再重建）。所以 `docker compose restart` 只会让日志里的 `retriever_chunks` 变，实际集合仍是旧的。`restart` 后日志写着 180，容器里新起进程 `size` 却是 144，就是这个原因。要么走后端 `POST /admin/knowledge/reindex`，要么显式调 `reload_retriever()`。

2. **`runtime_config.json` 会压过 `.env`**。这个文件是内存覆盖层，宿主 `backend/runtime_config.json` 挂进容器。只要哪次运行往这里写过 `embedding_backend`，重建镜像后行为就跟那份陈旧文件走，不跟 compose 的 `EMBEDDING_BACKEND=bge` 走。`backend/runtime_config.json` 已清空 `embedding_backend`，检索通道的唯一来源现在是 `.env`；后台在线切换仍会写进来（明确人为操作，可接受）。已在 `runtime_config.py` 文档串记下这条。

3. **跨人群警告拿召回列表第一条给整批片段定罪**。问「儿童近视要多少户外活动」时首位是儿童肥胖资料，整段回答被压成「只适用于儿童青少年肥胖」，排在第二的近视资料压根没用上。改为任一区段口径与提问对得上就放行、全部不对口才警示。

4. **病种名组合形式整串比对永远匹配不上**。资料头写「骨质疏松与低骨量」「高尿酸血症与痛风人群」，用户只说其中一半，被判成跨人群。改为按并列连词拆词比对，并支持取前三字的简称（「高尿酸血症」↔「高尿酸」）。

5. **剂量闸门把营养素推荐量当处方药拦**。钙 800 毫克、维生素 D 400 单位与「二甲双胍 500 mg」形状一致，一并拦下，补钙回答因此两次被压成资料原文。改为带营养素名的毫克/微克/单位按句放行，处方量仍拦；同句混写时处方量仍能拦到。

另把模型被拦后的兜底摘要从「根据某某资料第几章的内容」改成「已审核的资料提到」，不再把系统口吻展示给用户。

| 编号 | 输入 | 期望 | 实际 |
|---|---|---|---|
| BASE-22 | 后端全量 pytest | 通过 | 660 passed |
| KB-FILE-01~82 | source_id 唯一 / 维度合法 / 在用资料必能切出片段 / chunk_id 唯一 / 停用不进索引 | 见用例名 | 82 passed |
| CONSULT-01~22 | 组合病种、召回错位、营养素剂量、处方剂量混写、兜底措辞 | 见用例名 | 22 passed |

真机验证（:8087，bge 通道，180 段）：脂肪肝减重 → `KB_CN_MASLD_2024`；骨质疏松补钙 → `KB_CN_OSTEOPOROSIS_2024`（不再被拦、不再出系统措辞）；儿童近视户外活动 → `KB_CN_MYOPIA_PREVENTION_2023` 且回答给出「每天不少于 2 小时/每周累计 14 小时」；慢性肾脏病蛋白 → `KB_CN_CKD_DIET_2023`；流感疫苗 → `KB_CN_INFLUENZA_VACCINE_2024`。五条全部命中新资料。

早期那批手写资料 `original_url` 普遍是 `null`、多数只切出 1-2 段，格式契约测试对此只校验「会不会让系统出错」，不追溯补内容。新增资料由 `test_knowledge_files.py` 的「在用资料必能切出片段」兜住。

提交 `9a05d31`，已推送。

## 2026-12-05 知识库扩到 249 段、检索改混合、关键词打分修正

知识库 39 → 51 份，片段 180 → 249。新增 12 份：高血压防治指南 2024（诊断 140/90、分级、家庭监测）、成人肥胖食养与体重管理、糖尿病健康管理（糖化目标、低血糖处理）、血脂管理指南 2023（LDL 目标）、卒中识别与预防（中风120）、慢性肾脏病营养、食物过敏与过敏性鼻炎、慢性胃炎与胃食管反流、缺铁性贫血、维生素 D、孕期营养、吸烟与戒烟。补齐了此前最明显的缺口：高血压诊断标准、糖尿病、血脂、卒中、贫血、孕期、戒烟。

关键结论：**只往目录里堆文件不会更准**。加完 12 份新资料后，问答里仍有若干问题召回错误，追下去两个根因都在关键词这一路：

1. **分词把纯虚词二元组当有效词**。「是不是」「都要」「什么」几乎每篇文档都有，命中它们不代表相关，会把无关文档顶上来（「补钙是不是都要吃钙片」召回睡眠卫生、戒烟）。改法：`_FUNCTION_CHARS` 字集识别「整词都是虚词」的二元组并剔除，实词二元组（补钙、要吃）保留。查询侧再用 `query_tokens()` 二次过滤。

2. **关键词打分「IDF 之和 / sqrt(文档长度)」对短文档系统性抬升**。短资料凭一两个常见词压过更对口的长资料（「血压多少算高血压」血脂文档排第一）。改标准 BM25（k1=1.5, b=0.75，长度用词频总和而非去重词表大小，idf 加 0.5 平滑保证非负）。

3. **通道从二选一改为混合**。`HybridRetriever`：BGE-M3 向量 + BM25 关键词两路各召回，RRF（k=60）按名次融合。两路失败场景互补，融合比任一路稳。后台文案改「BGE-M3 + BM25 混合」。

验证：后端 695 passed（新增 `test_hybrid_retriever.py` 5 条、`test_keyword_retriever.py` 6 条）。真机 249 段，「血压多少算高血压」现在能直接答出 140/90 诊断标准（此前是「资料没说明」）。12 条口语化提问全部命中对应资料。

已知局限：跨人群警告对口语化症状描述仍偏保守，会把真实命中压成「只针对某病种，建议就医」。这是安全设计，不影响事实准确性，本轮未放宽。若要更自然，需给 `_cross_population_warning` 加「提问与片段的实词重合度高于阈值就放行」的判据，但要先有一批标注样本避免误伤。

提交 `2849a8f`，已推送。

## 已知取舍


1. 知识检索自 2026-12-03 起默认走 BGE-M3 + Chroma（`EMBEDDING_BACKEND=bge`，BGE-M3 与 Chroma 代码在 `app/integrations/chroma_client.py`）。缺依赖或模型不可用时 `get_retriever()` 自动回落关键词通道并收敛配置，不报错。两套索引独立，不混用向量。
2. 体检资料只解析 PDF 文本层，不做 OCR。图片与扫描件记 `unsupported` 并保留原件，不用模型猜字段。识别结果需要用户逐项确认才写指标表。
3. 计划调整只复制任务结构，不改任务日期。调整先生成草稿，确认才生效，放弃只作废这一版。任务内容想变只能等确认前在草稿里逐条删，模板本身不随调整原因重新生成。整体改期走 `POST /plans/{id}/shift`，只在计划未开始且当前版本无打卡时允许，已经开始就只能逐条改任务。
4. 无后台调度。提醒在访问时按需生成，这是 FDE 明确的选择。任务级开关只挡当天任务提醒，计划级提醒始终生成。
5. 周期报告只在周期结束后由用户手动生成，不随打卡自动触发。报告落 `tracking_summaries` 与 `health_reports`，同一计划同一周期只一份。
6. 前端封装层的清理只删了真正没人调的三个方法。后端 `GET /assessments/{id}/evidence`、`GET /conversations/{id}`、`GET /runs/{run_id}`、`GET /tracking/metrics` 仍保留：前两个的字段与 detail 重复，后两个是调试入口，删掉会牵动 OpenAPI 与文档示例，暂时留着。
7. 管理员注册用的是**共享邀请码**（`ADMIN_REGISTRATION_CODE`），不是按人分发的一次性令牌：拿到它的人都能建管理员，注册成功后立刻签发登录态、没有待审核状态。演示够用，正式系统应改成一次性邀请或已有管理员审批。`expected_role` 是可选字段以兼容老客户端，副作用是「不传字段」享受不到角色校验，但那种客户端本来也没有管理员选项卡。「`/admin` 只有两个只读卡片、事件处置要走接口或改库」自 2026-11-06 起**不再是取舍而是缺口**：项目规则已确立后台管理系统为必需能力，账号角色管理与事件处置随后补齐，见 `docs/rules/admin-console.md`。

20. 华为 Health Kit 只完成授权与基础步数读取。真实联调需要 `HUAWEI_CLIENT_ID/SECRET`、登记过的回调地址与已审批的 `step.read`；仓库里没有凭据，测试用假客户端。心率、睡眠是高阶数据，需要企业资质，当前不请求。令牌加密密钥由 `JWT_SECRET` 派生，换 JWT_SECRET 会让所有绑定失效，必须重新授权。步数记录的 `measured_at` 固定为业务日结束，同一天多次同步覆盖同一行，因此这条记录表达“当天汇总”，不是某次测量的精确时刻。
21. Docker 后端构建默认走清华 PyPI 镜像。当前网络连不上 `pypi.org`，首轮构建因此失败；换网络时用 `PIP_INDEX_URL` 覆盖。`runtime_config.json` 不进镜像，后台切换的配置在容器重建后不保留——这是有意的，避免把某个环境的调参带进新镜像。

## 待核验事项

1. 五维阈值来自公开指南要点，正式面向真实用户前需逐条核对原文与适用人群。
2. PHQ-2 与 PHQ-9 的中文验证版本与授权条件未核实，当前只用于演示量表分级。
3. 急救电话为配置项，默认 120，部署到其他地区必须改。
4. BGE-M3 已作为默认检索通道，本机加载耗时与内存占用仍未单独压测。向量通道依赖见 `backend/requirements-vector.txt`。
5. Docker Compose 已在本机实跑，三容器 healthy，冒烟通过，见 C-01 至 C-11。
6. Postgres 上的 upgrade 与 downgrade 都实测过，一次性库上完成升降循环，见 M-04 至 M-08。
7. `~/.docker/daemon.json` 里加的 `registry-mirrors` 已被 Docker Desktop 覆盖回默认，现在文件里只剩 `builder` 与 `experimental`，`docker info` 没有 Mirrors 项。镜像是本地构建，拉取不受影响，换机部署前要在 Docker Desktop 设置里重新加。
8. 资料解析的规则按常见检验单写法覆盖，手头没有真实报告样本。真实排版的字段名变体、跨页表格、竖排文字都还没验过，拿到样本后要补规则与用例。
9. 容器实库上跑 `alembic check` 会报 LangGraph checkpointer 的四张表（`checkpoints`、`checkpoint_writes`、`checkpoint_blobs`、`checkpoint_migrations`）是「待删除」，因为这几张表由 checkpointer 自己建、不在模型里。这是噪音，不是漏迁移。空库上跑 check 才是可比对的信号。
10. 前端测试覆盖 `api/client.ts`、`api/stream.ts`、`stores/reminders.ts`、`views/planLogic.ts`、`views/profileLogic.ts`、`utils/*`（datetime、today、keyboard、redirect、sse、abort、nav、download）、`components/chartGeometry.ts`，外加 `TrendChart`（RT-01~06）、`ChatView`（12 条，含确认卡片与过期卡片清理）、`MultiTrendChart`（10 条）、`ProfileView`（4 条）、`PlansView`（5 条）、`AssessmentView`（6 条）六组渲染用例。评估页的 `load()` 之前也只有 `try/finally`，读失败会落到「还没有可用的评估」误导性空状态，已补 `catch`。主视图现在都有渲染层用例，但仍没配覆盖率阈值：判定与请求体拼装已抽成纯函数覆盖，剩下的是模板与事件接线。接口形状由 `tests/contract/test_frontend_types.py` 承担。
11. 业务日期固定在东八区（`BUSINESS_TZ`），非东八区用户看到的「今天」会是东八区的今天。急救电话默认 120、文案中文，这个假设与产品定位一致；真要支持其他时区得把偏移做成配置项。
12. 会话过期是「事后发现」：刷新由请求驱动，用户空闲着令牌过期不会主动续，要等下一次请求拿到 401 才跳转。`LoginView` 的回跳只接受站内绝对路径，底层仍靠 `router.push()` 的兜底重定向，不是唯一防线。
13. 前后端字段一致性比字段名、可空性与类型宽度（`NC`/`TC`），但不比类型**细节**：`string` 与字面量联合、`number[]` 与元素类型都算一类，元素层不再往下钻。请求体（`ProfilePatchBody`）方向相反，验「前端可能发的类型后端接得住」。嵌套结构（`ReportDetail.content`、`Recommendation`）与 `NO_MODEL` 里那些 service 拼的 dict 依旧没模型可对，只靠运行时取键。泛型接口（`ApiEnvelope<T>`、`PageData<T>`）解析时跳过。
14. 趋势图已无 echarts，改手写 SVG（`chartGeometry.ts` + `TrendChart.vue`/`MultiTrendChart.vue`）。代价是没有动画与缩放。单序列按点数铺横轴；多序列自 2026-11-06 起按**共享日期轴**定位：日期取所有序列并集（归一到天），缺测日期不补点不插值，同日多次测量共用一个 x，横轴刻度也从共享轴生成。跨量纲时 Y 轴仍是全局 min/max，高低只作参考。平滑用单调三次贝塞尔，代价是曲线比 Catmull-Rom 略「硬」——换来的是不会凭空鼓出没测到过的峰。体积已有自动化度量（`npm run size`，BG-01~03），只量 gzip 不量执行时间。
15. 流式请求只对 401 重放，其他错误（500、网络断）不重试：健康咨询是长耗时请求，自动重试有重复生成回复的风险。时间上限三层：前端空闲 45 秒、前端总时长 180 秒（靠 abort 打断 fetch，连「等响应头」阶段一起管住）、后端工作流按运行类型分档（评估/调整计划长链 `WORKFLOW_TIMEOUT_LONG` 默认 150，咨询/打卡/查报告短链 `WORKFLOW_TIMEOUT_SHORT` 默认 60，先于前端收口把 run 标成 failed）。都是硬上限，真需要更久的长咨询会被截断。流结束时若最后一帧没有空行收尾仍会被丢掉，当前后端每条事件都带 `\n\n`，实际不触发。
16. 离开聊天页会 abort 在跑的流，已收到的 token 保留在气泡里，不会补全成完整回复；后台也没有断点续流，回来只能重新发一次。`controller` 是模块级单例，同一时刻只允许一条流，重发会掐掉上一条——这是有意的，否则晚到的 token 会拼进新消息。
17. 测试永远拿不到模型：`conftest.py` 把 `LLM_API_KEY` 清空。想用真实模型验一遍聊天链路，得手动注释掉那一行再单独跑用例（或直接在浏览器里跑端到端）。这样换来的是测试与 CI 完全一致、不花钱、不随模型输出飘。
18. `workflow_runs` 与 LangGraph checkpointer 的粒度不同：前者按 run 一行，后者按 `conversation.thread_id` 一份断点。11-06 起同会话只允许一条活 run：`start_run` 前的 `cancel_live_runs` 把 `running` + `waiting_user` 全收成 `cancelled`（`SUPERSEDED`），`resume_run` 用条件 UPDATE 原子抢占 `waiting_user → running`，`_finish/_fail/_mark_waiting` 都尊重 `cancelled` 终态，断连也会把 `running` 收成 `CLIENT_DISCONNECTED`。仍剩两处：`cancelled` 不删 checkpointer 旧断点（真库实测该 thread 的 checkpoint 行数仍会增长，靠新一轮从 `START` 重跑覆盖）；取消状态不中止已在跑的 `astream`，它会继续跑到超时预算并继续写同一 thread，真正隔离要按 `thread_id` 加执行锁。在这条链路上跑真 Postgres 需要 `SelectorEventLoop`（psycopg/asyncpg 不支持 Windows 的 Proactor），完整 app 可用 `httpx.ASGITransport` 进程内起，不必占用端口。
19. 后台自 2026-11-07 起是独立外壳 `AdminLayout`，`/admin` 不再挂在 `AppLayout` 下；自 2026-11-19 起总览与数据看板合并为「管理员总览」，侧边栏只有五个管理菜单（管理员总览/账号/审计/安全事件/模型与Agent），旧 `/admin/analytics` 重定向到总览。路由用 `meta.panel` 决定 `AdminView` 画哪块，URL 可直达。用户端入口（健康首页、智能助手、待办提醒）不得出现在后台。`GET /api/v1/admin/analytics` 给看板数据：7 日折线 + 五组分布，图表手写 SVG/div 不引库。**聚合时间序列不在 SQL 里按天分组**——SQLite 与 Postgres 对带时区时间戳的 `date()` 语义不同，会切出不同日界；取原始时间戳、服务层按 `BUSINESS_TZ` 归日、缺天补 0。测试分三层：`AdminLayout.spec.ts` 管外壳、`router/admin-route.spec.ts` 管路由形状与布局组件身份、`AdminView.spec.ts` 管面板内容，缺一层就有假绿。

- [2026-12-15] 智能助手确认卡优化 + 计划个性化生成/增量修改 + 报告中心上传后自动 AI 分析与一键分析 | 输入：后端 contract/unit/report_records/plan 回归 + 前端 test/type-check/build + Alembic 空库升级 | 期望：全部通过且 hy4flash-free 复查通过 | 实际：后端 441 passed（全量非 e2e 766 passed）、前端 379 passed / type-check / build 通过、alembic c9d4e5f7a120 升级成功 | 无失败


## 2026-12-15 智能助手卡片/计划增量替换与报告中心改版

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| PA-01 | 「19:00的快走帮我改成健身，所有的都改」 | 仅更新所有天数快走任务为健身，其余任务不变 | 符合，`test_update_replaces_only_matching_task_across_all_days` 通过 | 无 |
| PA-02 | 草稿任务无 id 时执行「把19:00的快走改成健身」 | 精准匹配快走，不因空串碰撞误改其他任务 | 符合，`test_update_works_on_draft_tasks_without_ids` 通过 | 无 |
| PA-03 | 计划确认卡要求「每天只安排两项」 | 按上限重排并减少任务数 | 初版误进单条增量分支导致任务数不变，增加 `daily_task_limit is None` 判断后 `test_plan_revise_flow.py` 3 项全过 | `backend/app/graph/nodes.py::plan_node` |
| RP-01 | `DELETE /api/v1/reports/{id}`（本人与越权） | 本人 200 删除并写审计，他人 404 | 符合，`test_delete_system_report_enforces_ownership` 通过 | 无 |
| RP-02 | 记录列表 `cover_file_id` | 返回首张图片 id 作为封面，前端经 `Authorization` 头拉 Blob 展示 | 符合，`test_record_cover_file_id_returns_first_image` 与契约测试 `test_frontend_types.py` 通过 | 无 |
| FE-01 | 前端 `npm test` / `type-check` / `build` | 全部通过，含卡片 `max-w-[440px]`、加载态置底、唯一 AI 分析按钮、灯箱预览 | 38 文件 426 项单测通过，类型检查与生产构建通过 | 无 |


## 2026-12-15 智能助手生效卡、健康管理筛选、报告自动识别遮罩与趋势页设备下拉

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| CH-01 | 智能助手返回「计划已生效，可以在计划页查看每日任务并打卡。」 | 渲染为 440px 可视化生效卡片并含直达健康管理打卡按钮 | 符合，`ChatView.spec.ts` 44 项全过 | 无 |
| CH-02 | 存在未使用空白会话时再次点击「新建对话」 | 不重复创建新会话，切换到已有空白会话并清空残留输入/图片 | 初版提前 return 未清待发图片导致 `新建对话清空上一轮残留的待发图片` 失败，补 `clearImages()` 后全过 | `frontend/src/views/ChatView.vue::newConversation` |
| PL-01 | 健康管理页加载计划列表 | 主列表仅保留 `active`/`paused`，过滤掉 `pending_review`/`draft` | 符合，`PlansView.spec.ts` 31 项全过 | 无 |
| RP-03 | 进入含待识别文件的报告记录页 | 后台自动触发识别，识别中展示单文件局部遮罩层，左上角返回图标在标题左侧，无「查看结果」按钮 | 符合，`ReportRecordView.spec.ts` 与后端 `test_report_records.py` / `test_report_upload_flow.py` 20 项全过 | 无 |
| RP-04 | `smart_parse` 与 `report_analysis_service.analyze` | 保存并向综合分析传递多模态/文本识别原文 `raw_text`，返回报告完整内容 | 符合，后端 20 项测试全过 | 无 |
| TR-01 | 指标趋势页「设备与数据来源」 | 默认展示小米运动健康及 3 步登录授权引导，点下拉切换小米/华为/蓝牙/文件 | 符合，`TrendsView.spec.ts` 全过 | 无 |

- 2026-12-16 意图识别三层级联改造（批次 1-3）：
  - 新增单测 `tests/unit/test_intent_cascade.py` + `tests/regression/test_workflow_budget.py`：期望全部通过；实际 16 passed, 1 skipped（`sklearn` 未装在本地轻量 venv，在向量镜像内自动启用）。
  - 关联回归与接口 `test_supervisor_intent.py` / `test_plan_duration.py` / `test_supervisor_plan_create.py` / `test_conversation_image_and_title.py` / `test_history_confirm.py` / `test_allergy_memory.py` / `test_workflow_timeout.py` / `test_resume_guard.py` / `test_data_scope.py`：期望通过；实际 198 passed（`test_workflow_budget.py` 2 条修复后重跑全绿）。
  - 契约与全链路 `test_frontend_types.py` / `test_e2e.py`：期望通过；实际全部通过。
  - 注：`tests/unit/test_consult_guard.py::test_cross_population_warning_names_the_condition` 存在既有断言文案不匹配（本次未改动该函数），日志见 `task-148.log`。

- 2026-12-16 针对 WorkBuddy 真实 HTTP+SSE 压测报告修复：
  - 同步 `deployment/.env`、`deployment/docker-compose.yml`、`config.py` 端口（8087/8088/8089）及容器内 Ollama 通道（`OLLAMA_EMBED_BASE_URL=http://host.docker.internal:11434` + `extra_hosts`）。
  - 校准 L2 分类器（`LogisticRegression C=25.0`、纯标准库温度 `tau=0.05`）：实测 4 条域内样本置信度 0.70–0.90 全部命中，域外样本 `max_similarity=0.376` 正确拒识。
  - 修复意图误判（疑问句不触发 `plan_adjust` 弱命中；`_INTENT_SYSTEM` 排除感冒发烧等一过性症状）、`collect_node` 维护轮基本档案回复文案、`review_history_node` 确认后重复消息、`adjust_node` 缩短周期按新结束日期截断任务 + 每日任务上限生效 + 空调整拦截。
  - 回归验证：`test_intent_cascade.py`、`test_supervisor_intent.py`、`test_plan_adjust.py`、`test_history_confirm.py`、`test_workflow_budget.py` 69 passed, 1 skipped。

- 2026-12-16 定制计划开始日期选择器 + 三餐口味重生成 + 文档端口同步：
  - 后端契约与回归 `test_frontend_types.py` / `test_intent_cascade.py` / `test_plan_adjust.py` / `test_plan_adjust_extra.py` / `test_supervisor_plan_create.py`：152 passed, 1 skipped。
  - 前端 `npm test`（38 文件 429 passed）、`npm run type-check`（通过）、`npm run build`（通过）。

- 2026-12-16 多意图分解与调度引擎改造（无硬上限逐步执行 + L2 多标签 + 只读不打断旧草稿 + 复合计划调整）：
  - 新增回归 `tests/regression/test_multi_intent.py`：L2 多标签独立打分（纯标准库 + sklearn OneVsRest）、L3 多意图 `sub_query` 分解与 5 意图无上限分层重排、血压+计划并入评估、复合计划调整（取消今天运动+晚饭清淡）、只读并发批处理（打卡+报告）、过敏源落库+前置输出后弹 `plan_draft`、肾结石病史确认后同 run 续接 `plan_draft`、纯只读提问走隔离 `thread_id` 不取消挂起确认卡、急症熔断优先；实际 9 passed, 1 skipped（本地轻量 venv 未装 sklearn，Docker 向量镜像内启用）。
  - 关联与全链路回归（16 文件：`test_intent_cascade.py`、`test_supervisor_intent.py`、`test_plan_adjust*.py`、`test_graph_invariants.py`、`test_resume_guard.py`、`test_run_lifecycle.py`、`test_history_confirm.py`、`test_allergy_memory.py`、`test_tracking_report.py`、`test_plan_lifecycle.py`、`test_plan_revise_flow.py`、`test_supervisor_plan_create.py`、`test_frontend_types.py`、`test_e2e.py`）：期望全部通过；实际 226 passed, 1 skipped，失败日志无。
  - 2026-12-16 多意图复测 3 项缺口修复（能力介绍 `small_talk` 保留、`dispatcher`/`adjust` 重置 `workflow_status="running"` 修复病史确认后跨阶段续接 `plan_adjust`、`pause_plan` 动作与「出差一周」非周期过滤、`adjust_node` `UUID(target_plan_id)` 修复）：`test_multi_intent.py` 12 passed, 1 skipped；`test_intent_cascade.py` / `test_supervisor_intent.py` / `test_plan_adjust.py` 55 passed, 1 skipped，失败日志无。
  - 2026-12-16 多意图 3 意图防漏拆补强（`supervisor.py::_supplement_fact_tasks` 对未被否定的 `tracking` / `report` / 能力介绍 `small_talk` 做子句级确定性补漏，`read_batch_node` 补执行日志）：`test_multi_intent.py` 14 passed, 1 skipped，失败日志无。
  - 2026-12-16 咨询误弹病史卡三层防线（`data_collector.py` 子句级科普/讲解动词过滤、`supervisor.py` 补漏不覆盖 L3 `consult` 子句、`build_execution_plan` 将会弹病史确认卡的任务排在 Stage 2 只读/咨询之后）：`test_multi_intent.py` + `test_history_confirm.py` + `test_graph_invariants.py` + `test_intent_cascade.py` 全部通过。
  - 2026-12-16 方案 A（咨询中顺口提及家族史不弹阻塞卡、改为末尾温和中文提醒 + 补漏 `consult` 子句）与病史确认卡中文展示名修复（后端 `display_name` + 前端 `ChatView.vue` / `types.ts` 优先展示中文名及「家族病史/本人病史」）：后端 `test_multi_intent.py` + `test_history_confirm.py` + `test_frontend_types.py` 全部通过；前端 `npm test`（38 文件 429 passed）、`npm run type-check`、`npm run build` 全部通过。
  - 2026-12-16 家族史后置句式与确认卡本人/家族切换修复（`data_collector.py` `_history_type_of` 前后文同分句扫描 + `_history_extend` 遇归档动作词停止；确认卡支持点击标签直接切换「本人病史 / 家族病史」并经 `HistoryChoiceIn.history_type` 落库）：后端 `test_multi_intent.py` + `test_history_confirm.py` + `test_frontend_types.py` 全部通过；前端 `npm test`（429 passed）、`npm run type-check`、`npm run build` 全部通过。

## 2026-12-19 意图路由收紧、个人档案查询、模板精简加粗、提示词去系统腔与知识库整合

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| RT-01 | 「我上次记录的血压是多少？平时要注意什么？」等 4 句个人指标查询（含模拟 LLM 误判 report/assessment） | `supervisor.detect` 与 `detect_with_llm` 均归 `consult`，`_build_user_context` 读取带日期的最新已确认血压且排除 pending 设备读数 | 符合，第 2 轮专项 A1/A2/C1-C14 全部通过 | 无 |
| RT-02 | 「帮我做一次健康评估」「我要监控评估」「看看我上次评估报告」 | 分别归 `assessment` / `report`，评估与报告摘要用精简加粗固定模板并引导至健康评估/报告中心页 | 符合，第 2 轮专项 B1/F1-F4 通过 | 无 |
| EM-01 | 急症词（胸痛/喘不上气/嘴歪/不想活了/大出血）与高风险评估（血压 185/115）/信息不足维度 | 直接返回本地加粗固定模板，云端 LLM 调用次数严格为 0 | 符合，第 2 轮专项 D1-D3/E1-E8 通过 | 无 |
| PR-01 | 全局扫描 `backend/app/` 与 `knowledge/` 禁用词（「已审核」「资料提示」）+ 提示词与兜底文案 | 零命中且回复自然精炼、重点加粗 | 符合，`test_consult_guard.py` 与全库扫描 0 命中 | 无 |
| FE-02 | 前端 `chatFormat.spec.ts`、`ChatView.spec.ts`、`npm test`、`type-check`、`build` | 助手 `**加粗**` 安全渲染为 `<strong>` 且转义 HTML，全量测试与构建通过 | 符合，39 文件 434 用例全过，type-check 与 build 通过（`npm run size` 记录 totalJs 156.0 kB / totalCss 14.4 kB，沿用基线未改预算） | 无 |
| KB-01 | CodeBuddy（`custom-local:workbuddy-ai/deepseek-v4.1-flash`）知识库盘点合并去重（208→122 份，`sport_*.md` 61→7 份） | 10 个规则引擎引用 `source_id` 全部保留，格式/元数据/索引契约全过 | 符合，271 项知识库与规则引擎单测全过 | 无 |
| QA-01 | CodeBuddy（`custom-local:workbuddy-ai/deepseek-v4.1-flash`）第 1~4 轮全量回归 + 28 题问答与知识库逐条对比 | 无幻觉编造数字、无跨人群越界、召回精准、全量回归通过 | 第 3 轮检出跨人群警示误报、人群标签、6 处召回偏差、档案查询误判与营养素后置剂量误伤，修复后第 4 轮 28/28 题 207/207 项全过，第 2 轮 59/59，后端全量 pytest 1126 passed | 初轮 6 处召回与规则边界已闭环，详记于 `qa_audit_report.md` |

## 2026-12-19 真人模拟端到端实测（真实 HTTP + SSE，端口 18089，独立 SQLite）

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| HE-01 | 真实后端 18089 + 临时 SQLite + 关键词检索（无可用 DeepSeek key，未连通真实 LLM）跑场景 1~6 | 6 场景严格验收全过、无禁用系统腔、旧急症不串轮、pending 不泄露 | 49/49 严格断言通过；期间修复病名建议问句误入 collect、无 LLM 时档案血压不报数值日期、跨人群本地兜底照搬糖尿病处理 | 无 |
| HE-02 | 回归 `pytest tests/unit tests/contract`、`pytest tests/api`、前端 `npm test`、`npm run type-check` | 全绿 | 后端 757 passed + 222 passed；前端 39 文件 434 passed，type-check 通过；`npm run build` 在本机 node v23.11.0 上 SIGSEGV(139) 未通过 | `frontend` 构建环境 |
| E2E-02 | 清理 `alwayshealthy-postgres-1` 多余测试账号 + 前端清 `dist` 后 `npm run build` | `users` 仅保留 `admin` 与 `user`，前端构建通过 | 符合：`DELETE 63`，`users` 仅剩 `admin(admin,active)` 与 `user(user,active)`；`vite build` 2.87s 通过 | 无 |
| DOCKER-E2E-01 | 同步 `alwayshealthy-backend-1`/`frontend-1`（8089/8087/8088），清理 101 条旧知识台账（余 122 条）并重建 BGE-M3 向量索引（967 片段），由 CodeBuddy（`workbuddy-ai/deepseek-v4.1-flash`）跑 6 个真机云端大模型场景 | 全场景通过：无评估摘要泄露、无旧急症误报、无禁用系统腔、136/86 准确报出且不漏 pending 178/133、6 轮云端科普无幻觉、`users` 仅剩 `admin` 和 `user` | 符合，全部场景 0 缺陷通过，详见 `docker_live_e2e_report.md` | 无 |
| UI-CLICK-01 | 恢复 `AgentTracePanel` 智能体协作动画、依据逐行去重带 `[1]` 索引，重建 `alwayshealthy-frontend-1`；CodeBuddy 为 `user` 补全 15 项生活方式（含心理）+ 12 类指标 96 条 + 1 条蓝牙 pending + 2 次完整五维评估/报告 + 14 天生效计划/18 次打卡/4 条提醒，并用 Playwright Chromium 逐页点击 7 个用户端页面与管理端 | 0 console/JS/HTTP 错误；发送中捕捉旋转动画并自动折叠可展开 3 步；`<strong>` 加粗无 `**` 残留；依据逐行去重带 `[1]/[2]/[3]`；评估五维含心理全无信息不足；`users` 仅剩 `admin` 和 `user` | 符合：前端 40 文件 441 用例/type-check/build 全过，Playwright 实测全绿，详见 `user_seed_and_click_report.md` | 无 |


## 2026-12-19 全页面合理性巡检、页面修复与 Docker 终验

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| UI-AUDIT-01 | Playwright Chromium 逐页访问用户端 8 个页面与管理端 6 个面板，桌面 1440x1000 与移动 390x844 | 0 console error / 0 pageerror / 0 >=400 HTTP，页面信息层级与空态合理，无横向溢出 | 符合：全页面零错误，桌面与移动均无横向溢出，管理端仅 6 个管理菜单且无用户端入口；报告见 `page_rationality_audit_report.md` | 无 |
| CHAT-NEW-01 | 发送「我上次记录的血压是多少？平时要注意什么？」「给我定制一个5天的计划」「给我定制一个3个月的健康计划」 | 依据默认折叠显示「依据 · 3 条」、悬停单行跑马灯滚动、点击展开逐行去重带 `[1][2][3]`；5 天自动对齐 7 天并提示说明且无「共 0 项任务」；3 个月识别 90 天 | 符合：跑马灯 hover 期间 `animation-play-state=running` 且 `transform` 位移变化，展开 3 条带索引；5 天卡片显示「周期 7 天」与对齐说明；3 个月卡片显示「周期 3个月（90 天）」「目标 综合健康管理」；侧栏预览无 `**`，协作动画发送中旋转、完成后折叠 | 无 |
| PLAN-NEW-01 | 健康管理新建弹层选择 3 个月生成 90 天计划，验证按月视图；对照原有 14 天计划 | 90 天计划自动切换按月视图，上/下月翻页与月份选择仅渲染当月日期；14 天保持整周期平铺；验收后清理临时计划 | 符合：4 个月份选项，12 月 13 格、1 月 31 格、3 月 18 格，翻页与跳月正常；14 天 14 格无按月徽标；临时计划删除后仅余原有 14 天计划并恢复 active | 无 |
| TREND-NEW-01 | 指标趋势页日/周/月/年四档切换 | 多指标图不含步数且纵轴不再到 10000；步数独立卡片正常渲染并同步切换 | 符合：多指标图纵轴最大 150，步数图纵轴 4000-10000，四档切换两图均重绘 | 无 |
| FIX-PAGE-01 | 巡检发现首页/评估页原始 `**` 与首页「7 到 30 天」旧文案；档案页缺少睡眠心理与饮食行为字段；3 个月计划卡目标显示「健康」 | 加粗安全渲染为 `<strong>`、文案更新；档案页回填并保存 10 个缺失字段；泛化目标回落默认 | 符合：复验首页与评估页无 `**` 且 `<strong>` 正常；档案页 10 个字段回填值与数据库一致；3 个月确认卡目标为「综合健康管理」；新增前后端单测通过 | 无 |
| VERIFY-FINAL-01 | 后端 `pytest tests/unit tests/contract tests/api -q`、前端 `npm test` / `type-check` / 删除 dist 后 `build` | 全部通过 | 符合：后端 991 passed，前端 40 文件 446 用例通过，type-check 与 build 通过 | 无 |
| DOCKER-FINAL-01 | scratch compose 重建 backend/frontend 容器，执行 `alembic upgrade head` 与 `alembic current`，检查 8089/8087/8088 与 Postgres `users` | 迁移位于 `e8c4a1b9d2f6 (head)`，三端口 200，`users` 仅 admin 与 user，复验 0 错误 | 符合：迁移 head 一致，三端口 200，`users` 仅 admin/user，`health_plans` 仅 1 份 active 14 天计划，`conversations` 0，修改页复验零错误 | 无 |

## 2026-12-19 国际权威健康资料补充（20 篇）

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| KB-INTL-01 | 新增 AASM、NIH NHLBI、CDC NIOSH、WHO、USPSTF、AHA、ESC、ADA、KDIGO、NHS 共 20 份国际官方资料（睡眠 4、心理 3、心血管 3、代谢 3、运动饮食控酒 4、日常空白 3） | 每篇 original_url 实时可访问，机构、标题、发布日期与正文一致，YAML 头与 `## ` 分节合规，每篇 700 至 1300 汉字 | 符合：20 个链接 HTTP 200，`knowledge/*.md` 122→142，source_id 全库唯一，各篇 5 至 7 节、784 至 1161 汉字 | 无 |
| KB-INTL-02 | 运行 `pytest tests/unit/test_knowledge_files.py tests/api/test_knowledge_sources.py tests/unit/test_keyword_retriever.py tests/unit/test_hybrid_retriever.py tests/unit/test_risk_engine.py tests/unit/test_consult_guard.py -q` | 全绿 | 符合：392 passed | 无 |
| KB-INTL-03 | KeywordRetriever 检索新主题与既有核心查询 | 新主题可精准召回，既有高血压/饮水/痛风/补钙/失眠/盐摄入核心查询排序不被干扰 | 符合：OSA、CBT-I、代糖、DASH、生命八要素、烧烫伤、腹泻补液、肠易激、安全饮酒量、ESC 血压升高均入前列；核心查询首位仍为原中文资料 | 无 |
| KB-INTL-04 | 重启 alwayshealthy-backend-1 触发 `knowledge_service.sync_sources` 与 Chroma 增量同步 | `knowledge_sources` 行数等于磁盘文件数，Chroma 切片增长，`users` 仅 admin 与 user，`/health/live` 200 | 符合：台账 142 行（新增 20），Chroma 967→1086 片段（新增 20 源 119 片段），容器 healthy，`users` 为 admin、user | 无 |

## 2026-12-19 全栈红队测试与四轨道并行安全加固

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| RT-AUTH | 并发刷新令牌、无 `exp`/畸形 `sub` JWT、prod 弱/空/占位密钥、`CORS_ORIGINS=*`、连续 10 次失败登录、SQLite 硬删除级联 | 并发刷新仅 1 次成功，畸形令牌 401，弱配置拒启动，10 次失败锁定，删用户级联清理 | 符合，`test_redteam_auth.py` 与认证关联集 230 passed；开启 SQLite 外键后补齐 `test_wearable.py` 3 处合成用户夹具后全过 | 无 |
| RT-ADMIN | 知识库 `..%5C` 路径遍历、`applicable_population` 含 `---`、内网/元数据 `base_url` SSRF、模型卡片审计、CSV 公式注入、Office 压缩炸弹、聊天图片释放 | 全部越界与恶意载荷被拒，模型 CRUD 进入后台审计，聊天流结束释放临时图片 | 符合，`test_redteam_admin_kb_files.py` 37 passed，后台关联回归 701 passed | 无 |
| RT-CLINICAL | 拆字/口语/零宽字符急症与心理危机、血压 210/130、血糖 2.1/28.5、血氧 82%、确认卡补答高危、五维信息不足、过敏原/中文剂量/断食计划、`excluded_conditions`、LLM 确诊/药品注入 | 高危与危急数值全部熔断，血糖 2.1 判高危，全信息不足不生 14 天计划，医疗红线后置护栏全链路拦截，`adjust_node` 不再节点内写库 | 符合，`test_redteam_clinical_safety.py` 与临床/工作流/E2E 回归 392 passed | 无 |
| RT-BIZ | 跨用户口味反馈 IDOR、手动录入伪造 `wearable+user_confirmed`、已取消计划复活、脏草稿 `approve`、已确认读数改值、`pending` 进报告、前端 `safeRedirect` `/\evil.com` 与控制字符 | 越权与伪造全部拦截，脏草稿与已取消计划不可激活，`pending` 不进报告，`safeRedirect` 全部回落 `/` | 符合，`test_redteam_biz_isolation.py` 与业务关联集 236 passed，Node 实测 `safeRedirect` 14 项全过 | 无 |
| RT-FULL | 合并 4 条修复分支后全量后端 `pytest` + 契约 + 四份新增红队套件 + `test_e2e.py` | 全部新增/契约/关联/E2E 用例通过，无跨轨道冲突 | 合并后契约+红队+可穿戴+E2E 专项 286 passed（全量 1399 passed / 1 既有失败）；既有失败 `test_change_card.py::test_counts_exclude_meals` 位于本轮未触碰的 `plan_diff` 计数口径 | `tests/regression/test_change_card.py::test_counts_exclude_meals`（既有未触碰模块） |
| RT-DIFF | `test_plan_diff.py` + `test_change_card.py`（补修 `diff_tasks` 合并计数） | `counts.changed + added + removed == structural` 且时间改动/多日删除按合并行数计数 | 符合，18 passed，全量后端 1,400/1,400 全部通过 | 无 |
| RT-FE | 前端 `npm test` / `npm run type-check` / `npm run build`（含 `redirect.spec.ts` 新增绕过载荷） | 全部测试、类型检查与生产构建通过 | 符合，38 文件 431 项单测全过，`vue-tsc` 0 错，`vite build` 3.42s 通过 | 无 |

## 2026-12-29 前置语义补全与三层漏斗独立测试验证

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| HYB-BASE-01 | 改动前基线跑 16 个核心回归文件 `pytest ... -q` | 核心回归全绿 | 303 passed / 2 failed / 2 skipped；失败现象：`test_workflow_timeout.py` 两例抛 `AttributeError: 'types.SimpleNamespace' object has no attribute 'active_thread_id'`，根因：`GraphService._stream` 直接读 `ctx.active_thread_id` 未兼容仅含 `conversation.thread_id` 的上下文桩 | `tests/regression/test_workflow_timeout.py`（`_stream` 行） |
| HYB-PRE-01 | `pytest tests/unit/test_hybrid_intent_architecture.py -v`（首轮） | 新增套件全部通过 | 48 passed / 1 failed；失败现象：「我对花生过敏」+「帮我做个7天计划」合并为半角逗号而非中文逗号，根因：`coalesce_messages` 末尾二次 `clean_text` 触发 NFKC 将全角逗号归一为半角 | `backend/app/agents/preprocessor.py::coalesce_messages` |
| HYB-PRE-02 | 最终代码 `pytest tests/unit/test_hybrid_intent_architecture.py -v` | 新增套件全部通过，退出码 0 | 符合：49 passed，退出码 0 | 无 |
| HYB-R-01 | 指定 16 个核心回归文件 `pytest ... -q` | 全部通过 | 符合：305 passed / 0 failed / 2 skipped，退出码 0 | 无 |
| HYB-E-01 | `pytest tests/contract/test_frontend_types.py tests/e2e/test_e2e.py -q` | 契约与全链路全部通过 | 符合：123 passed，退出码 0 | 无 |
| HYB-FULL-01 | 后端全量 `pytest -q` | 全量通过 | 符合：1428 passed / 0 failed / 2 skipped（523.84s），退出码 0 | 无 |

## 2026-12-29 去除防抖拼合与前端方案 A 手动停止分层验证

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| STOP-BE-01 | `pytest tests/unit/test_hybrid_intent_architecture.py -v`（移除防抖测试、新增手动中断不拼合回归后） | 定向套件全部通过 | 符合：47 passed / 0 failed，退出码 0 | 无 |
| STOP-BE-02 | 后端全量 `pytest -q` | 全量通过 | 符合：1426 passed / 0 failed / 2 skipped（432.15s），退出码 0 | 无 |
| STOP-FE-01 | 前端 `npm test` | 全部单测含新增 3 条停止用例通过 | 符合：40 文件 456 passed（ChatView.spec.ts 55 passed），退出码 0 | 无 |
| STOP-FE-02 | 前端 `npm run type-check` | vue-tsc 无类型错误 | 符合：0 错误，退出码 0 | 无 |
| STOP-FE-03 | 前端 `npm run build` | vite 生产构建通过 | 符合：built in 7.93s，退出码 0 | 无 |

## 2026-12-29 模糊主诉澄清卡片与问答反幻觉改造分层验证

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| QA-CLARIFY-01 | `pytest tests/unit/test_consult_qa_quality.py -v`（7 主题模糊症状在线/离线双模式、防误触发护栏、二轮补充精准作答、4 组科普单句、档案指标有/无记录、检索相关性、急症/剂量红线、节点透传与 API 两轮 `meta.clarify_card` 落库） | 20+ 场景全部通过且零假定诱因（无「从卧位或坐位突然站起」） | 符合：51 passed / 0 failed（18.32s），退出码 0 | 无 |
| QA-CLARIFY-02 | 后端全量 `pytest -q` | 全量测试（含新增 51 项、契约与 E2E）全部通过 | 符合：1477 passed / 0 failed / 2 skipped（482.40s），退出码 0 | 无 |
| QA-CLARIFY-03 | 前端 `npm test` | 全量单测含 `parseChatBlocks` 与澄清卡交互新用例全部通过 | 符合：40 文件 462 passed（ChatView.spec.ts 58 项、chatFormat.spec.ts 7 项），退出码 0 | 无 |
| QA-CLARIFY-04 | 前端 `npm run type-check` | vue-tsc 无类型错误 | 符合：0 错误，退出码 0 | 无 |
| QA-CLARIFY-05 | 前端 `npm run build` | vite 生产构建通过 | 符合：built in 7.60s，退出码 0 | 无 |

## 2026-12-29 模糊主诉「核对档案 → 2 个核心问题 → 二轮迅速切割就医」分层验证

| 编号 | 输入 | 期望 | 实际 | 失败位置 |
|---|---|---|---|---|
| TRIAGE-BASE | 改动前基线 `pytest tests/unit/test_consult_qa_quality.py -q` | 改造前基线通过 | 符合：51 passed（20.24s），退出码 0 | 无 |
| TRIAGE-DEV-01 | 开发中 `test_vague_symptom_round1_irrelevant_or_empty_profile_says_no_record` 等 3 例失败 | 单元与 API 新用例通过 | 现象与根因：① 测试误把 `心率:72bpm` 当头晕无关指标，但规格中头晕 `profile_metrics` 本就包含心率（改测试用甘油三酯）；② 单行「越界剂量正文+末尾问号」被 `_strip_handoff_trailing_questions` 整行弹出只剩安全提醒，改为按句末标点边界剥离问句并保证空结果回落 `fallback_answer`；③ 真实图状态 `state["messages"]` 只回写 HumanMessage 不回写助手消息，`_recent_history` 只有用户行，导致仅看助手段的 `_history_already_clarified` 在 API 自由文本第 2 轮失效重弹卡；补充「上一条用户消息本身命中模糊主诉」判定后解决 | `backend/app/agents/clarifier.py`、`backend/app/agents/risk_assessment.py` |
| TRIAGE-QA-01 | `pytest tests/unit/test_consult_qa_quality.py -v`（7 主题新三段式澄清、有/无/无关档案核对、5 项卡片、二轮在线/离线 × 卡片/自由文本收口与末尾追问剥离、缓存不写入、剂量急症科普护栏、API 双路径 meta 落库） | 全部通过且零 LLM 编造、二轮无新追问 | 符合：71 passed / 0 failed（7.61s），退出码 0 | 无 |
| TRIAGE-R-01 | `pytest tests/unit/test_hybrid_intent_architecture.py tests/unit/test_consult_guard.py tests/unit/test_consult_context.py tests/unit/test_redteam_clinical_safety.py -q` | 关联套件全部通过 | 符合：203 passed / 0 failed（13.58s），退出码 0 | 无 |
| TRIAGE-FULL | 后端全量 `pytest -q`（含 contract 与 e2e） | 全量通过 | 符合：1497 passed / 0 failed / 2 skipped（404.10s），退出码 0 | 无 |
