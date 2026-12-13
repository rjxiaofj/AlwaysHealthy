# 计划与打卡

## 版本模型

`health_plans` 是计划主体，`health_plan_versions` 是版本，`plan_tasks` 挂在版本上。
同一时间一个用户只有一份 active 计划。确认新计划时，原 active 置 superseded，不删除。
调整计划生成新版本，旧版本保留，`health_plans.current_version_id` 指向当前版本。

为什么不用一张表存历史：版本要能对比，任务要能按版本追溯，覆盖写会毁掉历史打卡的归属。

## 不可绕过的校验

1. 周期 7 到 30 天，后端校验，数据库有 CHECK 约束。
2. 任务日期必须落在计划周期内。
3. 每个任务必须有完成标准。
4. 任务文案不得出现确诊、处方、剂量、停药、换药、加量。`app/tools/plan_validator.py` 里是硬拦截。
5. 未通过校验的草稿不允许确认。确认接口只接受 draft 或 pending_review 的版本。
6. 打卡只允许当前版本的任务。历史版本任务、暂停中的计划不能打卡。已结束（completed）的计划可以补打周期内的任务，见下节。

## 打卡幂等

唯一键 `(task_id, checkin_date)`。同一天重复提交按更新处理，返回同一条记录。
前端重复点击、网络重试都不会产生第二条。并发同时插入会撞唯一键，服务层捕获后回查已有行按更新返回，不把 `IntegrityError` 漏成 500。

## 补打卡

周期内漏掉的任务允许补打，跨天不是拒绝理由。三条边界：

1. `checkin_date` 缺省取 `task.scheduled_date`，不是 `business_today()`。隔天补打昨天的任务必须落在昨天，否则打卡地图上昨天仍是 0、今天平白多一条。
2. `checkin_date` 必须落在计划周期 `[start_date, end_date]` 内，且不晚于今天。未来日期一律拒绝——补打是补已经发生的，不能伪造执行率。
3. 计划状态放宽到 `active` 与 `completed`。`close_expired` 会在过了结束日后把 active 置成 completed，如果打卡只认 active，最后一天过了零点就永远补不上。`paused` 仍然拒绝，暂停是用户主动停的，不该偷偷放行。

前端判定口径同步：`canCheckinPlan` 认 active 与 completed；`isBackfillTask`（过去日期且无打卡记录）在任务行上标「补打」，按钮文案改成「补记完成」。已完成的任务不挂任何操作按钮。

## 计划周期

周期 7 到 30 天，由 `supervisor.plan_duration_from` 从用户原话里解析，认三种写法：

- 阿拉伯数字 + 天：`7天`、`14 天`
- 中文数字 + 天：`七天`、`十天`、`二十一天`
- 周 / 星期：`一周`、`两周`、`3个星期`，一律按 7 天折算，只接受 1 到 4 周

解析顺序从上到下取第一个合法值，越界的数字不当周期。没写周期才用默认 14 天。

`plan_create_node` 的确认卡是第二道口子：用户第一轮没写周期、在卡上补了一句「7天」，节点要用 `plan_duration_from(feedback, default=0)` 重新解析并覆盖 duration。`default=0` 用来区分「这句话里没写周期」，没写就沿用原值，不能被默认 14 盖掉。

## 任务设计原则

每天最多 3 项。模板在 `app/agents/plan.py`，按维度取任务，不做无限扩展。
任务要能在一句话里说清完成标准。写不清的任务说明还没想明白怎么执行。

用户明确要求「每天两项」「一天一项」时，`plan.build` 按这个上限裁剪每日任务数，上限落在 1 到 3 之间，超出的模板在同维度内按顺序舍弃。这是唯一会改变任务结构的口径；「少一点」「太累」这类没有数字的表述不改结构，只在回复里说明可以在待确认版本里删任务。

未完成任务允许填写原因。完成率只反映执行情况，不解释为健康改善或恶化，报告与跟踪文案都要保持这个口径。

## 改期

两种粒度，别混用：

- `POST /plans/{id}/shift` 整体平移。只在计划没开始且当前版本没有打卡时可用，会生成新版本，任务 id 全变。
- `PATCH /tasks/{id}` 单条调整。只能动当前版本的任务，日期要在计划周期内、不早于今天，任务已有打卡就拒绝。

已经开始的计划一律走单条调整。整体改期会把旧打卡挂到不存在的任务上。

`scheduled_time` 的语义按字段是否出现区分：不出现是不改，显式传 `null` 是把时间去掉（任务没有时间表示任意时间）。服务端用 `payload.model_fields_set` 判断，不能用 `is not None`，否则清空请求会被当成没传，任务一旦设过时间就再也删不掉。`scheduled_date` 与 `reminder_enabled` 没有「清空」这一说，仍按 `is not None` 处理。

## 提醒

提醒按访问时生成，没有后台调度。`plan_tasks.reminder_enabled` 只挡当天任务待完成这一条，计划级的逾期与结束提醒不受它影响。新建任务默认开启，复制版本沿用原值。

这里的「没有后台调度」只指不引入 APScheduler 之类的定时任务，与 `docs/rules/admin-console.md` 要求的后台管理系统无关。

## 调整与版本确认

调整是两步：`POST /plans/{id}/adjust` 生成草稿版本，`POST /plans/{id}/approve` 才让它生效。草稿不动 `current_version_id`，也不改计划状态，所以前端不能用计划状态判断「有没有待确认版本」，要从 `versions` 里找 `status=draft`。

草稿的两个出口语义不同，不要合并处理：

- 确认：`approve` 把版本置 `active`、把调整记录置 `approved` 并填 `confirmed_at`，旧版本置 `superseded`。
- 放弃：`POST /plans/{id}/versions/{version_id}/reject`。调整产生的草稿被放弃，只作废这一版，计划继续用原版本；初次计划的草稿被放弃，计划一并取消。两者都会把调整记录置 `rejected` 并填 `confirmed_at`，不允许停在 `pending`。

调整生效后可以补一句反馈，写 `plan_adjustment_records.user_feedback`。只接受当前生效版本，重复提交覆盖同一条，不追加。反馈不参与风险分级，也不进报告口径。

调整版本沿用原任务结构，任务数不会因为「任务太多」这个原因自己变少。要让计划真变，只能在待确认版本里逐条删任务：`DELETE /plans/{plan_id}/versions/{version_id}/tasks/{task_id}`。删的是草稿里的新行，原版本任务与打卡不动；至少要留一项，删到空会让确认后的计划没有内容。删完不确认等于没删，草稿被放弃时删除一并作废。

## 待确认版本与草稿收敛

同一个计划同一时间只能有一个待确认草稿。`detail` 的 `pending_version` 取 `version_no` 最大的那个草稿，不能取第一个——修改一次会产生新版本，取第一个拿到的是用户已经看过的那版，确认后等于把修改作废。

新草稿生成时，同一计划下更早的草稿置 `cancelled`，对应的 `plan_adjustment_records` 置 `rejected` 并填 `confirmed_at`，不允许停在 `pending`。否则旧草稿会一直挂在计划页，点一下就能把已经生效的新版本顶回去。

`version_status` 的取值：`draft` 待确认、`active` 生效中、`superseded` 已归档、`cancelled` 已作废。

## 回归

`tests/unit/test_plan_validator.py`、`tests/api/test_features.py::test_nh_04_plan_generate_approve_checkin_adjust`。
改确认流程还要跑 `tests/regression/test_regression.py::test_rt_02_plan_versions_match_current`，确认计划状态与版本号正确。

## 三餐生成

三餐由 `app/agents/meal_plan.py` 生成，模型优先、内置轮换兜底。两条必须守住的：

1. **必须带知识库依据**。`generate_meals` / `generate_meals_for_day` 收 `retriever`，先从知识库按健康维度检索膳食段落，把其中一句带数量的原句交给模型。早先只传 `llm`，菜谱全靠模型通用知识编，「低盐」只是模型的泛泛说法，跟我们自己那份《成人高血压食养指南》没有关系。实测显示：「燕麦牛奶配水煮蛋」这种兜底话术，和带依据后的「鲈鱼100克清蒸少盐 + 西兰花200克蒜蓉快炒少油」是两回事。
2. **依据要挑句子，不要整段灌**。`_evidence_lines` 每条依据只取一句「含数量 + 含具体食材」的句子，且方向去重（盐 / 油 / 主食 / 蔬果 / 蛋白质 / 膳食纤维 / 进餐方式）。三条都写「每日食盐 5 克」，模型只会照着写三遍限盐，主食和蛋白质怎么配反而没人说。纯安全性表述（不能替代药物、咨询医生、停药）要过滤掉，那是评估链路该说的话，混进菜谱提示词会把「逐日三餐」这件事挤掉。

查询词按维度写死在 `DIMENSION_QUERY`。直接拿维度名查会召回「危险因素」「运动指导」这类段落，要的是这三餐怎么配，所以带具体食材与量的限定词。

维度 key 要翻成中文再进提示词（`_dimension_text`）。直接传 `cardiovascular` / `metabolic` 时模型偶发在 detail 里冒英文，也会跑偏——实测正是这个原因导致整批菜谱被判不合规、回落成兜底菜谱。

检索失败一律返回空列表，照常生成菜谱。知识库挂了不该让用户吃不上饭。不传 `retriever` 时行为与改造前一致，老调用方不受影响。
