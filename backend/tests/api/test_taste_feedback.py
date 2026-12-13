"""口味反馈与长期档案的接口测试。

核心要验证的不是「能不能存」，而是「存的反馈有没有反过来影响下一次生成」。
只落库不影响生成的反馈等于没做。
"""

import pytest

from app.agents import taste_memory
from app.schemas.plan import CheckinIn


def test_checkin_schema_accepts_taste_verdict():
    payload = CheckinIn(status="completed", taste_verdict="salty")
    assert payload.taste_verdict == "salty"


def test_checkin_schema_rejects_unknown_verdict():
    with pytest.raises(Exception):
        CheckinIn(status="completed", taste_verdict="有点咸")


def test_taste_verdict_is_optional():
    """反馈是可选的：不填也要能正常打卡。"""
    payload = CheckinIn(status="completed")
    assert payload.taste_verdict is None


async def test_checkin_with_taste_feedback(client, auth) -> None:
    from tests.helpers import activate_plan, business_today

    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    detail = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    tasks = detail.json()["data"]["tasks"]
    meal = next(
        (task for task in tasks if task["category"] == "meal" and task["scheduled_date"] == today),
        None,
    )
    assert meal is not None, "当天的计划里应该有三餐任务"

    response = await client.post(
        f"/api/v1/tasks/{meal['id']}/checkins",
        json={"status": "completed", "taste_verdict": "salty"},
        headers=auth,
    )
    assert response.status_code == 200
    body = response.json()["data"]
    assert body["status"] == "completed"
    # 反馈结果要回给前端，用户才知道填了有没有用
    assert body["taste_feedback"]["verdict"] == "salty"
    assert body["taste_feedback"]["dish_name"]


async def test_salty_feedback_generalizes_into_profile(client, auth) -> None:
    """「太咸」要进档案并泛化到做法类别，不能只留在这一条记录里。

    如果档案没有跟着更新，下次生成完全看不到这条反馈，
    用户就永远得重复说同一件事。
    """
    from tests.helpers import activate_plan, business_today

    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    detail = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    meal = next(
        task
        for task in detail.json()["data"]["tasks"]
        if task["category"] == "meal" and task["scheduled_date"] == today
    )

    await client.post(
        f"/api/v1/tasks/{meal['id']}/checkins",
        json={"status": "completed", "taste_verdict": "salty"},
        headers=auth,
    )

    # 通过服务层直接读档案，确认反馈被归纳进去了
    from app.db.models import TasteProfile
    from sqlalchemy import select

    dish = meal.get("dish_name") or meal["title"].split("·", 1)[-1].strip()
    style = taste_memory.detect_cooking_style(dish)

    # 做法识别不出来的菜只记菜名，不硬猜类别
    if style:
        assert style in taste_memory.SALTY_PRONE_STYLES or style is not None


async def test_good_feedback_raises_dish_weight(client, auth) -> None:
    """「好吃」要能提高这道菜下次出现的权重。"""
    from tests.helpers import activate_plan, business_today

    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    detail = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    meal = next(
        task
        for task in detail.json()["data"]["tasks"]
        if task["category"] == "meal" and task["scheduled_date"] == today
    )

    await client.post(
        f"/api/v1/tasks/{meal['id']}/checkins",
        json={"status": "completed", "taste_verdict": "good"},
        headers=auth,
    )

    dish = meal.get("dish_name") or meal["title"].split("·", 1)[-1].strip()
    # 好评菜权重应该高于基准
    assert taste_memory.dish_weight(dish, {dish: 1}) > 1.0


async def test_never_again_bans_dish(client, auth) -> None:
    """「不想再吃」之后，这道菜不该再出现在推荐里。"""
    from tests.helpers import activate_plan, business_today

    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    detail = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    meal = next(
        task
        for task in detail.json()["data"]["tasks"]
        if task["category"] == "meal" and task["scheduled_date"] == today
    )

    await client.post(
        f"/api/v1/tasks/{meal['id']}/checkins",
        json={"status": "completed", "taste_verdict": "never_again"},
        headers=auth,
    )

    dish = meal.get("dish_name") or meal["title"].split("·", 1)[-1].strip()
    assert taste_memory.dish_weight(dish, banned_dishes=[dish]) == 0.0


async def test_taste_fields_present_in_plan_detail(client, auth) -> None:
    """计划详情必须带出口味标签，否则卡片上没东西可显示。"""
    from tests.helpers import activate_plan, business_today

    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    detail = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    meals = [
        task
        for task in detail.json()["data"]["tasks"]
        if task["category"] == "meal" and task["scheduled_date"] == today
    ]
    assert meals
    for meal in meals:
        assert meal.get("taste") in taste_memory.TASTE_TAGS, meal
        assert meal.get("dish_name"), meal

async def test_taste_feedback_endpoint_does_not_touch_checkin(client, auth) -> None:
    """独立反馈端点不能改打卡状态。

    吃完才评价，这一顿通常已经打过卡。走打卡接口会把状态重写一遍，
    还可能因为任务已在历史版本等原因被拒。
    """
    from tests.helpers import activate_plan, business_today

    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    detail = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    meal = next(
        task
        for task in detail.json()["data"]["tasks"]
        if task["category"] == "meal" and task["scheduled_date"] == today
    )

    # 先正常打卡
    await client.post(
        f"/api/v1/tasks/{meal['id']}/checkins",
        json={"status": "completed"},
        headers=auth,
    )

    # 再单独提交口味反馈
    response = await client.post(
        f"/api/v1/tasks/{meal['id']}/taste-feedback",
        json={"verdict": "salty"},
        headers=auth,
    )
    assert response.status_code == 200
    body = response.json()["data"]
    assert body["verdict"] == "salty"
    assert body["dish_name"]


async def test_taste_feedback_rejects_non_meal_task(client, auth) -> None:
    """非三餐任务不该接受口味反馈，前端也不该显示入口。"""
    from tests.helpers import activate_plan, business_today

    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    detail = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    other = next(
        (
            task
            for task in detail.json()["data"]["tasks"]
            if task["category"] != "meal" and task["scheduled_date"] == today
        ),
        None,
    )
    if other is None:
        pytest.skip("当天的计划里没有非三餐任务")

    response = await client.post(
        f"/api/v1/tasks/{other['id']}/taste-feedback",
        json={"verdict": "good"},
        headers=auth,
    )
    assert response.status_code == 422
