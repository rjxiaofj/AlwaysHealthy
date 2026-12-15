import json
from datetime import date, timedelta

import pytest

from app.agents import meal_plan, plan
from app.graph import nodes
from langchain_core.messages import HumanMessage


class _StubLLM:
    def __init__(self, payload: str):
        self.ready = True
        self.payload = payload
        self.calls: list[tuple[str, str]] = []

    async def try_complete(self, system_prompt: str, user_prompt: str, **kwargs):
        self.calls.append((system_prompt, user_prompt))
        return self.payload


def _sample_draft(days: int = 7) -> dict:
    start = date(2026, 12, 15)
    meals = meal_plan._fallback_meals(days, start, [])
    recs = [{"dimension": "lifestyle", "title": "增加规律运动", "priority": "medium", "cautions": []}]
    return plan.build(recs, days, start_date=start, goal="7天增肌计划", meal_tasks=meals)


@pytest.mark.asyncio
async def test_modify_draft_llm_delta_preserves_meals_and_other_tasks() -> None:
    """模型在修改计划时只返回新增的 7 天 19:30 健身任务，合并护栏必须保住原有三餐与活动。"""
    draft = _sample_draft(7)
    orig_meals = [t for t in draft["tasks"] if t["category"] == "meal"]
    orig_non_meals = [t for t in draft["tasks"] if t["category"] != "meal"]
    assert len(orig_meals) == 21
    assert len(orig_non_meals) > 0

    start = draft["start_date"]
    llm_only_gym = {
        "tasks": [
            {
                "title": "晚上力量训练健身",
                "category": "exercise",
                "description": "45分钟抗阻训练，先热身再拉伸",
                "scheduled_date": (start + timedelta(days=i)).isoformat(),
                "scheduled_time": "19:30",
                "frequency": "daily",
                "duration_minutes": 45,
                "completion_criteria": "完成45分钟健身训练",
                "checkin_type": "boolean",
            }
            for i in range(7)
        ]
    }
    llm = _StubLLM(json.dumps(llm_only_gym, ensure_ascii=False))
    modified = await plan.modify_draft(
        draft,
        "我每天的晚上7点半要健身",
        profile={"sex": "male", "age": 26, "height_cm": 178, "weight_kg": 70},
        llm=llm,
    )

    meals_after = [t for t in modified["tasks"] if t["category"] == "meal"]
    gym_after = [t for t in modified["tasks"] if t["scheduled_time"] == "19:30" and "健身" in t["title"]]
    assert len(meals_after) == 21
    assert len(gym_after) == 7
    assert len(modified["tasks"]) >= len(draft["tasks"]) + 7


@pytest.mark.asyncio
async def test_modify_draft_deterministic_preserves_existing_tasks() -> None:
    draft = _sample_draft(7)
    modified = await plan.modify_draft(draft, "我每天的晚上7点半要健身", llm=None)

    meals_after = [t for t in modified["tasks"] if t["category"] == "meal"]
    gym_after = [t for t in modified["tasks"] if t["scheduled_time"] == "19:30"]
    assert len(meals_after) == 21
    assert len(gym_after) == 7


def test_resolved_plan_goal_uses_user_message() -> None:
    state = {
        "messages": [HumanMessage(content="帮我生成一个为期7天的增肌计划")],
        "validation_result": {},
    }
    assert nodes._resolved_plan_goal(state) == "帮我生成一个为期7天的增肌计划"
