"""计划列表隐藏已取消项、以及重命名的回归用例。

用户口径：已取消的计划不占主列表，但「留一个地方展示」，所以默认隐藏、
带 include_cancelled=true 能取出来；重命名只改标题，不建新版本、不碰任务。
"""

from tests.helpers import activate_plan, today_task_id


async def test_cancelled_plan_hidden_from_default_list(client, auth) -> None:
    plan = await activate_plan(client, auth)
    await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)

    rows = (await client.get("/api/v1/plans", headers=auth)).json()["data"]
    assert all(item["status"] != "cancelled" for item in rows)
    assert plan["id"] not in {item["id"] for item in rows}

    # 历史区单独取，已取消的计划仍能查到，不是彻底消失
    history = (await client.get("/api/v1/plans?include_cancelled=true", headers=auth)).json()["data"]
    assert plan["id"] in {item["id"] for item in history}


async def test_active_plan_still_listed(client, auth) -> None:
    plan = await activate_plan(client, auth)

    rows = (await client.get("/api/v1/plans", headers=auth)).json()["data"]
    assert plan["id"] in {item["id"] for item in rows}


async def test_rename_plan_changes_title_only(client, auth) -> None:
    plan = await activate_plan(client, auth)
    version_before = plan["current_version_id"]
    tasks_before = len(plan["tasks"])

    response = await client.patch(
        f"/api/v1/plans/{plan['id']}/title",
        headers=auth,
        json={"title": "我的降压计划（改名）"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["title"] == "我的降压计划（改名）"

    detail = (await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)).json()["data"]
    assert detail["title"] == "我的降压计划（改名）"
    # 改名不该产生新版本，也不该动任务
    assert detail["current_version_id"] == version_before
    assert len(detail["tasks"]) == tasks_before


async def test_rename_rejects_blank_title(client, auth) -> None:
    """空白标题由 schema 挡在入参阶段。

    这里断言的是 422 而不是 409：min_length=1 只挡空串，纯空格能过 schema，
    真正的 strip 判断在 service 里。两种入口都要能挡住，所以分开测。
    """
    plan = await activate_plan(client, auth)

    empty = await client.patch(f"/api/v1/plans/{plan['id']}/title", headers=auth, json={"title": ""})
    assert empty.status_code == 422

    blank = await client.patch(f"/api/v1/plans/{plan['id']}/title", headers=auth, json={"title": "   "})
    assert blank.status_code == 409
    assert "不能为空" in blank.json()["message"]


async def test_rename_other_user_plan_not_found(client, auth) -> None:
    from tests.helpers import register_user

    plan = await activate_plan(client, auth)
    other = await register_user(client, "plantitleother")
    other_headers = {"Authorization": f"Bearer {other.json()['data']['access_token']}"}

    response = await client.patch(
        f"/api/v1/plans/{plan['id']}/title", headers=other_headers, json={"title": "劫持"}
    )
    assert response.status_code == 404


async def test_rename_keeps_checkin_working(client, auth) -> None:
    plan = await activate_plan(client, auth)
    task_id = today_task_id(plan)

    await client.patch(f"/api/v1/plans/{plan['id']}/title", headers=auth, json={"title": "改名后仍可打卡"})

    response = await client.post(f"/api/v1/tasks/{task_id}/checkins", json={"status": "completed"}, headers=auth)
    assert response.status_code == 200, response.text