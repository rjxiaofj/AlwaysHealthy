"""多意图识别、多标签 L2、调度引擎、只读不打断旧草稿与复合计划调整回归测试。"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID

import pytest

from app.agents import plan_adjust, supervisor
from app.agents.intent_classifier import LocalIntentClassifier
from app.db.models import WorkflowRun
from tests.helpers import (
    ASSESS_TEXT,
    collect_events,
    patch_profile,
    reach_plan_review,
    start_assessment,
)


async def _create_conversation(client, auth) -> str:
    resp = await client.post("/api/v1/conversations", headers=auth, json={})
    return resp.json()["data"]["id"]


class _MultiDummyLLM:
    def __init__(self, reply: str, ready: bool = True) -> None:
        self.reply = reply
        self.ready = ready
        self.calls: list[tuple[str, str, str | None]] = []

    async def complete(self, system: str, user: str, temperature: float = 0.3, agent: str | None = None) -> str:
        self.calls.append((system, user, agent))
        return self.reply


@pytest.mark.asyncio
async def test_l2_multilabel_ovr_detects_multi_and_abstains():
    pytest.importorskip("sklearn")
    import numpy as np

    vocab = [
        "计划", "方案", "减脂", "增肌", "调整", "菜单", "太咸", "加辣", "健身",
        "评估", "血压", "血糖", "体检", "打卡", "任务", "执行", "完成",
        "报告", "历史", "上次", "过敏", "档案", "胃炎", "胆结石", "病史",
        "你好", "谢谢", "再见", "好的", "在吗",
    ]

    def fake_encoder(texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            vec = np.zeros(len(vocab) + 1, dtype=float)
            for idx, w in enumerate(vocab):
                if w in t:
                    vec[idx] = 1.0
            if np.linalg.norm(vec) == 0:
                vec[-1] = 1.0
            out.append(vec.tolist())
        return out

    clf = LocalIntentClassifier(encoder=fake_encoder)
    # 同时包含打卡任务和历史评估报告：多标签召回两个候选，单意图短路弃权
    pred = await clf.predict(
        "查一下今天打卡任务完成情况，顺便看看上次历史评估报告",
        min_similarity=0.4,
        threshold=0.5,
        multi_threshold=0.25,
    )
    assert pred is not None
    assert pred.intent is None
    assert "tracking" in pred.intents and "report" in pred.intents


@pytest.mark.asyncio
async def test_l2_multilabel_pure_fallback_detects_multi_and_abstains():
    """不依赖 sklearn：验证纯标准库多标签独立 sigmoid 头在单意图短路、多意图召回并弃权。"""
    import math

    vocab = [
        "计划", "方案", "减脂", "增肌", "调整", "菜单", "太咸", "加辣", "健身",
        "评估", "血压", "血糖", "体检", "打卡", "任务", "执行", "完成",
        "报告", "历史", "上次", "过敏", "档案", "胃炎", "胆结石", "病史",
        "你好", "谢谢", "再见", "好的", "在吗",
    ]

    def fake_encoder(texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            vec = [1.0 if w in t else 0.0 for w in vocab] + [0.0]
            norm = math.sqrt(sum(v * v for v in vec))
            if norm == 0:
                vec[-1] = 1.0
            out.append(vec)
        return out

    clf = LocalIntentClassifier(encoder=fake_encoder)
    single = await clf.predict("查一下我本周打卡任务完成情况", min_similarity=0.5, threshold=0.5)
    assert single is not None
    assert single.intent == "tracking"
    assert single.intents == ("tracking",)

    multi = await clf.predict(
        "查一下今天打卡任务完成情况，顺便看看上次历史评估报告",
        min_similarity=0.4,
        threshold=0.5,
        multi_threshold=0.35,
    )
    assert multi is not None
    assert multi.intent is None
    assert "tracking" in multi.intents and "report" in multi.intents


@pytest.mark.asyncio
async def test_l3_multi_intent_decomposition_and_no_task_cap():
    # 5 个不同意图混说，不设硬性条数上限，全部拆出并按 Stage 1 -> Stage 2 -> Stage 3 排序
    llm = _MultiDummyLLM(
        '{"tasks":['
        '{"intent":"plan_create","sub_query":"帮我做个7天减脂计划","duration_days":7,"goal":"减脂"},'
        '{"intent":"consult","sub_query":"我感冒了怎么办","duration_days":null,"goal":""},'
        '{"intent":"tracking","sub_query":"看看今天打卡","duration_days":null,"goal":""},'
        '{"intent":"report","sub_query":"看看上次报告","duration_days":null,"goal":""},'
        '{"intent":"profile_update","sub_query":"我对花生过敏","duration_days":null,"goal":""}'
        "]}"
    )
    raw = "我对花生过敏，我感冒了，顺便看看今天打卡和上次报告，再帮我做个7天减脂计划"
    res = await supervisor.classify_intent(raw, llm=llm, local_classifier=None)
    assert len(res.tasks) == 5

    plan = supervisor.build_execution_plan(
        res.tasks,
        raw_text=raw,
        has_assessment=True,
        active_plan_id="",
    )
    stages = [item["stage"] for item in plan]
    assert stages == [
        "profile_maintenance",
        "report_query",
        "health_tracking",
        "consult",
        "plan_create",
    ]
    assert plan[-1]["duration_days"] == 7
    assert plan[-1]["goal"] == "减脂"


@pytest.mark.asyncio
async def test_vitals_plus_plan_merges_into_assessment():
    raw = "我血压150/95，帮我生成7天减脂计划"
    l1 = supervisor.detect_l1(raw)
    assert l1.multi_intent is True
    assert l1.intent is None

    res = await supervisor.classify_intent(raw, llm=None, local_classifier=None)
    plan = supervisor.build_execution_plan(
        res.tasks,
        raw_text=raw,
        has_assessment=True,
        active_plan_id="plan-123",
    )
    assert len(plan) == 1
    assert plan[0]["stage"] == "health_assessment"
    assert plan[0]["duration_days"] == 7
    assert plan[0]["goal"] == "减脂"


def test_plan_adjust_multi_action_cancel_and_meal():
    today = date.today()
    tasks = [
        {
            "id": "ex-1",
            "title": "快走30分钟",
            "category": "exercise",
            "scheduled_date": today,
            "scheduled_time": "19:00",
            "frequency": "daily",
        },
        {
            "id": "ex-2",
            "title": "快走30分钟",
            "category": "exercise",
            "scheduled_date": today + timedelta(days=1),
            "scheduled_time": "19:00",
            "frequency": "daily",
        },
    ]
    actions = plan_adjust.fallback_adjustments("今天不想运动了，顺便把晚饭换清淡点", tasks)
    action_names = [a["action"] for a in actions]
    assert "remove" in action_names
    assert "meal_taste" in action_names

    remove_act = next(a for a in actions if a["action"] == "remove")
    assert remove_act["scope"] == "today"
    updated, _changed, removed = plan_adjust.apply_adjustment(tasks, remove_act, today, 7)
    # 只取消今天，明天的运动保留
    assert len(updated) == 1
    assert updated[0]["scheduled_date"] == today + timedelta(days=1)
    assert removed and removed[0]["title"] == "快走30分钟"


async def test_multi_intent_read_batch_tracking_and_report(client, auth) -> None:
    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "今天打卡怎么样，顺便看看历史报告"},
    )
    tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    assert "计划" in tokens
    assert "评估记录" in tokens


async def test_multi_intent_allergy_persisted_before_plan_draft(client, auth) -> None:
    # 先完成一次评估（有评估、无生效计划）
    plan_confirm = await reach_plan_review(client, auth)
    # 拒绝该计划草稿，回到「有评估无生效计划」状态
    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "plan", "decision": "reject"},
    )

    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "我对花生过敏，帮我做个7天计划"},
    )
    tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    confirms = [data for name, data in events if name == "confirmation_required"]
    assert "已记录过敏源：花生" in tokens
    assert confirms and confirms[0]["approval_type"] == "plan_draft"

    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    allergy_codes = [
        item["condition_code"]
        for item in profile.get("medical_histories") or []
        if item.get("history_type") == "allergy"
    ]
    assert "花生" in allergy_codes


async def test_multi_intent_history_confirm_then_continues_to_plan_draft(client, auth) -> None:
    # 先造出「有评估、无生效计划」状态
    plan_confirm = await reach_plan_review(client, auth)
    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "plan", "decision": "reject"},
    )

    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "我得了肾结石，帮我做个7天计划"},
    )
    confirms = [data for name, data in events if name == "confirmation_required"]
    assert confirms and confirms[0]["approval_type"] == "history"
    history_run_id = confirms[0]["run_id"]
    items = confirms[0]["summary"]["items"]
    assert any(item["condition_code"] == "kidney_stone" for item in items)

    # 确认病史后，同一 run 自动继续走到 plan_draft 确认卡
    resumed = await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{history_run_id}/resume/stream",
        auth,
        {
            "approval_type": "history",
            "decision": "approve",
            "history_choices": [{"id": items[0]["id"], "choice": "normalized"}],
        },
    )
    next_confirms = [data for name, data in resumed if name == "confirmation_required"]
    assert next_confirms and next_confirms[0]["approval_type"] == "plan_draft"


async def test_readonly_question_does_not_cancel_pending_confirmation(client, auth, session) -> None:
    await patch_profile(client, auth)
    confirm = await start_assessment(client, auth)
    waiting_run = await session.get(WorkflowRun, UUID(confirm["run_id"]))
    assert waiting_run is not None and waiting_run.status == "waiting_user"

    # 在确认卡挂起期间发纯只读查询：不应取消旧 run，也不应覆盖断点
    ro_events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{waiting_run.conversation_id}/messages/stream",
        auth,
        {"content": "帮我看看上次报告"},
    )
    assert any(name == "run_completed" for name, _ in ro_events)

    await session.refresh(waiting_run)
    assert waiting_run.status == "waiting_user"

    # 原确认卡依然可以正常恢复并走到计划确认
    resumed = await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{confirm['run_id']}/resume/stream",
        auth,
        {"approval_type": "profile", "decision": "approve"},
    )
    assert any(name == "confirmation_required" for name, _ in resumed)


async def test_emergency_still_overrides_multi_intent(client, auth) -> None:
    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "我胸痛，顺便帮我看看上次报告"},
    )
    tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    assert "120" in tokens or "急诊" in tokens
    assert not any(name == "confirmation_required" for name, _ in events)


async def test_capability_small_talk_preserved_in_multi_intent(client, auth) -> None:
    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "你好，你能做什么，顺便看看报告"},
    )
    tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    # 既保留了助手能力介绍，又查了报告
    assert "评估" in tokens and ("计划" in tokens or "打卡" in tokens)
    assert "评估记录" in tokens


async def test_history_report_and_plan_adjust_all_execute_after_resume(client, auth) -> None:
    # 先建立一份生效中的 14 天计划
    plan_confirm = await reach_plan_review(client, auth)
    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {
            "approval_type": "plan",
            "decision": "approve",
            "business_id": plan_confirm["plan_id"],
            "version_id": plan_confirm["plan_version_id"],
        },
    )

    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "我最近得了胆结石，帮我把计划改成7天，再把报告调出来"},
    )
    confirms = [data for name, data in events if name == "confirmation_required"]
    first_tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    # 报告查询在病史确认卡之前先执行输出，不让只读结果卡在确认卡后面
    assert "最近一次健康评估" in first_tokens
    assert confirms and confirms[0]["approval_type"] == "history"
    items = confirms[0]["summary"]["items"]
    assert any(item["condition_code"] == "gallstone" for item in items)

    # 病史确认后，继续执行 plan_adjust 并弹出 7 天计划确认卡
    resumed = await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{confirms[0]['run_id']}/resume/stream",
        auth,
        {
            "approval_type": "history",
            "decision": "approve",
            "history_choices": [{"id": items[0]["id"], "choice": "normalized"}],
        },
    )
    next_confirms = [data for name, data in resumed if name == "confirmation_required"]
    assert next_confirms and next_confirms[0]["approval_type"] == "plan"
    assert next_confirms[0]["summary"]["duration_days"] == 7


async def test_pause_plan_plus_light_dinner_pauses_and_keeps_duration(client, auth) -> None:
    assert supervisor.has_explicit_duration("我要出差一周，帮我暂停计划，并把晚饭改成清淡") is False

    # 建立生效中的 14 天计划
    plan_confirm = await reach_plan_review(client, auth)
    plan_id = plan_confirm["plan_id"]
    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{plan_confirm['run_id']}/resume/stream",
        auth,
        {
            "approval_type": "plan",
            "decision": "approve",
            "business_id": plan_id,
            "version_id": plan_confirm["plan_version_id"],
        },
    )

    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "我要出差一周，帮我暂停计划，并把晚饭改成清淡"},
    )
    tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    confirms = [data for name, data in events if name == "confirmation_required"]
    assert "已为你暂停" in tokens
    assert confirms and confirms[0]["approval_type"] == "plan"
    # 「出差一周」不能误把原 14 天计划改成 7 天
    assert confirms[0]["summary"]["duration_days"] == 14

    detail = (await client.get(f"/api/v1/plans/{plan_id}", headers=auth)).json()["data"]
    assert detail["status"] == "paused"


@pytest.mark.asyncio
async def test_l3_omitted_tracking_is_supplemented_and_negated_is_not():
    # 模拟 L3 在 3 意图里漏拆了 tracking：确定性补漏应自动补回 tracking
    llm_miss = _MultiDummyLLM(
        '{"tasks":['
        '{"intent":"report","sub_query":"把上次报告发我","duration_days":null,"goal":""},'
        '{"intent":"consult","sub_query":"我头痛该看什么科","duration_days":null,"goal":""}'
        "]}"
    )
    res = await supervisor.classify_intent(
        "把上次报告发我，今天任务是什么，我头痛该看什么科",
        llm=llm_miss,
        local_classifier=None,
    )
    intents = {t.intent for t in res.tasks}
    assert intents == {"report", "tracking", "consult"}

    # 带否定词「先别管打卡」时，绝不补回 tracking
    res_neg = await supervisor.classify_intent(
        "今天先别管打卡，上次报告怎么样，感冒了能运动吗",
        llm=llm_miss,
        local_classifier=None,
    )
    assert "tracking" not in {t.intent for t in res_neg.tasks}


async def test_read_batch_three_way_report_tracking_consult(client, auth) -> None:
    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "把上次报告发我，今天任务是什么，我头痛该看什么科"},
    )
    tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    # 三个只读任务（报告、今日任务/打卡、头痛咨询）全部出现在合并回复中
    assert "评估记录" in tokens
    assert "计划" in tokens
    assert len(tokens) > 80


def test_clause_level_history_extract_separates_statement_and_consult():
    from app.agents import data_collector

    # 「讲讲/说说/介绍/科普 + 病名」一律不抽成病史
    for text in (
        "再给我讲讲高血压",
        "不用看今天任务，帮我查报告，再给我讲讲高血压",
        "说说糖尿病的危害",
        "介绍一下脂肪肝",
        "科普一下痛风的注意事项",
    ):
        res = data_collector.extract_histories(text)
        assert res["add"] == [] and res["remove"] == [], f"unexpected history for {text}: {res}"

    # 混合句：前句陈述家族史正常抽，后句科普咨询跳过
    mixed = data_collector.extract_histories("我爸有高血压，另外说说糖尿病的危害")
    assert [(i["history_type"], i["condition_code"]) for i in mixed["add"]] == [("family", "hypertension")]


@pytest.mark.asyncio
async def test_l3_consult_clause_never_overridden_by_history_supplement():
    # 即便用户用了词典未收录的新科普措辞，只要 L3 归为 consult，补漏层不得反杀成 profile_update
    llm = _MultiDummyLLM(
        '{"tasks":['
        '{"intent":"report","sub_query":"帮我查报告","duration_days":null,"goal":""},'
        '{"intent":"consult","sub_query":"帮我展开梳理一下痛风","duration_days":null,"goal":""}'
        "]}"
    )
    res = await supervisor.classify_intent(
        "帮我查报告，帮我展开梳理一下痛风",
        llm=llm,
        local_classifier=None,
    )
    intents = [t.intent for t in res.tasks]
    assert "profile_update" not in intents
    assert set(intents) == {"report", "consult"}


async def test_consult_disease_explanation_never_triggers_history_card(client, auth) -> None:
    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "不用看今天任务，帮我查报告，再给我讲讲高血压"},
    )
    confirms = [data for name, data in events if name == "confirmation_required"]
    tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    assert confirms == []
    assert "评估记录" in tokens
    assert any(word in tokens for word in ("高血压", "血压", "参考要点", "健康科普摘要"))


async def test_casual_family_history_with_consult_gives_soft_reminder_no_card(client, auth) -> None:
    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "我爸有高血压，另外说说糖尿病的危害"},
    )
    confirms = [data for name, data in events if name == "confirmation_required"]
    tokens = "".join(data.get("content", "") for name, data in events if name == "token")
    # 方案 A：顺口提到家族史时不弹阻塞确认卡，完整回答糖尿病危害并在末尾附温和中文提醒
    assert confirms == []
    assert "顺便提醒" in tokens and "高血压" in tokens and "家族史" in tokens
    assert "糖尿病" in tokens or "血糖" in tokens or "资料" in tokens


async def test_explicit_family_history_card_uses_chinese_display_name(client, auth) -> None:
    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "我爸有高血压，帮我记进家族史"},
    )
    confirms = [data for name, data in events if name == "confirmation_required"]
    assert confirms and confirms[0]["approval_type"] == "history"
    items = confirms[0]["summary"]["items"]
    assert items and items[0]["condition_code"] == "hypertension"
    assert items[0]["display_name"] == "高血压"
    assert items[0]["history_type"] == "family"


async def test_postfix_family_phrase_and_card_type_override(client, auth) -> None:
    # 1. 后置家族史句式：「帮我把高血压记进家族史」不能吞掉「记进家族史」，且必须归为 family
    conv_id = await _create_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_id}/messages/stream",
        auth,
        {"content": "帮我把高血压记进家族史"},
    )
    confirms = [data for name, data in events if name == "confirmation_required"]
    assert confirms and confirms[0]["approval_type"] == "history"
    items = confirms[0]["summary"]["items"]
    assert len(items) == 1
    assert items[0]["history_type"] == "family"
    assert items[0]["condition_code"] == "hypertension"
    assert items[0]["display_name"] == "高血压"
    assert items[0]["condition_label"] == ""

    # 2. 用户在确认卡上手动把本人/家族切换后再提交，后端按用户纠正后的归类落库
    await collect_events(
        client,
        "POST",
        f"/api/v1/runs/{confirms[0]['run_id']}/resume/stream",
        auth,
        {
            "approval_type": "history",
            "decision": "approve",
            "history_choices": [
                {"id": items[0]["id"], "choice": "verbatim", "history_type": "personal"}
            ],
        },
    )
    profile = (await client.get("/api/v1/profiles/me", headers=auth)).json()["data"]
    assert any(
        h["condition_code"] == "hypertension" and h["history_type"] == "personal"
        for h in (profile.get("medical_histories") or [])
    )
