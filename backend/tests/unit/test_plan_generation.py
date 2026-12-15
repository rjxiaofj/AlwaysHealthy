import pytest

from app.agents import meal_plan, plan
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


def test_plan_create_falls_back_to_latest_assessment():
    """plan_create 是旁路，不经过 assess，state 里没有 recommendations。

    原来直接拿空列表去建计划，生成出来只有三餐。这里验证会回落到最近一次
    评估的结论，并且「每天只安排两项」在这条路上也真的生效。
    """
    import asyncio
    from types import SimpleNamespace

    from app.agents import meal_plan

    calls = {}

    class FakeSession:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    def session_factory():
        return FakeSession()

    async def fake_latest_full(session, user_id):
        calls["queried"] = True
        return {
            "recommendations": [
                {"dimension": "cardiovascular", "title": "监测血压", "priority": "high", "cautions": []},
                {"dimension": "metabolic", "title": "控制体重", "priority": "high", "cautions": []},
                {"dimension": "sleep", "title": "规律作息", "priority": "medium", "cautions": []},
            ]
        }

    async def fake_allergies(session, user_id):
        return []

    async def fake_meals(days, start, allergies=None, dimensions=None, llm=None, retriever=None, goal=None, avoid_dishes=None, taste_profile=None, preference='', kept_dishes=None, new_dish_ratio=0.5):
        return []

    import app.graph.nodes as nodes_module

    original_latest = nodes_module.assessment_service.latest_full
    original_allergies = nodes_module.profile_service.allergy_names
    original_meals = nodes_module.meal_plan.generate_meals
    nodes_module.assessment_service.latest_full = fake_latest_full
    nodes_module.profile_service.allergy_names = fake_allergies
    nodes_module.meal_plan.generate_meals = fake_meals
    try:
        state = {
            "user_id": "00000000-0000-0000-0000-000000000001",
            "plan_duration_days": 7,
            "human_feedback": "每天只安排两项",
            "recommendations": [],
            "profile_snapshot": {},
        }
        deps = SimpleNamespace(session_factory=session_factory)
        update = asyncio.run(nodes_module.plan_create_node(state, deps))
    finally:
        nodes_module.assessment_service.latest_full = original_latest
        nodes_module.profile_service.allergy_names = original_allergies
        nodes_module.meal_plan.generate_meals = original_meals

    draft = update["plan_draft"]
    assert calls.get("queried"), "没有回落查最近评估"
    # 有监测/运动任务，不是只有三餐
    categories = {task["category"] for task in draft["tasks"]}
    assert categories - {"meal"}, categories
    assert draft["duration_days"] == 7
    # 每日上限在这条路上也生效
    per_day: dict = {}
    for task in draft["tasks"]:
        if task["category"] == "meal":
            continue
        per_day[task["scheduled_date"]] = per_day.get(task["scheduled_date"], 0) + 1
    assert max(per_day.values()) <= 2


@pytest.mark.asyncio
async def test_plan_card_goal_uses_user_words(monkeypatch) -> None:
    """计划卡上的目标要用用户原话，不能被「保持现有作息」盖掉。

    用户说「七天增肌计划」，卡上写「保持现有作息」跟他说的话对不上。
    """
    captured: dict[str, object] = {}

    async def fake_meals(days, start, allergies=None, dimensions=None, llm=None, retriever=None, goal=None, avoid_dishes=None, taste_profile=None, preference='', kept_dishes=None, new_dish_ratio=0.5):
        captured["goal"] = goal
        return []

    monkeypatch.setattr(meal_plan, "generate_meals", fake_meals)

    # 直接构造 state，走 plan_node 的分支
    state = {
        "user_id": "u1",
        "plan_goal": "增肌",
        "validation_result": {"goal": "保持现有作息，完成每日记录"},
        "profile_snapshot": {},
        "recommendations": [{"dimension": "metabolic", "title": "控制精制碳水", "priority": "high", "cautions": [], "evidence_sources": []}],
        "plan_duration_days": 7,
        "human_feedback": "",
    }
    deps = type("Deps", (), {"llm": None, "retriever": None})()
    from app.graph import nodes

    result = await nodes.plan_node(state, deps)
    assert captured["goal"] == "增肌"
    assert result["plan_draft"]["goal"] == "增肌"
