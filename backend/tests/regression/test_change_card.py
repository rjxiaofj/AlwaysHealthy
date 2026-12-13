"""修改记录卡：每次计划改动与档案更正都要在对话里留一条可回看的消息。

原来只有 run.meta 里的临时确认卡，处理完就没了，历史里查不到「改了什么」。
这里验证三件事：
1. 计划首次生成、调整改版都落一条 `change_card`，带 diff 快照；
2. 计划确认 / 放弃后卡片状态跟着改；
3. 画像补充改了值才出「答案已更正」卡，没改动不出。
"""

from sqlalchemy import select

from app.db.models import ConversationMessage
from tests.helpers import (
    activate_plan,
    collect_events,
    confirm_profile,
    patch_profile,
    reach_plan_review,
    start_assessment,
)


async def _change_cards(client, headers):
    conversations = await client.get("/api/v1/conversations", headers=headers)
    conversation_id = conversations.json()["data"][0]["id"]
    response = await client.get(f"/api/v1/conversations/{conversation_id}/messages", headers=headers)
    assert response.status_code == 200, response.text
    return [item for item in response.json()["data"] if item["message_type"] == "change_card"]


async def test_plan_create_records_change_card(client, auth) -> None:
    """首次生成计划要留一张「计划已生成」卡，带任务数与周期。"""
    plan_confirm = await reach_plan_review(client, auth)

    cards = await _change_cards(client, auth)
    assert len(cards) == 1, [item["content"] for item in cards]
    card = cards[0]
    assert card["meta"]["kind"] == "plan_change"
    assert card["meta"]["action"] == "created"
    assert card["meta"]["plan_id"] == plan_confirm["plan_id"]
    assert card["meta"]["duration_days"] == plan_confirm["summary"]["duration_days"]
    assert card["meta"]["task_count"] == plan_confirm["summary"]["task_count"]
    assert card["meta"]["status"] == "pending"


async def test_plan_revision_card_has_diff(client, auth) -> None:
    """改一版计划要留一张带前后对比的卡，diff 在写入那一刻算好。"""
    plan_confirm = await reach_plan_review(client, auth)

    events = await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "plan", "decision": "modify", "feedback": "任务太多，希望每天只安排两项"},
    )
    again = next(data for name, data in events if name == "confirmation_required")

    cards = await _change_cards(client, auth)
    revisions = [item for item in cards if item["meta"].get("action") == "revised"]
    assert len(revisions) == 1, [item["content"] for item in revisions]
    meta = revisions[0]["meta"]
    assert meta["plan_id"] == again["plan_id"]
    assert meta["to_version"] == 2
    assert meta["reason"] == "任务太多，希望每天只安排两项"
    # 每日上限收紧后一定会删掉部分任务，diff 不能是空的
    assert meta["total"] > 0
    assert meta["counts"]["removed"] > 0
    assert meta["items"], "卡片没有明细就只剩一句总数，用户看不出改了什么"


async def test_change_card_status_follows_approval(client, auth) -> None:
    """计划确认后卡片状态要变成已生效，不能永远停在待确认。"""
    plan_confirm = await reach_plan_review(client, auth)

    response = await client.post(
        f"/api/v1/plans/{plan_confirm['plan_id']}/approve",
        headers=auth,
        json={"version_id": plan_confirm["plan_version_id"]},
    )
    assert response.status_code == 200, response.text

    cards = await _change_cards(client, auth)
    assert cards[0]["meta"]["status"] == "approved"


async def test_change_card_status_follows_reject(client, auth) -> None:
    """放弃草稿后卡片要标成已放弃。"""
    plan_confirm = await reach_plan_review(client, auth)

    events = await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {
            "approval_type": "plan",
            "decision": "reject",
            "business_id": plan_confirm["plan_id"],
            "version_id": plan_confirm["plan_version_id"],
        },
    )
    assert events

    cards = await _change_cards(client, auth)
    assert cards[0]["meta"]["status"] == "rejected"


async def test_profile_correction_records_answer_card(client, auth) -> None:
    """画像补充改了体重，要留一张「答案已更正」卡，写清 88 → 92。"""
    await patch_profile(client, auth)
    profile_confirm = await start_assessment(client, auth)

    events = await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{profile_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "profile", "decision": "modify", "feedback": "体重其实是92公斤"},
    )
    again = next(data for name, data in events if name == "confirmation_required")
    assert again["summary"]["weight_kg"] == 92

    cards = await _change_cards(client, auth)
    revisions = [item for item in cards if item["meta"].get("kind") == "answer_revision"]
    assert len(revisions) == 1, [item["content"] for item in cards]
    meta = revisions[0]["meta"]
    fields = {item["field"]: item for item in meta["items"]}
    assert fields["weight_kg"]["before"] == 88
    assert fields["weight_kg"]["after"] == 92


async def test_no_change_card_when_supplement_changes_nothing(client, auth) -> None:
    """补充的话没抽到新值，或者值和档案一样，都不该冒出「已更正」卡。"""
    await patch_profile(client, auth)
    profile_confirm = await start_assessment(client, auth)

    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{profile_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "profile", "decision": "modify", "feedback": "体重还是88公斤"},
    )

    cards = await _change_cards(client, auth)
    revisions = [item for item in cards if item["meta"].get("kind") == "answer_revision"]
    assert revisions == []


async def test_change_card_not_duplicated(client, auth) -> None:
    """同一版只能有一张卡。_save_plan 与 _enrich_interrupt 都可能触达落库。"""
    await activate_plan(client, auth)

    cards = await _change_cards(client, auth)
    version_keys = [(item["meta"].get("plan_id"), item["meta"].get("to_version")) for item in cards]
    assert len(version_keys) == len(set(version_keys)), version_keys


async def test_meal_changes_are_summarized_not_listed(client, auth) -> None:
    """三餐换菜只汇总成一行，不逐条占明细位置。

    每次重排都会重新生成菜名，14 天就是 42 条。逐条列出来用户看到的是
    「13 处改动全是换菜」，真正的结构调整反而看不见。
    """
    plan_confirm = await reach_plan_review(client, auth)

    events = await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "plan", "decision": "modify", "feedback": "任务太多，希望每天只安排两项"},
    )
    again = next(data for name, data in events if name == "confirmation_required")

    cards = await _change_cards(client, auth)
    revisions = [item for item in cards if item["meta"].get("action") == "revised"]
    assert revisions, [item["content"] for item in cards]
    meta = revisions[0]["meta"]
    # 三餐变化有计数，但明细里不出现 category=meal 的行
    assert "meal_summary" in meta
    assert all(item["slot"] not in ("早餐", "午餐", "晚餐") for item in meta["items"])
    assert "餐换菜" in revisions[0]["content"] or meta["meal_summary"]["changed"] == 0


async def test_older_card_is_marked_superseded(client, auth) -> None:
    """新版一落库，上一版卡片要标成已替换，不能两张都挂着待确认。"""
    plan_confirm = await reach_plan_review(client, auth)

    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "plan", "decision": "modify", "feedback": "任务太多，每天只安排两项"},
    )

    cards = await _change_cards(client, auth)
    assert len(cards) == 2, [item["content"] for item in cards]
    assert cards[0]["meta"]["status"] == "superseded"
    assert cards[1]["meta"]["status"] == "pending"


async def test_similar_removals_are_merged(client, auth) -> None:
    """隔天任务被删会连着出现「某天移除晨起称重」，要合并成一行带天数。

    日期不同但槽位和前后值都一样，逐条列出来像重复 bug。
    """
    plan_confirm = await reach_plan_review(client, auth)
    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "plan", "decision": "modify", "feedback": "任务太多，每天只安排两项"},
    )

    cards = await _change_cards(client, auth)
    revisions = [item for item in cards if item["meta"].get("action") == "revised"]
    assert revisions
    items = revisions[0]["meta"]["items"]
    removed = [item for item in items if item.get("before") and not item.get("after")]
    # 同一件隔天任务只出现一行，day_count 指出影响几天
    titles = [(item["slot"], item["before"]) for item in removed]
    assert len(titles) == len(set(titles)), titles
    assert any(item.get("day_count", 1) > 1 for item in removed), "隔天删除应合并"


async def test_counts_exclude_meals(client, auth) -> None:
    """统计块只报结构调整，三餐单独汇总。

    只改菜名时 counts 不该出现「改动 16」——那 16 条是三餐，用户会误以为
    16 个监测任务被改了。
    """
    plan_confirm = await reach_plan_review(client, auth)
    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "plan", "decision": "modify", "feedback": "任务太多，每天只安排两项"},
    )

    cards = await _change_cards(client, auth)
    revisions = [item for item in cards if item["meta"].get("action") == "revised"]
    meta = revisions[0]["meta"]
    meal = meta["meal_summary"]
    counts = meta["counts"]

    # counts 与 meal_summary 不重叠：三餐变化不混进 counts
    assert counts["changed"] + counts["added"] + counts["removed"] == meta["structural"]
    assert meta["total"] == meta["structural"] + meal["changed"] + meal["added"] + meal["removed"]
    # 「每天两项」收的是监测任务，应体现为删除而非改动
    assert meta["structural"] > 0
