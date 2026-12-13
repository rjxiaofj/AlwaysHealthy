"""补打卡：周期内漏掉的日子要能补，且必须记在那一天。

原来的问题：
1. 计划过了结束日会被 `close_expired` 置成 completed，而打卡只认 active，
   最后一天过了零点就永远补不上；
2. 前端打卡不传日期，补打昨天会记成今天，打卡地图上昨天仍是 0。
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import select

from app.core.timeutil import business_today
from app.db.models import HealthPlan, PlanTask
from tests.helpers import activate_plan


async def shift_back(session, plan, days: int = 7) -> None:
    """把计划开始日往前挪，任务日期跟着走，制造「有过去任务」的场景。"""
    row = await session.get(HealthPlan, UUID(plan["id"]))
    row.start_date = row.start_date - timedelta(days=days)
    row.end_date = row.end_date - timedelta(days=days)
    tasks = await session.scalars(
        select(PlanTask).where(PlanTask.plan_version_id == UUID(plan["current_version_id"]))
    )
    for task in tasks:
        task.scheduled_date = task.scheduled_date - timedelta(days=days)
    await session.commit()


async def test_backfill_past_task_lands_on_its_own_date(client, auth, session) -> None:
    """补打昨天不带日期时，必须落在任务排到的那一天，不能记成今天。"""
    plan = await activate_plan(client, auth)
    await shift_back(session, plan)

    detail = (await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)).json()["data"]
    yesterday = (business_today() - timedelta(days=1)).isoformat()
    task = next(item for item in detail["tasks"] if item["scheduled_date"] == yesterday)

    response = await client.post(f"/api/v1/tasks/{task['id']}/checkins", json={"status": "completed"}, headers=auth)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["checkin_date"] == yesterday

    # 打卡地图按打卡日期取状态，昨天那条要真的挂到昨天
    refreshed = (await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)).json()["data"]
    refreshed_task = next(item for item in refreshed["tasks"] if item["id"] == task["id"])
    assert refreshed_task["checkin_status"] == "completed"


async def test_backfill_allowed_after_cycle_completed(client, auth, session) -> None:
    """计划到期后状态是 completed，周期内漏掉的任务仍要能补。"""
    plan = await activate_plan(client, auth)
    await shift_back(session, plan, days=20)

    # 让计划过期：结束日拉到昨天，列表接口会把它收成 completed
    row = await session.get(HealthPlan, UUID(plan["id"]))
    row.end_date = business_today() - timedelta(days=1)
    await session.commit()
    # 主列表默认不展示 completed，要带 include_cancelled 才能看到它
    listed = (await client.get("/api/v1/plans?include_cancelled=true", headers=auth)).json()["data"]
    assert next(item for item in listed if item["id"] == plan["id"])["status"] == "completed"

    detail = (await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)).json()["data"]
    # 找一个周期内、还没打卡的过去任务
    pending = [
        item for item in detail["tasks"]
        if item["scheduled_date"] <= business_today().isoformat() and not item["checkin_status"]
    ]
    assert pending, "过期计划里应有可补打的任务"
    target = pending[0]

    response = await client.post(
        f"/api/v1/tasks/{target['id']}/checkins", json={"status": "completed"}, headers=auth
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["checkin_date"] == target["scheduled_date"]


async def test_backfill_still_rejects_future_task(client, auth) -> None:
    """放开补打不等于能打未来的卡。"""
    plan = await activate_plan(client, auth)
    tomorrow = (business_today() + timedelta(days=1)).isoformat()
    future = next(item for item in plan["tasks"] if item["scheduled_date"] == tomorrow)

    response = await client.post(f"/api/v1/tasks/{future['id']}/checkins", json={"status": "completed"}, headers=auth)
    assert response.status_code == 409


async def test_backfill_rejects_date_outside_cycle(client, auth) -> None:
    """打卡日期必须落在计划周期内，不能补到周期开始之前。"""
    plan = await activate_plan(client, auth)
    today = business_today().isoformat()
    task = next(item for item in plan["tasks"] if item["scheduled_date"] == today)
    before = (business_today() - timedelta(days=1)).isoformat()
    # 今天是计划第一天，昨天不在周期内
    response = await client.post(
        f"/api/v1/tasks/{task['id']}/checkins",
        json={"status": "completed", "checkin_date": before},
        headers=auth,
    )
    assert response.status_code == 422 or response.status_code == 400


async def test_paused_plan_still_blocks_checkin(client, auth) -> None:
    """暂停的计划仍然不能打卡，补打放行不能把暂停也一起放开。"""
    plan = await activate_plan(client, auth)
    today = business_today().isoformat()
    task = next(item for item in plan["tasks"] if item["scheduled_date"] == today)
    await client.post(f"/api/v1/plans/{plan['id']}/pause", headers=auth)

    response = await client.post(f"/api/v1/tasks/{task['id']}/checkins", json={"status": "completed"}, headers=auth)
    assert response.status_code >= 400
