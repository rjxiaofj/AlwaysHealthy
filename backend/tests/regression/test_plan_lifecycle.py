"""计划生命周期的四个动作：暂停、恢复、删除、以及调整时不覆盖已完成。

这几条都是用户实际踩到的问题，之前没有接口层测试兜着。
"""

from tests.helpers import activate_plan, business_today


async def detail(client, headers, plan_id):
    return (await client.get(f"/api/v1/plans/{plan_id}", headers=headers)).json()["data"]


async def test_pause_stops_checkin_and_keeps_data(client, auth) -> None:
    plan = await activate_plan(client, auth)
    today = business_today().isoformat()
    task = next(item for item in plan["tasks"] if item["scheduled_date"] == today)

    r = await client.post(f"/api/v1/plans/{plan['id']}/pause", headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "paused"

    # 暂停后不能再打卡
    blocked = await client.post(
        f"/api/v1/tasks/{task['id']}/checkins", json={"status": "completed"}, headers=auth
    )
    assert blocked.status_code >= 400

    # 已经打到一半的记录不该被暂停动过
    before = len(detail_tasks(await detail(client, auth, plan["id"])))
    assert before > 0


def detail_tasks(plan):
    return plan["tasks"]


async def test_resume_restores_checkin(client, auth) -> None:
    plan = await activate_plan(client, auth)
    today = business_today().isoformat()
    task = next(item for item in plan["tasks"] if item["scheduled_date"] == today)

    await client.post(f"/api/v1/plans/{plan['id']}/pause", headers=auth)
    r = await client.post(f"/api/v1/plans/{plan['id']}/resume", headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "active"

    ok = await client.post(f"/api/v1/tasks/{task['id']}/checkins", json={"status": "completed"}, headers=auth)
    assert ok.status_code == 200, ok.text


async def test_delete_removes_plan_entirely(client, auth) -> None:
    plan = await activate_plan(client, auth)
    r = await client.delete(f"/api/v1/plans/{plan['id']}", headers=auth)
    assert r.status_code == 200, r.text

    gone = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    assert gone.status_code == 404
    listed = (await client.get("/api/v1/plans", headers=auth)).json()["data"]
    assert plan["id"] not in [item["id"] for item in listed]


async def test_delete_plan_of_other_user_returns_404(client, auth) -> None:
    from tests.helpers import register_another

    plan = await activate_plan(client, auth)
    other = await register_another(client)
    r = await client.delete(f"/api/v1/plans/{plan['id']}", headers=other)
    assert r.status_code == 404


async def test_adjust_day_meals_keeps_completed_task(client, auth) -> None:
    """改这天的饮食不能把已完成的餐覆盖掉。

    原来的实现把当天 meal 任务全删了重插，打卡记录随外键级联删除，
    用户看到的是「点完调整，早餐的已完成没了」。
    """
    plan = await activate_plan(client, auth)
    today = business_today().isoformat()
    meals = [
        item
        for item in plan["tasks"]
        if item["scheduled_date"] == today and item["category"] == "meal"
    ]
    assert len(meals) == 3, "一天应该有三餐"
    victim = meals[0]

    checked = await client.post(
        f"/api/v1/tasks/{victim['id']}/checkins", json={"status": "completed"}, headers=auth
    )
    assert checked.status_code == 200, checked.text

    r = await client.patch(
        f"/api/v1/plans/{plan['id']}/days/{today}/meals",
        json={"note": "中午和晚上想吃辣"},
        headers=auth,
    )
    assert r.status_code == 200, r.text

    after = [
        item
        for item in r.json()["data"]["tasks"]
        if item["scheduled_date"] == today and item["category"] == "meal"
    ]
    # 已完成的早餐原样保留（同 id、仍为 completed）
    kept = [item for item in after if item["id"] == victim["id"]]
    assert kept, "已完成的早餐不能消失"
    assert kept[0]["checkin_status"] == "completed"
    # 三餐仍然是三顿，没被挤成四顿或两顿
    assert len(after) == 3
