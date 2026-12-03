# 2026-12-03 打卡未来日期、LLM 三餐计划、过敏源长期记忆、档案维护意图

用户一轮提了四条：

1. 计划还没到日期就能点「完成」打卡，必须禁止；
2. 计划太简陋，希望是「今天吃什么、明天吃什么」这样的三餐计划，再配运动；
3. 对话里能加过敏源、调整计划时要记得住（长期记忆），哪天说「XX 不过敏了」档案要自动移除；
4. 希望有一个「维护档案的智能体」，由意图识别来调动，通过对话维护档案。

经确认的取舍：三餐用 LLM 每日菜谱（DeepSeek 按维度+过敏源逐天生成，无网络回落规则模板）；过敏源复用 `MedicalHistory.history_type='allergy'`；档案维护不新增独立节点，扩展现有采集节点（`collect`）。

## 影响分析

### 一、打卡禁止未来日期（后端 + 前端）

- 后端 `plan_service.checkin`：`checkin_date > business_today()` 抛 `Conflict`（409）。业务日期统一走东八区 `business_today()`，不用 `date.today()`，否则跑在 UTC 机器上会差一天。
- **真机冒烟暴露的漏**：只校验 `checkin_date` 不够。前端给「明天」的任务点完成时只带 `status`，`checkin_date` 缺省成今天，于是守卫以为是在给今天打卡而放行。补 `task.scheduled_date > business_today()` 一起拦，才真正堵住「提前给未来任务打卡」。
- 前端 `planLogic.isFutureTask` + `PlansView`：未来任务只显示「未到日期」不可点，避免用户白点一次才被 409 打回。前端只是体验层，真正的权威拦截在后端。

影响面：只影响打卡入口，历史打卡记录与完成率统计口径不变。

### 二、LLM 三餐计划（新增模块 + 三条生成路径接入）

- 新增 `agents/meal_plan.py`：`generate_meals(days, start, allergies, dimensions, llm)`。LLM 可用时 `try_complete(temperature=0.4)` 让模型按维度+过敏源逐天出早/中/晚具体菜名；返回必须是纯 JSON，解析失败、长度不足、字段缺失、**命中过敏源**任一情形一律回落 `_fallback`（本地 4 套轮换菜单，同样跳过过敏源）。这样断网/无 key 时计划仍可用，且过敏源绝不会因模型抽风而破防。
- `plan.build` 新增 `meal_tasks` 入参：三餐作为固定项并入，**不受 `max_daily_tasks` 约束**——用户说「每天少一点」缩的是监测/运动任务，不是一日三餐。`plan_validator.MAX_TASKS_PER_DAY` 5→8（三餐 + 监测/运动）。
- 三条生成路径都接：`plan_node`（首次）、`adjust_node`（调整时同样读过敏源重出三餐）、`plans.py:generate_plan`（接口直生成）。

影响面：任务表新增 `category='meal'` 行；`MAX_TASKS_PER_DAY` 放宽后单日任务数上限变大，但可调任务仍受 `max_daily_tasks`（≤3）控制。

### 三、过敏源长期记忆（抽取 → 采集 → 落库 → 展示）

- `data_collector.extract_allergens`：先按「过敏」标记定位，再回看否定词、向前截取名称，而不是一条惰性正则搞增删（惰性正则会抽出「花生不」「花生也」这类脏词）。支持并列（「牛奶和花生」）、跨字否定（「不再对虾过敏」）、同句翻转（「对花生过敏，现在不过敏了」以移除为准）、减轻语气不当移除（「不太过敏」）。
- `collect_node` 产出 `allergy_updates={add,remove}`，并在回复里明示「已记录/已移除过敏源」。
- `graph_service._save_profile` 先删后加落 `MedicalHistory(allergy)`，保证同句翻转最终只留移除。
- `profile_service`：`allergy_names / add_allergy / remove_allergy` + `build_snapshot` 带 `allergies`。
- `ProfileView` 既往史标签 `allergy → 过敏`。

影响面：既往史多一类 `history_type='allergy'`；`build_snapshot` 多一个 `allergies` 字段，计划生成据此排除食材。

### 四、档案维护意图与路由

- `supervisor`：新增 `profile_update` 意图 + 关键词（过敏/过敏源/改档案…）。判定顺序上「评估/计划/打卡/报告」优先，其次「抽到≥2 个指标按评估」，最后才判档案维护；且档案维护句若带「怎么办/吗/？」等问句标记，归 consult（求建议不能只悄悄改档案不回答）。
- `main_graph`：`route_intent` 把 `profile_maintenance → collect`；新增 `route_after_collect`，档案维护轮落库后直接 `END`，不追问问卷也不进评估；`review_profile` 的 modify 回采集仍走 `validate`（补正流程不受影响）。
- `admin_service.AGENT_CATALOG` 补充 `data_collector` 承担档案维护的职责说明。

影响面：新增一条「进采集但不进评估」的最短路径；其余评估链路不变。

## 验证

| 编号 | 输入 | 期望 | 实际 | 失败日志位置 |
|---|---|---|---|---|
| BASE-20 | 后端全量 pytest | 通过 | 563 passed（新增过敏抽取 11、过敏端到端 3、意图 7） | 首轮 2 处：(1) 过敏同句翻转 add 未清，补 `added[-1]` 回指；(2) `test_plan_modify_applies_daily_limit` 统计含三餐，测试排除 meal 后仍需 `pending_version.tasks` 带 category，已在 plan_service 补字段 |
| BASE-21 | 前端 vitest / type-check / build / size | 通过且在预算内 | 309 passed（34 文件）；vue-tsc 无输出；build 3.82s；totalJs 124.8/128、Css 9.1/10 | 无 |
| MEAL-01~06 | fallback 三餐 / 过敏排除 / LLM 采用 / LLM 违规回落 / 坏 JSON 回落 / ready=False 不调用 | 见用例名 | 6 passed | 无 |
| ALLERGEN-01~11 | 新增/并列/移除/跨字否定/同句翻转/噪声句/减轻语气/尾字噪声/口语前缀 | 见用例名 | 11 passed | 无 |
| ALLERGY-E2E-01~03 | 对话加过敏落库 / 说不过敏移除 / 复查仍在 | 见用例名 | 3 passed | 首轮「我对花生过敏」被判 consult 未进采集，加 `profile_update` 意图与路由后通 |
| CHECKIN-FUTURE-01~03 | 未来日期 409 / 当天 200 / 未来任务不传日期也 409 | 见用例名 | 3 passed | 首版只校验 checkin_date，真机冒烟给未来任务打卡返回 200，补 task.scheduled_date 判断后才 409 |

## 教训

- `pending_version.tasks` 早期只回了 id/标题/时间，没回 `category`。前端要区分三餐与可调任务、测试要按类统计时就会踩空。凡是任务列表的对外结构，`category` 都应带上，别只按「前端当前用不到」裁字段。
- 一句「我对花生过敏」在旧逻辑里是 consult（无关键词、抽不到 2 个指标），只被当成普通提问回答，永远进不了采集。档案维护必须显式成为一个意图，否则「通过对话维护档案」落不了地。
