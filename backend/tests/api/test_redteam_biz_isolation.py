"""红队修复 4：越权隔离、计划状态机、可穿戴门禁、输入上限与反馈校验。

每条用例对应一项红队漏洞，验证修复后的拒绝路径与正常路径都成立。
"""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.timeutil import business_today
from app.db.models import (
    HealthMetricRecord,
    HealthPlanVersion,
    PlanAdjustmentRecord,
    PlanTask,
    User,
    WearableDevice,
)
from app.schemas.admin import ModelIn
from app.schemas.health import LoginIn, MedicalHistoryIn, ProfilePatch
from app.schemas.plan import PlanGenerateIn
from app.schemas.tracking import MetricIn
from app.services import tracking_service, wearable_service
from tests.helpers import activate_plan, reach_plan_review, register_another, today_task_id


async def _user_id(session, username: str) -> UUID:
    await session.commit()
    session.expire_all()
    return await session.scalar(select(User.id).where(User.username == username))


def _reading(**overrides):
    payload = {
        "external_id": "redteam-band",
        "device_name": "RedTeam Band",
        "device_model": "RT-1",
        "metric_code": "weight_kg",
        "value": 68.4,
        "unit": "kg",
        "measured_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
    }
    payload.update(overrides)
    return payload


async def _ingest(client, headers, **overrides):
    return await client.post(
        "/api/v1/wearables/bluetooth/ingest",
        headers=headers,
        json=_reading(**overrides),
    )


async def test_taste_feedback_cross_user_and_missing_both_404(client, auth) -> None:
    plan = await activate_plan(client, auth)
    today = business_today().isoformat()
    detail = (await client.get(f"/api/v1/plans/{plan['id']}", headers=auth)).json()["data"]
    meal = next(
        task for task in detail["tasks"] if task["category"] == "meal" and task["scheduled_date"] == today
    )
    other = await register_another(client)

    cross = await client.post(
        f"/api/v1/tasks/{meal['id']}/taste-feedback",
        headers=other,
        json={"verdict": "salty"},
    )
    assert cross.status_code == 404
    missing = await client.post(
        "/api/v1/tasks/00000000-0000-0000-0000-000000000000/taste-feedback",
        headers=auth,
        json={"verdict": "salty"},
    )
    assert missing.status_code == 404


async def test_manual_metric_cannot_claim_wearable_or_verified(client, auth, session) -> None:
    now = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    rejected = await client.post(
        "/api/v1/tracking/metrics",
        headers=auth,
        json={
            "metric_code": "weight_kg",
            "value": 70,
            "measured_at": now,
            "context": {"quality_status": "verified", "source_type": "wearable"},
        },
    )
    assert rejected.status_code == 422

    accepted = await client.post(
        "/api/v1/tracking/metrics",
        headers=auth,
        json={
            "metric_code": "weight_kg",
            "value": 70,
            "measured_at": now,
            "context": {
                "quality_status": "valid",
                "source_type": "wearable",
                "provider": "huawei",
                "device_type": "watch",
                "verified_at": "2026-01-01T00:00:00Z",
                "note": "晨起测量",
            },
        },
    )
    assert accepted.status_code == 200, accepted.text

    user_id = await _user_id(session, auth["username"])
    row = await session.scalar(
        select(HealthMetricRecord).where(
            HealthMetricRecord.user_id == user_id,
            HealthMetricRecord.metric_code == "weight_kg",
        )
    )
    assert row is not None
    assert row.source_type == "manual"
    assert row.quality_status == "valid"
    assert row.measurement_context == {"note": "晨起测量"}

    batch_rejected = await client.post(
        "/api/v1/tracking/metrics/batch",
        headers=auth,
        json={
            "measured_at": now,
            "items": [
                {
                    "metric_code": "heart_rate",
                    "value": 72,
                    "context": {"quality_status": "user_confirmed"},
                }
            ],
        },
    )
    assert batch_rejected.status_code == 422

    batch_ok = await client.post(
        "/api/v1/tracking/metrics/batch",
        headers=auth,
        json={
            "measured_at": now,
            "items": [
                {
                    "metric_code": "heart_rate",
                    "value": 72,
                    "context": {"source_type": "wearable", "provider": "huawei", "tag": "manual"},
                }
            ],
        },
    )
    assert batch_ok.status_code == 200, batch_ok.text
    await session.commit()
    session.expire_all()
    heart = await session.scalar(
        select(HealthMetricRecord).where(
            HealthMetricRecord.user_id == user_id,
            HealthMetricRecord.metric_code == "heart_rate",
        )
    )
    assert heart is not None
    assert heart.source_type == "manual"
    assert heart.quality_status == "valid"
    assert heart.measurement_context == {"tag": "manual"}


async def test_feedback_plan_id_must_belong_to_user(client, auth) -> None:
    plan = await activate_plan(client, auth)
    other = await register_another(client)

    cross = await client.post(
        "/api/v1/tracking/feedback",
        headers=other,
        json={"plan_id": plan["id"], "mood_status": "good"},
    )
    assert cross.status_code == 404

    missing = await client.post(
        "/api/v1/tracking/feedback",
        headers=auth,
        json={"plan_id": "00000000-0000-0000-0000-000000000000", "mood_status": "good"},
    )
    assert missing.status_code == 404

    ok = await client.post(
        "/api/v1/tracking/feedback",
        headers=auth,
        json={"plan_id": plan["id"], "mood_status": "good"},
    )
    assert ok.status_code == 200, ok.text


async def test_approve_rejects_cancelled_plan_and_invalid_draft(client, auth, session) -> None:
    confirm = await reach_plan_review(client, auth)
    version_id = confirm["plan_version_id"]
    plan_id = confirm["plan_id"]

    # 写入非法任务：完成标准为空
    await session.commit()
    task = await session.scalar(select(PlanTask).where(PlanTask.plan_version_id == UUID(version_id)))
    assert task is not None
    task.completion_criteria = ""
    await session.commit()

    invalid = await client.post(
        f"/api/v1/plans/{plan_id}/approve",
        headers=auth,
        json={"version_id": version_id},
    )
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "INVALID_PLAN"
    still = (await client.get(f"/api/v1/plans/{plan_id}", headers=auth)).json()["data"]
    assert still["status"] == "pending_review"

    cancel = await client.post(f"/api/v1/plans/{plan_id}/cancel", headers=auth)
    assert cancel.status_code == 200, cancel.text
    blocked = await client.post(
        f"/api/v1/plans/{plan_id}/approve",
        headers=auth,
        json={"version_id": version_id},
    )
    assert blocked.status_code == 409


async def test_cancel_converges_pending_draft_and_adjustment(client, auth, session) -> None:
    plan = await activate_plan(client, auth)
    adjust = await client.post(
        f"/api/v1/plans/{plan['id']}/adjust",
        headers=auth,
        json={"reason": "调整强度"},
    )
    assert adjust.status_code == 200, adjust.text
    version_id = adjust.json()["data"]["version_id"]

    cancel = await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)
    assert cancel.status_code == 200, cancel.text

    await session.commit()
    session.expire_all()
    version = await session.get(HealthPlanVersion, UUID(version_id))
    assert version is not None and version.status == "cancelled"
    record = await session.scalar(
        select(PlanAdjustmentRecord).where(PlanAdjustmentRecord.new_version_id == UUID(version_id))
    )
    assert record is not None
    assert record.approval_status == "rejected"
    assert record.confirmed_at is not None


async def test_task_patch_rejects_history_and_non_editable_plans(client, auth) -> None:
    plan = await activate_plan(client, auth)
    task_id = today_task_id(plan)

    await client.post(f"/api/v1/plans/{plan['id']}/pause", headers=auth)
    paused_reminder = await client.patch(
        f"/api/v1/tasks/{task_id}", headers=auth, json={"reminder_enabled": False}
    )
    assert paused_reminder.status_code == 409
    paused_time = await client.patch(f"/api/v1/tasks/{task_id}", headers=auth, json={"scheduled_time": "08:30"})
    assert paused_time.status_code == 409

    await client.post(f"/api/v1/plans/{plan['id']}/resume", headers=auth)
    await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)
    cancelled_time = await client.patch(
        f"/api/v1/tasks/{task_id}", headers=auth, json={"scheduled_time": "08:30"}
    )
    assert cancelled_time.status_code == 409

    second = await activate_plan(client, auth)
    old_task = today_task_id(second)
    moved = await client.post(
        f"/api/v1/plans/{second['id']}/shift",
        headers=auth,
        json={"start_date": (business_today() + timedelta(days=2)).isoformat()},
    )
    assert moved.status_code == 200, moved.text
    old_version_patch = await client.patch(
        f"/api/v1/tasks/{old_task}", headers=auth, json={"scheduled_time": "09:00"}
    )
    assert old_version_patch.status_code == 409
    assert "旧版本" in old_version_patch.json()["message"]


async def test_shift_requires_active_and_stamps_confirmed_at(client, auth, session) -> None:
    pending = await reach_plan_review(client, auth)
    rejected = await client.post(
        f"/api/v1/plans/{pending['plan_id']}/shift",
        headers=auth,
        json={"start_date": (business_today() + timedelta(days=1)).isoformat()},
    )
    assert rejected.status_code == 409

    plan = await activate_plan(client, auth)
    ok = await client.post(
        f"/api/v1/plans/{plan['id']}/shift",
        headers=auth,
        json={"start_date": (business_today() + timedelta(days=2)).isoformat(), "reason": "出差推迟"},
    )
    assert ok.status_code == 200, ok.text
    await session.commit()
    session.expire_all()
    record = await session.scalar(
        select(PlanAdjustmentRecord)
        .where(
            PlanAdjustmentRecord.plan_id == UUID(plan["id"]),
            PlanAdjustmentRecord.adjustment_reason == "出差推迟",
        )
        .order_by(PlanAdjustmentRecord.created_at.desc())
    )
    assert record is not None
    assert record.approval_status == "approved"
    assert record.confirmed_at is not None


async def test_replace_day_meals_guards_status_and_bad_date(client, auth) -> None:
    plan = await activate_plan(client, auth)
    today = business_today().isoformat()

    bad_date = await client.patch(
        f"/api/v1/plans/{plan['id']}/days/2026-13-99/meals",
        headers=auth,
        json={"note": "改一下"},
    )
    assert bad_date.status_code == 422
    assert bad_date.json()["code"] == "INVALID_HEALTH_DATA"

    await client.post(f"/api/v1/plans/{plan['id']}/cancel", headers=auth)
    cancelled = await client.patch(
        f"/api/v1/plans/{plan['id']}/days/{today}/meals",
        headers=auth,
        json={"note": "改一下"},
    )
    assert cancelled.status_code == 409


async def test_wearable_confirmed_value_change_requires_reconfirm(client, auth, session) -> None:
    stamp = (datetime.now(UTC) - timedelta(hours=2)).replace(microsecond=0).isoformat()
    first = await _ingest(client, auth, measured_at=stamp, value=68.4)
    assert first.status_code == 200, first.text

    user_id = await _user_id(session, auth["username"])
    metric = await session.scalar(
        select(HealthMetricRecord).where(HealthMetricRecord.user_id == user_id)
    )
    assert metric is not None
    metric_id = metric.id
    confirm = await client.post(f"/api/v1/wearables/pending/{metric_id}/confirm", headers=auth)
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["data"]["quality_status"] == "user_confirmed"

    second = await _ingest(client, auth, measured_at=stamp, value=70.0)
    assert second.status_code == 200, second.text

    await session.commit()
    session.expire_all()
    refreshed = await session.get(HealthMetricRecord, metric_id)
    assert refreshed is not None
    assert float(refreshed.value) == pytest.approx(70.0)
    assert refreshed.quality_status == "pending"
    assert refreshed.verified_by_user_id is None
    assert refreshed.verified_at is None


async def test_wearable_provider_isolation_same_timestamp(client, auth, session) -> None:
    user_id = await _user_id(session, auth["username"])
    stamp = (datetime.now(UTC) - timedelta(minutes=30)).replace(microsecond=0)
    await wearable_service._upsert_metric(
        session, user_id, "heart_rate", 70, "bpm", stamp, "huawei", "huawei-watch"
    )
    await session.commit()
    await wearable_service._upsert_metric(
        session, user_id, "heart_rate", 72, "bpm", stamp, "bluetooth", "band"
    )
    await session.commit()

    rows = list(
        await session.scalars(
            select(HealthMetricRecord).where(
                HealthMetricRecord.user_id == user_id,
                HealthMetricRecord.metric_code == "heart_rate",
            )
        )
    )
    assert len(rows) == 2
    providers = {(row.measurement_context or {}).get("provider") for row in rows}
    assert providers == {"huawei", "bluetooth"}


async def test_bluetooth_metric_whitelist_and_pending_window(client, auth, session) -> None:
    unsupported = await _ingest(
        client,
        auth,
        metric_code="steps",
        value=5000,
        unit="步",
    )
    assert unsupported.status_code == 422

    old_stamp = (datetime.now(UTC) - timedelta(days=40)).isoformat()
    old = await _ingest(client, auth, measured_at=old_stamp, value=67.0)
    assert old.status_code == 200, old.text

    default_list = await client.get("/api/v1/wearables/pending", headers=auth)
    assert default_list.status_code == 200
    assert default_list.json()["data"] == []

    wide_list = await client.get("/api/v1/wearables/pending?days=90", headers=auth)
    assert wide_list.status_code == 200
    assert len(wide_list.json()["data"]) == 1

    device = await session.scalar(
        select(WearableDevice).where(WearableDevice.user_id == await _user_id(session, auth["username"]))
    )
    assert device is not None
    assert "steps" not in (device.capibility or [])


async def test_unconfirmed_wearable_excluded_from_trends_and_latest(client, auth, session) -> None:
    user_id = await _user_id(session, auth["username"])
    ingest = await _ingest(client, auth, value=68.4)
    assert ingest.status_code == 200, ingest.text

    empty = await client.get("/api/v1/tracking/trends?codes=weight_kg&days=30", headers=auth)
    assert empty.status_code == 200
    assert empty.json()["data"] == []
    await session.commit()
    session.expire_all()
    assert "weight_kg" not in await tracking_service.latest_metric_map(session, user_id)

    metric = await session.scalar(
        select(HealthMetricRecord).where(
            HealthMetricRecord.user_id == user_id,
            HealthMetricRecord.metric_code == "weight_kg",
        )
    )
    assert metric is not None
    confirm = await client.post(f"/api/v1/wearables/pending/{metric.id}/confirm", headers=auth)
    assert confirm.status_code == 200, confirm.text

    shown = await client.get("/api/v1/tracking/trends?codes=weight_kg&days=30", headers=auth)
    assert shown.status_code == 200
    data = shown.json()["data"]
    assert len(data) == 1
    assert data[0]["latest"] == pytest.approx(68.4)
    await session.commit()
    session.expire_all()
    latest = await tracking_service.latest_metric_map(session, user_id)
    assert latest["weight_kg"] == pytest.approx(68.4)


async def test_huawei_callback_error_description_is_sanitized(client) -> None:
    evil = "denied\r\nfake\t\x1b[31m" + "A" * 300
    response = await client.get(
        "/api/v1/wearables/huawei/callback",
        params={"error": "access_denied", "error_description": evil},
        follow_redirects=False,
    )
    assert response.status_code in (302, 307)
    location = response.headers["location"]
    assert "wearable=error" in location
    assert "\r" not in location and "\n" not in location and "\x1b" not in location
    message = parse_qs(urlparse(location).query)["message"][0]
    assert "\r" not in message and "\n" not in message and "\t" not in message and "\x1b" not in message
    assert len(message) == 200


def test_schema_field_limits() -> None:
    with pytest.raises(ValidationError):
        LoginIn(username="u" * 65, password="p" * 8)
    with pytest.raises(ValidationError):
        LoginIn(username="user", password="p" * 129)
    with pytest.raises(ValidationError):
        ProfilePatch(occupation="o" * 65)
    with pytest.raises(ValidationError):
        MedicalHistoryIn(history_type="personal", condition_code="chd", description="d" * 2001)
    with pytest.raises(ValidationError):
        PlanGenerateIn(goal="g" * 201)
    with pytest.raises(ValidationError):
        ModelIn(id="m" * 65, model="demo")

    now = datetime.now(UTC)
    with pytest.raises(ValidationError):
        MetricIn(metric_code="weight_kg", value=70, measured_at=now, context={"blob": "x" * 9000})
    with pytest.raises(ValidationError):
        MetricIn(
            metric_code="weight_kg",
            value=70,
            measured_at=now,
            context={f"k{index}": 1 for index in range(17)},
        )
    with pytest.raises(ValidationError):
        ProfilePatch(lifestyle={"blob": "x" * 9000})
    with pytest.raises(ValidationError):
        ProfilePatch(lifestyle={f"k{index}": 1 for index in range(17)})

    assert LoginIn(username="u" * 64, password="p" * 128).username
    assert ProfilePatch(occupation="o" * 64).occupation == "o" * 64
