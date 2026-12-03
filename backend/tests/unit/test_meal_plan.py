from datetime import date

import pytest

from app.agents import meal_plan


class FakeLLM:
    def __init__(self, payload: str | None = None, ready: bool = True):
        self.payload = payload
        self.ready = ready
        self.calls = 0

    async def try_complete(self, system, user, temperature=0.3, agent=None):
        self.calls += 1
        return self.payload


def _all_meal_days(tasks):
    days = {}
    for task in tasks:
        days.setdefault(task["scheduled_date"], []).append(task)
    return days


@pytest.mark.asyncio
async def test_fallback_generates_three_meals_per_day():
    start = date(2026, 12, 1)
    tasks = await meal_plan.generate_meals(3, start, allergies=[], llm=None)
    per_day = _all_meal_days(tasks)
    assert len(per_day) == 3
    for day_tasks in per_day.values():
        # 早/中/晚
        assert len(day_tasks) == 3
        assert {t["scheduled_time"] for t in day_tasks} == {"07:30", "12:00", "18:30"}
        assert all(t["category"] == "meal" for t in day_tasks)


@pytest.mark.asyncio
async def test_fallback_excludes_allergen():
    start = date(2026, 12, 1)
    # 牛奶/豆浆/鸡蛋 都过敏时，仍然要排出三餐且不含这些词
    tasks = await meal_plan.generate_meals(4, start, allergies=["牛奶", "鸡蛋", "豆浆"], llm=None)
    joined = " ".join(f"{t['title']}{t['description']}" for t in tasks)
    assert "牛奶" not in joined
    assert "鸡蛋" not in joined
    assert "豆浆" not in joined
    # 依然每天三餐
    assert len(_all_meal_days(tasks)) == 4


@pytest.mark.asyncio
async def test_llm_output_used_when_valid():
    start = date(2026, 12, 1)
    payload = (
        '{"days":[{"breakfast":{"name":"小米粥","detail":"一碗"},"lunch":{"name":"杂粮饭","detail":"配青菜"},'
        '"dinner":{"name":"蔬菜汤","detail":"清淡"}}]}'
    )
    llm = FakeLLM(payload)
    tasks = await meal_plan.generate_meals(1, start, allergies=[], llm=llm)
    assert llm.calls == 1
    titles = [t["title"] for t in tasks]
    assert "早餐 · 小米粥" in titles
    assert "午餐 · 杂粮饭" in titles


@pytest.mark.asyncio
async def test_llm_allergy_violation_falls_back():
    start = date(2026, 12, 1)
    # 模型给了含过敏源的菜，必须整体回落，不能放行
    payload = (
        '{"days":[{"breakfast":{"name":"牛奶麦片","detail":"加牛奶"},"lunch":{"name":"饭","detail":"菜"},'
        '"dinner":{"name":"汤","detail":"淡"}}]}'
    )
    llm = FakeLLM(payload)
    tasks = await meal_plan.generate_meals(1, start, allergies=["牛奶"], llm=llm)
    joined = " ".join(f"{t['title']}{t['description']}" for t in tasks)
    assert "牛奶麦片" not in joined
    assert len(tasks) == 3


@pytest.mark.asyncio
async def test_llm_bad_json_falls_back():
    start = date(2026, 12, 1)
    llm = FakeLLM("这不是 JSON")
    tasks = await meal_plan.generate_meals(2, start, allergies=[], llm=llm)
    assert len(_all_meal_days(tasks)) == 2


@pytest.mark.asyncio
async def test_llm_not_ready_skips_call():
    start = date(2026, 12, 1)
    llm = FakeLLM('{"days":[]}', ready=False)
    tasks = await meal_plan.generate_meals(1, start, allergies=[], llm=llm)
    assert llm.calls == 0
    assert len(tasks) == 3
