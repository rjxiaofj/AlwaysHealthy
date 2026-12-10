"""关联回测用例，对应 docs/impact 的 RT-01 至 RT-04。

关注的是改动一处之后，相邻功能是否被带坏：分页、版本、快照、去重。
"""

from tests.helpers import activate_plan, patch_profile, run_assessment_to_report


async def test_rt_01_assessment_list_pagination(client, auth):
    await patch_profile(client, auth)
    first = await client.post("/api/v1/assessments", headers=auth)
    second = await client.post("/api/v1/assessments", headers=auth)
    assert first.status_code == 200
    assert second.status_code == 200

    page_1 = await client.get("/api/v1/assessments", params={"page": 1, "page_size": 1}, headers=auth)
    page_2 = await client.get("/api/v1/assessments", params={"page": 2, "page_size": 1}, headers=auth)

    data_1 = page_1.json()["data"]
    data_2 = page_2.json()["data"]
    assert data_1["total"] == 2
    assert len(data_1["items"]) == 1
    assert len(data_2["items"]) == 1
    # 翻页要真的换一条，不能两页返回同一条
    assert data_1["items"][0]["id"] != data_2["items"][0]["id"]


async def test_rt_02_plan_versions_match_current(client, auth):
    plan = await activate_plan(client, auth)

    await client.post(
        f"/api/v1/plans/{plan['id']}/adjust",
        headers=auth,
        json={"reason": "先把强度降一点"},
    )

    versions = await client.get(f"/api/v1/plans/{plan['id']}/versions", headers=auth)
    detail = await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)
    listed = versions.json()["data"]
    detail_versions = detail.json()["data"]["versions"]

    assert [item["id"] for item in listed] == [item["id"] for item in detail_versions]

    current_version_id = detail.json()["data"]["current_version_id"]
    active = [item for item in listed if item["status"] == "active"]
    assert len(active) == 1
    assert active[0]["id"] == current_version_id


async def test_rt_02_second_generation_revises_same_plan(client, auth):
    """已有执行中的计划时，"再生成一份"要落成对它的调整。

    原先是新建一份、把旧的顶成 superseded 藏进历史区，用户看到的是
    「凭空多一份空计划、原来那份不见了」。现在改成同一份计划上出新版本，
    打卡记录和周期都不中断。
    """
    first = await activate_plan(client, auth)
    second = await activate_plan(client, auth)

    # 还是同一份计划，状态保持执行中
    assert second["id"] == first["id"]
    detail = (await client.get(f"/api/v1/plans/{first['id']}", headers=auth)).json()["data"]
    assert detail["status"] == "active"
    # 版本数增加了，旧版本让位给新版本，但不是整份计划被顶掉
    assert len(detail["versions"]) >= 2
    active_versions = [item for item in detail["versions"] if item["status"] == "active"]
    assert len(active_versions) == 1


async def test_rt_03_report_content_frozen_after_profile_change(client, auth):
    await run_assessment_to_report(client, auth)

    reports = await client.get("/api/v1/reports", headers=auth)
    report_id = reports.json()["data"][0]["id"]
    before = (await client.get(f"/api/v1/reports/{report_id}", headers=auth)).json()["data"]["content"]

    # 档案改了，历史报告读的是落库快照，不应该跟着变
    await patch_profile(client, auth, weight_kg=80, waist_cm=92)

    after = (await client.get(f"/api/v1/reports/{report_id}", headers=auth)).json()["data"]["content"]
    assert after == before


async def test_rt_04_reminder_not_duplicated_on_revisit(client, auth):
    await activate_plan(client, auth)

    first = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    second = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    assert len(first) == len(second)
    assert [item["id"] for item in first] == [item["id"] for item in second]

    target = first[0]
    await client.post(f"/api/v1/reminders/{target['id']}/read", headers=auth)

    third = (await client.get("/api/v1/reminders", headers=auth)).json()["data"]
    assert len(third) == len(second)
    read_item = next(item for item in third if item["id"] == target["id"])
    assert read_item["read_at"] is not None
