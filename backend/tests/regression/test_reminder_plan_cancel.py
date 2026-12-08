"""计划取消后，挂在它上面的提醒必须一起收掉。

原来的 bug：`reminder_service.sync` 只在有 active 计划时干活，计划一取消就整段
提前 return，库里已经生成的未读提醒没有任何人处理。用户看到的是计划没了，
顶部铃铛还在报数，点进提醒中心还是一排「今日任务待完成」。

口径：计划取消、被新版本顶替、自然到期之后，挂在它上面的
「今日任务待完成」「有任务未记录」「计划即将结束」都不再有可执行的动作。
这里只标已读不删行，提醒中心「全部」里还能查到这条通知。
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import select

from app.core.timeutil import business_today
from app.db.models import HealthPlan, Notification, User
from tests.helpers import activate_plan

# sync 只在有 active 计划时才会走生成分支；取消之后走的是提前 return 的那条路，
# 这条用例专门钉住「提前返回也要先清理」。
async def test_cancelled_plan_unread_reminders_are_resolved(client, auth) -> None:
    plan = await activate_plan(client, auth)

    before = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    unread = [item for item in before if item["read_at"] is None]
    assert unread, "前提：生效计划应当生成未读提醒"

    response = await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)
    assert response.status_code == 200, response.text

    after = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    assert [item for item in after if item["read_at"] is None] == []


async def test_cancelled_plan_reminders_stay_in_history(client, auth) -> None:
    """只标已读，不删行。删掉的话提醒中心「全部」里连痕迹都没有，用户没法回溯。"""
    plan = await activate_plan(client, auth)
    task_ids = {item["id"] for item in plan["tasks"]}

    before = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    task_due_before = [
        item for item in before if item["notification_type"] == "task_due" and item["related_object_id"] in task_ids
    ]
    assert task_due_before

    await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)

    after = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    task_due_after = [
        item for item in after if item["notification_type"] == "task_due" and item["related_object_id"] in task_ids
    ]
    assert len(task_due_after) == len(task_due_before)
    assert all(item["read_at"] is not None for item in task_due_after)


async def test_cancelled_plan_does_not_generate_more_reminders(client, auth) -> None:
    plan = await activate_plan(client, auth)
    await client.get("/api/v1/reminders", headers=auth)
    await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)

    first = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    second = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    # 再刷两次不该冒出新的未读，也不该多出行
    assert len(second) == len(first)
    assert [item for item in second if item["read_at"] is None] == []


async def test_cancelled_plan_end_reminder_is_resolved(client, auth, session) -> None:
    """计划级提醒（related_object_id 是 plan_id）同样要收掉，不能只处理任务级。"""
    plan = await activate_plan(client, auth)

    row = await session.get(HealthPlan, UUID(plan["id"]))
    row.end_date = business_today() + timedelta(days=1)
    await session.commit()

    before = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    assert any(item["notification_type"] == "plan_end" and item["read_at"] is None for item in before)

    await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)

    after = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    plan_end = [item for item in after if item["notification_type"] == "plan_end"]
    assert plan_end
    assert all(item["read_at"] is not None for item in plan_end)


async def test_cancelling_one_plan_does_not_touch_other_users_reminders(client, auth, session) -> None:
    plan = await activate_plan(client, auth)

    from tests.helpers import register_user

    other = await register_user(client, "remother")
    other_id = await session.scalar(select(User.id).where(User.username == "remother"))
    session.add(
        Notification(
            user_id=other_id,
            notification_type="task_due",
            title="他人的待办",
            content="不该被本用户的计划取消动到",
            dedup_key="task_due:remother:manual",
        )
    )
    await session.commit()
    assert other.json()["data"]["access_token"]

    await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)
    await client.get("/api/v1/reminders", headers=auth)

    row = await session.scalar(select(Notification).where(Notification.dedup_key == "task_due:remother:manual"))
    assert row.read_at is None