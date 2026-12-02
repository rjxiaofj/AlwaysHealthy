# 计划修改链路与并发打卡修复

日期 2026-12-02。性质：后端服务层与工作流路由修复，附带前端摘要字段与状态文案。无接口结构变化，无数据库迁移。

## 问题

全平台验收确认五个缺陷，全部集中在「画像补充」和「计划修改」两条链路上，另有一个并发写入问题。

1. **画像补充不写档案。** 画像确认点「需要补充」，填的数值只进 `human_feedback`，路由 `route_after_profile_review` 没有 modify 分支，直接进评估。实测补充「体重其实是92公斤」后档案仍是 88，`profile_version` 不变。三个原因叠加：路由缺边、`data_collector.extract` 对「体重是92公斤」抽不到（正则不容忍「是/其实」这类插入词）、确认摘要不显示身高体重腰围，用户根本看不出识别错了。
2. **计划修改不改变任务结构。** `plan_node` / `adjust_node` 只把反馈写进 `change_reason`，`plan.build` 不消费。实测初版 35 项任务，要求「每天只安排两项」后仍 35 项。
3. **待确认版本取错。** `plan_service.detail` 用 `next(item for item in versions if status=="draft")` 取第一个草稿。改一次计划产生 v2，页面拿到的还是 v1，确认后等于把修改作废。
4. **修改轮次用尽后谎报已确认。** `route_after_plan_review` 在 `retry_count >= 2` 时走 `finish_plan`，该节点写「计划已确认」且 `workflow_status=completed`，实际计划还是 `pending_review`。
5. **并发打卡 500。** `checkin` 是 check-then-insert，五个并发请求同时查到无记录、同时插入，四个撞 `uq_checkin_per_day` 抛 `IntegrityError`。

连带发现：一次修改流程会留下多个 `draft` 版本，旧草稿永久挂着，点一下就能把已经生效的新版本顶回旧版。

## 改法

先改规则文档，再改代码。

`docs/rules/graph-workflow.md`：补「补充要回采集重抽」与「修改轮次要真正作用到草稿、用尽后不冒充已生效」。
`docs/rules/plan-and-checkin.md`：补打卡并发兜底、每日任务上限口径、新增「待确认版本与草稿收敛」整节。

后端：

- `app/graph/main_graph.py`：`route_after_profile_review` 增加 `modify → collect`，空反馈留在原确认点；条件边补 `collect` 与 `review_profile` 两个目标。`route_after_plan_review` 的轮次判断从 `< 2` 改为 `<= 2`，第一次、第二次修改都真的重新生成。
- `app/graph/nodes.py`：`collect_node` 把补充文字单独抽取后覆盖原文（合在一起抽只能取第一个匹配，纠错值盖不过旧值），抽不出字段的补充存进 `profile_note` 供评估局限引用；`review_profile_node` 摘要补身高体重腰围，新增 modify 分支；`plan_node` 传 `max_daily_tasks` 并在消费后清空 `human_feedback`；`assess_node` 改用 `profile_note`；`adjust_node` 与 `plan_node` 同口径；`finish_plan_node` 按 `approval_status` 分两种收口，modify 进来写待确认，approve 进来才写已生效。
- `app/graph/state.py`：新增 `profile_note` 字段。
- `app/services/graph_service.py`：`start_run` 的初始 state 清空 `human_feedback` / `profile_note` / `approval_status`——同一 thread 的 state 会被下一轮复用，不清就是上一轮确认动作的残留。
- `app/agents/plan.py`：新增 `daily_task_limit()`，三条宽松模式解析「每天两项」「一天一项」「一天做3件事」，只接受 1 到 3。`build()` 增加 `max_daily_tasks` 参数，用它裁每日模板上限。没有数字的「少一点」「太累」不动结构。
- `app/agents/data_collector.py`：身高体重腰围正则容许「是/其实/现在/大概/改成」等插入词；新增「我92公斤」这类省略主语的兜底；匹配前四位字符里是否有否定词，避免把「不是88公斤」当成 88。
- `app/services/plan_service.py`：新增 `_cancel_old_drafts`，新草稿生成时把更早的草稿置 `cancelled`、对应调整记录置 `rejected` 并填 `confirmed_at`；`detail` 取 `version_no` 最大的草稿；`checkin` 捕获 `IntegrityError` 后回滚、回查已有行按更新返回；`reject_version` 改为按「计划有没有生效过」判出口，不再按有没有调整记录——pending_review 的计划可能改过好几版，每版都有调整记录。

前端：

- `ChatView.vue::summaryLines` 补身高、体重、腰围三行。
- `PlansView.vue::versionStatusLabels` 补 `cancelled: '已作废'`。

## 验证

后端全量 `pytest`：515 passed（原 503，新增 12）。前端 `vitest` 33 文件 293 passed（原 291，新增 2）；`vue-tsc` 无错；`vite build` 通过；bundle 预算 firstLoad 52.6/58、totalJs 119.7/122、singleCss 8.5/9.0。

真实容器（8087 后端 + 8085/8086 前端）实跑，qa 账号走完整链路后已清理：

| 编号 | 输入 | 期望 | 实际 |
|---|---|---|---|
| P1 | 画像确认 | 摘要含体重 88、身高 175 | 88.0 / 175.0 |
| P2 | 点「需要补充」写「体重其实是92公斤」 | 重新弹确认、体重 92、档案同步 | 92.0、BMI 30.0、档案 92.0、profile_version +1 |
| P3 | 确认画像 | 计划生成 | 35 项任务 |
| P4 | 计划要求修改「每天只安排两项」 | 任务数下降、每日不超过 2 | 28 项、每日最多 2、待确认版本号 2 |
| P5 | 再改「每天一项」 | 生成 v3、v1/v2 都作废 | 14 项、版本状态 [cancelled, cancelled, draft] |
| P6 | 第三次要求修改 | 不谎报已确认、停在待确认 | 回复「还需要你在计划页确认后才会生效」，状态 pending_review |
| P7 | 确认最新草稿 | 生效的是 v3 | 状态 active、current_version_id 与 v3 一致 |
| P8 | 并发打卡 5 次 | 全部 200、只有一条记录 | [200,200,200,200,200]、去重后 1 条 |

新增用例：`tests/unit/test_plan_generation.py`（4 条，每日上限解析与模板裁剪）、`tests/regression/test_profile_modify.py`（3 条，补充写档案、字段不清空、空补充留在确认点）、`tests/regression/test_plan_revise_flow.py`（4 条，最新草稿、轮次用尽文案、每日上限生效、并发打卡）。

## 数据处置

演示库里 2026-12-01 手工演示留下的两个草稿（v2「不够合理」、v3「我想要增肌」）按新规则收敛：v2 置 `cancelled`，对应调整记录置 `rejected` 并填 `confirmed_at`；v3 保留为待确认。

## 遗留

- `tracking_service.add_metrics_batch` 只做批内去重，跨请求重复提交会写重复记录，指标表没有唯一约束。未在本轮处理。
- 用户端 `GET /knowledge/sources` 只有报告详情页调用一次且 `.catch(() => [])`，引用来源展示实际为空。未在本轮处理。
- 修改意见里的「维度排除」（例如「去掉睡眠相关任务」）尚未实现，当前只支持每日任务上限。规则文档已按实际能力写明。
