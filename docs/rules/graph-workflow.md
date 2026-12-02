# 主工作流

本文约束 `app/graph/` 与 `app/services/graph_service.py` 的改动。

## 结构

单一 MainGraph，评估与跟踪是主图里的两条分支，不拆子图。
节点顺序：

```
safety -> supervisor -> collect -> validate -> review_profile -> assess
       -> intervene -> plan -> validate_plan -> review_plan -> final_check -> report
```

画像确认点选「需要补充」时要回到 collect：补充内容与原始描述走同一套抽取，合并进快照后重新校验、重新弹确认。不回采集就直接进评估，用户填的纠错值等于没填。

咨询、跟踪、报告查询、计划调整、闲聊是旁路，直接进对应节点后结束。
高危消息在 safety 节点拦下，进入 emergency 节点，不经过任何普通节点。

闲聊（`small_talk` → `chat` 节点）单独成路，不检索、不落库。判断标准是「整句只由招呼词组成」：把招呼词挖掉后剩余不超过两个字才算。招呼后面跟了身体数据或健康/业务关键词就走原来的评估或咨询链路，不能被一句寒暄挡回「知识库里没有检索到足够相关的资料」。

## 为什么节点不写业务表

`interrupt()` 恢复时节点会从函数开头重新执行。节点内如果有数据库写入，恢复就会重复写。
所以节点只做三件事：读数据、算结果、返回状态增量。评估、计划、报告、高危事件的落库全部由 GraphService 在节点更新或中断时统一处理。

新增节点前先确认它不写库、不调外部副作用接口。必须写库时，改为把结果放进 state，由 service 落库。

## 中断与恢复

- 确认点只有两个：健康画像确认、计划确认。
- 恢复前 `resume_run` 校验 run 归属与 conversation 归属。
- 计划确认在恢复前先落库，status 由 pending_review 改 active，旧版本置 superseded。
- 确认 paylaod 必须带 business_id 与 version_id，不允许只按 plan_id 确认，否则并发下会确认错版本。
- 修改计划走 revise_draft，生成新版本，不覆盖旧版本。修改轮次上限 2，超过后直接出结果，避免死循环。
- 修改请求要真正作用到草稿：反馈里有明确的每日任务上限时，`plan.build` 按上限重算任务结构；做不到的口径（例如「换个时间段」）写进 `change_reason` 并在回复里说明只调整了哪些部分，不假装改过。
- 修改轮次用尽后停在待确认，不冒充已生效。回复要说清楚「已按最近一版生成，还需要你确认」，不能写「计划已确认」。

## SSE

- 事件白名单在 `app/core/sse.py`。新增事件必须同时改前端 `src/api/stream.ts` 的解析。
- 只推业务阶段名，不推节点内部状态、提示词、工具参数。
- 客户端断开不重发。前端凭 run_id 查询状态，避免重复执行。

## 改动回归范围

改 safety 或 emergency：`tests/unit/test_emergency_router.py`、`tests/e2e/test_e2e.py::test_e2e_03_emergency_blocks_normal_flow`。
改 supervisor 意图识别：`tests/unit/test_supervisor_intent.py`（寒暄与实质内容的边界）。
改中断或恢复：`tests/e2e/test_e2e.py::test_e2e_04_resume_does_not_duplicate_writes`、`tests/api/test_features.py::test_nh_04_plan_generate_approve_checkin_adjust`。
改节点顺序：全部 graph 相关用例，并人工走一遍从采集到报告的页面流程。
