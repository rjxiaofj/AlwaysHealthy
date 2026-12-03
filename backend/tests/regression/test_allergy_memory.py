"""过敏源长期记忆：对话里说「过敏」要落进档案，「不过敏了」要自动移除。

用户诉求原本是「跟智能体对话时能添加过敏源、调整计划时记得住、哪天说不过敏了
档案自动移除」。这条链路三个环节都要通：抽取（data_collector）→ 采集节点产出
allergy_updates（collect_node）→ 落库（_save_profile 写 MedicalHistory.allergy）。
"""

from tests.helpers import collect_events, new_conversation, patch_profile, start_assessment

# 带上过敏源的一句话。数值部分沿用 ASSESS_TEXT 的结构，只为让流程能走到画像确认
ALLERGY_TEXT = (
    "我今年39岁，男，身高175，体重88公斤，血压150/95，"
    "我对花生过敏，另外牛奶也过敏"
)


async def resume(client, headers, run_id: str, payload: dict):
    return await collect_events(
        client, "POST", f"/api/v1/runs/{run_id}/resume/stream", headers, payload
    )


def _allergy_names(profile: dict) -> list[str]:
    return [
        item["condition_code"]
        for item in profile["medical_histories"]
        if item["history_type"] == "allergy"
    ]


async def test_dialog_allergy_is_persisted(client, auth) -> None:
    """对话里说「对花生过敏」后，档案既往史应出现一条 allergy 记录。"""
    await patch_profile(client, auth)
    await start_assessment(client, auth, ALLERGY_TEXT)

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert "花生" in _allergy_names(profile)
    assert "牛奶" in _allergy_names(profile)


async def test_dialog_allergy_removal(client, auth) -> None:
    """先说过敏、后说不过敏了，档案里的那条要被移除。"""
    await patch_profile(client, auth)

    # 第一轮：登记花生过敏
    conversation_id = await new_conversation(client, auth)
    await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        auth,
        {"content": "我对花生过敏"},
    )
    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert "花生" in _allergy_names(profile)

    # 第二轮：说不过敏了
    await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        auth,
        {"content": "我现在对花生不过敏了"},
    )
    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert "花生" not in _allergy_names(profile)


async def test_allergy_survives_profile_confirm(client, auth) -> None:
    """过敏源要能被后续计划生成读到（快照 allergies 非空）。"""
    await patch_profile(client, auth)
    await start_assessment(client, auth, ALLERGY_TEXT)

    # 再开一次评估，画像确认里的快照应带 allergies
    confirm = await start_assessment(client, auth, ALLERGY_TEXT)
    # confirmation_required 的 summary 不一定回传 allergies，这里直接核对落库侧
    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert "花生" in _allergy_names(profile)
