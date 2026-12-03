from datetime import timedelta

from app.core.timeutil import business_today
from tests.helpers import activate_plan

# 计划按 start_date 生成任务，start_date 默认今天，所以明天一定有任务
from tests.helpers import today_task_id


async def test_checkin_future_date_rejected(client, auth) -> None:
    """未到日期不能提前打卡：完成是发生在过去或当下的动作，打未来的卡会伪造执行率。"""
    plan = await activate_plan(client, auth)
    task_id = today_task_id(plan)
    tomorrow = business_today() + timedelta(days=1)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/checkins",
        headers=auth,
        json={"status": "completed", "checkin_date": tomorrow.isoformat()},
    )
    assert response.status_code == 409, response.text


async def test_checkin_today_allowed(client, auth) -> None:
    """当天与过去日期仍可正常打卡，别把合法路径一起堵了。"""
    plan = await activate_plan(client, auth)
    task_id = today_task_id(plan)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/checkins",
        headers=auth,
        json={"status": "completed"},
    )
    assert response.status_code == 200, response.text


async def test_checkin_future_task_rejected_without_date(client, auth) -> None:
    """给排在未来某天的任务打卡，即使不传 checkin_date（默认今天）也必须拒绝。

    真实场景：计划页把明天的任务也列出来，用户点「完成」时前端只带 status，
    checkin_date 缺省成今天。只看 checkin_date 会以为是在给今天打卡而放行。
    """
    plan = await activate_plan(client, auth)
    tomorrow = business_today() + timedelta(days=1)
    future_task = next(
        item for item in plan["tasks"] if item["scheduled_date"] == tomorrow.isoformat()
    )

    response = await client.post(
        f"/api/v1/tasks/{future_task['id']}/checkins",
        headers=auth,
        json={"status": "completed"},
    )
    assert response.status_code == 409, response.text
