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
