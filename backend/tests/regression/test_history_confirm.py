"""既往史：对话里说的病史要过确认卡才落库，AI 不规范名也不许擅自改写。

用户诉求：「我和 AI 对话的时候，顺便可以把管理信息添加或者删减，然后显示在前端；
症状不应该只有这么几个，应该要多一点还可以用户自定义。如果用户的命名不规范，
AI 可以帮忙改写，但是改写的时候要经过用户的确认，被拒绝按原话保留。」

这条用例盯三件事：
1. 从对话里认出的病名先落成候选，不直接落库（否则 AI 等于替用户改口供）
2. 确认卡三选（按规范名记 / 按原话记 / 不记）分别落成什么
3. 自定义条目在前端拿到的展示名是用户原话，不是 custom: 编码
"""

from tests.helpers import collect_events, new_conversation, patch_profile

# 这句话里「血压高」不是规范名，规范名是高血压；「脂肪肝」同理
CUSTOM_TEXT = "我今年39岁，男，身高175，体重88公斤，血压高，另外脂肪肝"


async def resume(client, headers, run_id: str, payload: dict):
    return await collect_events(
        client, "POST", f"/api/v1/runs/{run_id}/resume/stream", headers, payload
    )


def _history_items(confirm: dict) -> list[dict]:
    return (confirm.get("summary") or {}).get("items") or []


async def _reach_history_review(client, headers, text: str = CUSTOM_TEXT) -> dict:
    """发一句话，走到既往史确认卡。返回确认数据。"""
    conversation_id = await new_conversation(client, headers)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        headers,
        {"content": text},
    )
    return next(data for name, data in events if name == "confirmation_required")


def _histories(profile: dict, history_type: str | None = None) -> list[dict]:
    items = profile["medical_histories"]
    if history_type is None:
        return items
    return [item for item in items if item["history_type"] == history_type]


async def test_history_candidate_is_not_persisted_before_confirm(client, auth) -> None:
    """确认卡还没点之前，档案里一条都不该有。

    这是「AI 可以帮忙改写但要经用户确认」的最硬一条：确认前落库，用户就没得拒绝。
    """
    await patch_profile(client, auth)
    confirm = await _reach_history_review(client, auth)
    assert confirm["approval_type"] == "history"
    assert _history_items(confirm), "没有认出候选病史，确认卡是空的"

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert _histories(profile) == []


async def test_history_keeps_spoken_when_user_refuses_normalize(client, auth) -> None:
    """全部选「按原话记」时，落库的是自定义编码与用户原话，不改成规范名。"""
    await patch_profile(client, auth)
    confirm = await _reach_history_review(client, auth)
    items = _history_items(confirm)

    choices = [
        {"id": item["id"], "choice": "verbatim"}
        for item in items
        if item.get("action") == "add"
    ]
    await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "history", "decision": "approve", "history_choices": choices},
    )

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    personal = _histories(profile, "personal")
    codes = [item["condition_code"] for item in personal]
    labels = [item.get("condition_label") for item in personal]

    assert any(code.startswith("custom:") for code in codes), codes
    assert "血压高" in labels
    assert "hypertension" not in codes
    # 「脂肪肝」本身已经是编码表里的规范中文名，这类说法直接落标准编码、不留 label；
    # 它不该被错认成需要建议的别名
    assert "fatty_liver" in codes


async def test_history_normalize_uses_suggested_code(client, auth) -> None:
    """选「按规范名记」时，落库的是 suggested_code，label 留空。"""
    await patch_profile(client, auth)
    confirm = await _reach_history_review(client, auth)
    items = [
        item
        for item in _history_items(confirm)
        if item.get("action") == "add" and item.get("suggested_code")
    ]
    assert items, "这段文本里应该有可以规范化的候选"

    choices = [{"id": item["id"], "choice": "normalized"} for item in items]
    await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "history", "decision": "approve", "history_choices": choices},
    )

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    codes = [item["condition_code"] for item in _histories(profile, "personal")]
    for item in items:
        assert item["suggested_code"] in codes


async def test_history_drop_persists_nothing_for_that_item(client, auth) -> None:
    """全部选「不记」时，档案不该多出一条。"""
    await patch_profile(client, auth)
    confirm = await _reach_history_review(client, auth)
    choices = [
        {"id": item["id"], "choice": "drop"} for item in _history_items(confirm)
    ]
    await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "history", "decision": "approve", "history_choices": choices},
    )

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert _histories(profile) == []


async def test_history_display_name_falls_back_to_spoken_text(client, auth) -> None:
    """自定义条目展示的是用户那句话，不是 custom: 编码。"""
    await patch_profile(client, auth)
    confirm = await _reach_history_review(client, auth)
    choices = [
        {"id": item["id"], "choice": "verbatim"}
        for item in _history_items(confirm)
        if item.get("action") == "add"
    ]
    await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "history", "decision": "approve", "history_choices": choices},
    )

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    for item in _histories(profile, "personal"):
        assert not item["condition_code"].startswith("custom:") or item.get("condition_label")


async def test_history_missing_choice_defaults_to_verbatim(client, auth) -> None:
    """前端漏传某条时按原话记，不悄悄丢掉用户说过的病。"""
    await patch_profile(client, auth)
    confirm = await _reach_history_review(client, auth)
    add_items = [item for item in _history_items(confirm) if item.get("action") == "add"]
    assert add_items

    # 一条 choice 都不传
    await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "history", "decision": "approve"},
    )

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert len(_histories(profile, "personal")) >= len(add_items)


async def test_history_family_and_personal_are_both_kept(client, auth) -> None:
    """「我爸有高血压，我本人没有高血压」两句都要落：家族一条、本人一条移除。"""
    await patch_profile(client, auth)
    text = "我爸有高血压，我本人没有高血压"
    confirm = await _reach_history_review(client, auth, text)
    items = _history_items(confirm)
    actions = {item.get("action") for item in items}
    assert "add" in actions and "remove" in actions

    choices = [
        {"id": item["id"], "choice": "verbatim"}
        for item in items
        if item.get("action") == "add"
    ]
    await resume(
        client,
        auth,
        confirm["run_id"],
        {"approval_type": "history", "decision": "approve", "history_choices": choices},
    )

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    family = _histories(profile, "family")
    assert [item["condition_code"] for item in family] == ["hypertension"]