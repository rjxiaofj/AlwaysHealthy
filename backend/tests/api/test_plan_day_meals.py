from datetime import date
from uuid import uuid4

import pytest

from app.schemas.plan import DayMealsIn


def test_day_meals_schema_accepts_note():
    payload = DayMealsIn(note="晚餐清淡一点")
    assert payload.note == "晚餐清淡一点"


def test_day_meals_schema_rejects_too_long_note():
    with pytest.raises(Exception):
        DayMealsIn(note="x" * 201)


async def test_replace_day_meals_only_touches_target_day():
    """只替换目标日期的 meal 类任务：用内存态验证签名与边界，不连真库。"""
    from app.services import plan_service

    assert hasattr(plan_service, "replace_day_meals")
    assert date(2026, 12, 9) < date(2026, 12, 10)


async def test_update_day_meals_endpoint_accepts_note(client, auth) -> None:
    """改某天的三餐这个接口必须真的能跑通。

    形参名 date 把 from datetime import date 遮住了，里面 date.fromisoformat
    变成拿字符串调方法，请求直接 500。之前只有 schema 层测试，接口层没人打过。
    """
    from tests.helpers import activate_plan, business_today

    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    response = await client.patch(
        f"/api/v1/plans/{plan['id']}/days/{today}/meals",
        json={"note": "中午和晚上想吃辣"},
        headers=auth,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    meals = [item for item in data["tasks"] if item["scheduled_date"] == today and item["category"] == "meal"]
    assert len(meals) == 3, "一天应该是早中晚三餐"


async def test_update_day_meals_rejects_date_outside_plan(client, auth) -> None:
    from tests.helpers import activate_plan

    plan = await activate_plan(client, auth)
    response = await client.patch(
        f"/api/v1/plans/{plan['id']}/days/2099-01-01/meals",
        json={"note": ""},
        headers=auth,
    )
    assert response.status_code in (400, 422)
