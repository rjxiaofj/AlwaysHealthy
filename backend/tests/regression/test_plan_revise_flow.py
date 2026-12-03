"""计划修改链路的三个缺陷回归。

1. 改一次计划会产生新草稿，`pending_version` 必须给最新的那版，否则计划页
   显示的还是用户已经看过、要求改掉的那一版。
2. 连续两次「要求修改」后修改轮次用尽，回复不能说「计划已确认」。
"""

from tests.helpers import (
    activate_plan,
    collect_events,
    confirm_profile,
    patch_profile,
    reach_plan_review,
    start_assessment,
)


async def adjust(client, headers, plan_id: str, reason: str):
    response = await client.post(f"/api/v1/plans/{plan_id}/adjust", json={"reason": reason}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def detail(client, headers, plan_id: str):
    response = await client.get(f"/api/v1/plans/{plan_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def resume(client, headers, run_id: str, payload: dict):
    return await collect_events(client, "POST", f"/api/v1/runs/{run_id}/resume/stream", headers, payload)


async def test_pending_version_is_latest_draft(client, auth) -> None:
    plan = await activate_plan(client, auth)

    first = await adjust(client, auth, plan["id"], "任务太多，想减到每天两项")
    second = await adjust(client, auth, plan["id"], "还是太多，每天一项")

    data = await detail(client, auth, plan["id"])
    assert data["pending_version"]["id"] == second["version_id"]
    assert data["pending_version"]["version_no"] == second["version_no"]

    # 旧草稿要收敛成作废，不能挂着让用户点回旧版
    status_by_id = {item["id"]: item["status"] for item in data["versions"]}
    assert status_by_id[first["version_id"]] == "cancelled"
    assert status_by_id[second["version_id"]] == "draft"

    # 确认最新草稿，生效的必须是它
    response = await client.post(
        f"/api/v1/plans/{plan['id']}/approve",
        json={"version_id": second["version_id"]},
        headers=auth,
    )
    assert response.status_code == 200, response.text
    approved = response.json()["data"]
    assert approved["current_version_id"] == second["version_id"]


async def test_plan_modify_twice_does_not_claim_confirmed(client, auth) -> None:
    plan_confirm = await reach_plan_review(client, auth)

    first = await resume(
        client,
        auth,
        plan_confirm["run_id"],
        {"approval_type": "plan", "decision": "modify", "feedback": "任务太多，希望每天只安排两项"},
    )
    again = next(data for name, data in first if name == "confirmation_required")
    assert again["summary"]["task_count"] < plan_confirm["summary"]["task_count"]

    second = await resume(
        client,
        auth,
        again["run_id"],
        {"approval_type": "plan", "decision": "modify", "feedback": "还是太多，每天一项"},
    )
    third = next(data for name, data in second if name == "confirmation_required")

    # 第三次再要求修改时轮次用尽，不再生成新版本，也不能说「已确认」
    last = await resume(
        client,
        auth,
        third["run_id"],
        {"approval_type": "plan", "decision": "modify", "feedback": "再少一点"},
    )
    names = [name for name, _ in last]
    assert "confirmation_required" not in names

    text = "".join(data["content"] for name, data in last if name == "token")
    assert "已确认" not in text
    assert "确认" in text

    data = await detail(client, auth, third["plan_id"])
    assert data["status"] == "pending_review"
    assert data["pending_version"] is not None
    assert data["pending_version"]["version_no"] == 3


async def test_plan_modify_applies_daily_limit(client, auth) -> None:
    plan_confirm = await reach_plan_review(client, auth)
    original = plan_confirm["summary"]["task_count"]

    events = await resume(
        client,
        auth,
        plan_confirm["run_id"],
        {"approval_type": "plan", "decision": "modify", "feedback": "任务太多，希望每天只安排两项"},
    )
    again = next(data for name, data in events if name == "confirmation_required")

    # 原计划 14 天约 3 项/天，收到每天两项后任务数要真的下降
    assert again["summary"]["task_count"] < original
    data = await detail(client, auth, again["plan_id"])
    pending = data["pending_version"]
    per_day: dict[str, int] = {}
    for task in pending["tasks"]:
        # 每日三餐是固定项，不受「每天两项」的可调任务上限约束，统计时排除
        if task.get("category") == "meal":
            continue
        per_day[task["scheduled_date"]] = per_day.get(task["scheduled_date"], 0) + 1
    assert per_day, "可调任务不应被清空"
    assert max(per_day.values()) <= 2
