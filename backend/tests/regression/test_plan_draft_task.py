from uuid import uuid4

from tests.helpers import activate_plan, register_another


async def adjust_plan(client, headers, plan_id, reason="任务太多，想减掉一些"):
    response = await client.post(f"/api/v1/plans/{plan_id}/adjust", json={"reason": reason}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]["version_id"]


async def detail(client, headers, plan_id):
    return (await client.get(f"/api/v1/plans/{plan_id}", headers=headers)).json()["data"]


async def remove_task(client, headers, plan_id, version_id, task_id):
    return await client.delete(
        f"/api/v1/plans/{plan_id}/versions/{version_id}/tasks/{task_id}", headers=headers
    )


async def test_removing_draft_task_shrinks_pending_version(client, auth) -> None:
    plan = await activate_plan(client, auth)
    version_id = await adjust_plan(client, auth, plan["id"])

    pending = (await detail(client, auth, plan["id"]))["pending_version"]
    assert len(pending["tasks"]) == len(plan["tasks"])
    victim = pending["tasks"][0]["id"]

    response = await remove_task(client, auth, plan["id"], version_id, victim)
    assert response.status_code == 200, response.text

    pending = response.json()["data"]["pending_version"]
    assert len(pending["tasks"]) == len(plan["tasks"]) - 1
    assert victim not in [item["id"] for item in pending["tasks"]]


async def test_removed_task_disappears_after_approve(client, auth) -> None:
    plan = await activate_plan(client, auth)
    version_id = await adjust_plan(client, auth, plan["id"])
    pending = (await detail(client, auth, plan["id"]))["pending_version"]
    victim = pending["tasks"][0]["id"]
    remaining = len(pending["tasks"]) - 1

    await remove_task(client, auth, plan["id"], version_id, victim)
    response = await client.post(
        f"/api/v1/plans/{plan['id']}/approve", json={"version_id": version_id}, headers=auth
    )
    assert response.status_code == 200, response.text

    data = response.json()["data"]
    assert len(data["tasks"]) == remaining
    assert victim not in [item["id"] for item in data["tasks"]]
    assert data["pending_version"] is None


async def test_cannot_remove_last_task(client, auth) -> None:
    plan = await activate_plan(client, auth)
    version_id = await adjust_plan(client, auth, plan["id"])
    tasks = (await detail(client, auth, plan["id"]))["pending_version"]["tasks"]

    for item in tasks[:-1]:
        response = await remove_task(client, auth, plan["id"], version_id, item["id"])
        assert response.status_code == 200, response.text

    response = await remove_task(client, auth, plan["id"], version_id, tasks[-1]["id"])
    assert response.status_code == 409
    assert response.json()["code"] == "RESOURCE_CONFLICT"


async def test_cannot_remove_task_from_active_version(client, auth) -> None:
    plan = await activate_plan(client, auth)
    task_id = plan["tasks"][0]["id"]
    response = await remove_task(client, auth, plan["id"], plan["current_version_id"], task_id)
    assert response.status_code == 409


async def test_remove_unknown_task_returns_404(client, auth) -> None:
    plan = await activate_plan(client, auth)
    version_id = await adjust_plan(client, auth, plan["id"])
    response = await remove_task(client, auth, plan["id"], version_id, str(uuid4()))
    assert response.status_code == 404


async def test_remove_task_of_other_user_plan_returns_404(client, auth) -> None:
    plan = await activate_plan(client, auth)
    version_id = await adjust_plan(client, auth, plan["id"])
    task_id = (await detail(client, auth, plan["id"]))["pending_version"]["tasks"][0]["id"]

    other = await register_another(client)
    response = await remove_task(client, other, plan["id"], version_id, task_id)
    assert response.status_code == 404


async def test_pending_tasks_carry_detail_fields(client, auth) -> None:
    """确认卡要就地展示每条任务的做法与完成标准。

    聊天页的计划确认卡只拿得到待确认版本的 tasks，缺这两项时用户只能看到标题，
    想提修改意见也没依据。这两项必须跟着 pending_version 一起返回。
    """
    plan = await activate_plan(client, auth)
    await adjust_plan(client, auth, plan["id"])

    pending = (await detail(client, auth, plan["id"]))["pending_version"]
    assert pending["tasks"], "待确认版本必须至少有一项任务"
    for item in pending["tasks"]:
        assert "completion_criteria" in item
        assert item["completion_criteria"], "完成标准不能为空"
        assert "description" in item
        assert "category" in item


async def test_pending_tasks_carry_detail_fields(client, auth) -> None:
    """确认卡要就地展示每条任务的做法与完成标准。

    聊天页的计划确认卡只拿得到待确认版本的 tasks，缺这两项时用户只能看到标题，
    想提修改意见也没依据。这两项必须跟着 pending_version 一起返回。
    """
    plan = await activate_plan(client, auth)
    await adjust_plan(client, auth, plan["id"])

    pending = (await detail(client, auth, plan["id"]))["pending_version"]
    assert pending["tasks"], "待确认版本必须至少有一项任务"
    for item in pending["tasks"]:
        assert "completion_criteria" in item
        assert item["completion_criteria"], "完成标准不能为空"
        assert "description" in item
        assert "category" in item


async def test_conversation_preview_skips_confirm_messages(client, auth) -> None:
    """会话列表预览不能拿确认卡文案充数。

    每次弹确认卡后端都存一条 message_type='confirm'，它的内容不是对话本身。
    预览取最后一条时正好取到它，列表里就会一直显示「计划需要你确认后才会生效」。
    """
    from tests.helpers import reach_plan_review

    await reach_plan_review(client, auth)
    response = await client.get("/api/v1/conversations", headers=auth)
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert rows, "至少有当前这条会话"
    for row in rows:
        preview = row.get("last_message") or ""
        assert "计划需要你确认后才会生效" not in preview


async def test_conversation_preview_skips_confirm_messages(client, auth) -> None:
    """会话列表预览不能拿确认卡文案充数。

    每次弹确认卡后端都存一条 message_type='confirm'，它的内容不是对话本身。
    预览取最后一条时正好取到它，列表里就会一直显示「计划需要你确认后才会生效」。
    """
    from tests.helpers import reach_plan_review

    await reach_plan_review(client, auth)
    response = await client.get("/api/v1/conversations", headers=auth)
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert rows, "至少有当前这条会话"
    for row in rows:
        preview = row.get("last_message") or ""
        assert "计划需要你确认后才会生效" not in preview
