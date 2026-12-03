from app.agents import plan
from app.graph import nodes

RECOMMENDATIONS = [
    {"dimension": "cardiovascular", "title": "监测血压", "priority": "high", "cautions": []},
    {"dimension": "metabolic", "title": "控制体重", "priority": "high", "cautions": []},
    {"dimension": "sleep", "title": "规律作息", "priority": "medium", "cautions": []},
]


def test_daily_limit_parses_explicit_numbers():
    assert plan.daily_task_limit("任务太多，希望每天只安排两项") == 2
    assert plan.daily_task_limit("每天一项就好") == 1
    assert plan.daily_task_limit("一天做3件事") == 3


def test_daily_limit_ignores_vague_feedback():
    # 没有数字的说法不改任务结构，避免把「太累」猜成具体数字
    assert plan.daily_task_limit("任务太多，希望任务少一点") is None
    assert plan.daily_task_limit("每天五项") is None
    assert plan.daily_task_limit("") is None
    assert plan.daily_task_limit(None) is None


def test_limit_changes_task_structure():
    full = plan.build(RECOMMENDATIONS, 14, max_daily_tasks=None)
    reduced = plan.build(RECOMMENDATIONS, 14, max_daily_tasks=2)

    assert len(full["tasks"]) > len(reduced["tasks"])
    # 每天最多两项：逐日统计不能超过上限
    per_day: dict[object, int] = {}
    for task in reduced["tasks"]:
        per_day[task["scheduled_date"]] = per_day.get(task["scheduled_date"], 0) + 1
    assert max(per_day.values()) <= 2


def test_limit_one_keeps_single_template():
    single = plan.build(RECOMMENDATIONS, 7, max_daily_tasks=1)
    assert {task["title"] for task in single["tasks"]} == {"测量并记录血压"}


def test_plan_node_consumes_feedback():
    """修改意见用完就清掉，否则同一 thread 的下一轮采集会把它当成画像补充。"""
    import asyncio

    state = {
        "recommendations": RECOMMENDATIONS,
        "human_feedback": "任务太多，每天两项",
        "plan_duration_days": 7,
    }
    update = asyncio.run(nodes.plan_node(state, None))

    assert update["human_feedback"] == ""
    assert update["plan_draft"]["change_reason"] == "任务太多，每天两项"
    # 「每天两项」收紧的是监测/运动这类可调任务；一日三餐（category=meal）是固定项，不受此限
    per_day: dict[object, int] = {}
    for task in update["plan_draft"]["tasks"]:
        if task.get("category") == "meal":
            continue
        per_day[task["scheduled_date"]] = per_day.get(task["scheduled_date"], 0) + 1
    assert max(per_day.values()) <= 2
