"""画像确认点选「需要补充」要真的把数值写进档案。

原来的缺陷：modify 分支把补充文字塞进 human_feedback 后直接进评估，
路由上没有回采集的边，档案里的旧值一个字都没变，用户填的纠错值等于没填。
"""

from tests.helpers import collect_events, patch_profile, start_assessment


async def resume(client, headers, run_id: str, payload: dict):
    return await collect_events(
        client, "POST", f"/api/v1/runs/{run_id}/resume/stream", headers, payload
    )


async def test_profile_modify_rewrites_snapshot(client, auth) -> None:
    await patch_profile(client, auth)  # 身高 175、体重 88
    confirm = await start_assessment(client, auth)
    assert confirm["summary"]["weight_kg"] == 88

    events = await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "profile", "decision": "modify", "feedback": "体重其实是92公斤"},
    )

    # 补充后必须重新弹确认，让用户看到改完的值，而不是直接进评估
    again = next(data for name, data in events if name == "confirmation_required")
    assert again["approval_type"] == "profile"
    assert again["summary"]["weight_kg"] == 92
    assert again["summary"]["bmi"] == 30.0

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert profile["weight_kg"] == 92


async def test_profile_modify_keeps_other_fields(client, auth) -> None:
    await patch_profile(client, auth)
    confirm = await start_assessment(client, auth)

    events = await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "profile", "decision": "modify", "feedback": "身高其实178"},
    )
    again = next(data for name, data in events if name == "confirmation_required")

    assert again["summary"]["height_cm"] == 178
    # 没有提到的字段不能被清空
    assert again["summary"]["weight_kg"] == 88


async def test_profile_modify_without_feedback_stays_on_confirmation(client, auth) -> None:
    await patch_profile(client, auth)
    confirm = await start_assessment(client, auth)

    events = await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "profile", "decision": "modify", "feedback": ""},
    )

    names = [name for name, _ in events]
    assert "confirmation_required" in names
    assert "run_completed" not in names
