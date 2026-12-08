"""设备读数确认流转的接口用例。

口径是「设备读到的值默认不算数」：一律 pending，用户逐日在趋势页点确认才转
user_confirmed 并进评估快照。这里验证四件事——pending 不进快照、确认后进快照、
重复确认不改写确认时刻、别人的读数确认不了。
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.models import HealthMetricRecord, User
from app.repositories import health as health_repo


async def _user_id(session, username: str) -> UUID:
    return await session.scalar(select(User.id).where(User.username == username))


def _reading(**overrides):
    payload = {
        "external_id": "band-1",
        "device_name": "Polar H10",
        "device_model": "H10",
        "metric_code": "weight_kg",
        "value": 68.4,
        "unit": "kg",
        "measured_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
    }
    payload.update(overrides)
    return payload


async def _ingest(client, auth, **overrides) -> dict:
    response = await client.post("/api/v1/wearables/bluetooth/ingest", headers=auth, json=_reading(**overrides))
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _metric_of(session, user_id: UUID) -> HealthMetricRecord:
    return await session.scalar(
        select(HealthMetricRecord).where(
            HealthMetricRecord.user_id == user_id,
            HealthMetricRecord.source_type == "wearable",
        )
    )


async def test_pending_list_shows_unconfirmed_reading(client, auth, session) -> None:
    await _ingest(client, auth)

    response = await client.get("/api/v1/wearables/pending", headers=auth)
    assert response.status_code == 200
    items = response.json()["data"]
    assert len(items) == 1
    row = items[0]
    assert row["metric_code"] == "weight_kg"
    assert row["label"] == "体重"
    assert row["unit"] == "kg"
    assert row["provider"] == "bluetooth"


async def test_pending_reading_does_not_enter_assessment_snapshot(client, auth, session) -> None:
    await _ingest(client, auth)
    user_id = await _user_id(session, auth["username"])
    metric = await _metric_of(session, user_id)

    # 未确认：快照里取不到这条体重（心率本身不在 SNAPSHOT_METRICS 里）
    snapshot = await health_repo.latest_metrics(session, user_id, ("weight_kg",))
    assert "weight_kg" not in snapshot

    # 确认后：能取到
    await client.post(f"/api/v1/wearables/pending/{metric.id}/confirm", headers=auth)
    # session fixture 手里那个对象是确认前加载的，expire_on_commit=False 加上身份映射
    # 会一直返回旧属性；先结束事务再把缓存全部作废，才能读到另一个连接写进去的新状态
    await session.commit()
    session.expire_all()
    snapshot = await health_repo.latest_metrics(session, user_id, ("weight_kg",))
    assert "weight_kg" in snapshot
    assert snapshot["weight_kg"].quality_status == "user_confirmed"


async def test_confirm_stamps_verifier_and_time(client, auth, session) -> None:
    await _ingest(client, auth)
    user_id = await _user_id(session, auth["username"])
    metric = await _metric_of(session, user_id)

    response = await client.post(f"/api/v1/wearables/pending/{metric.id}/confirm", headers=auth)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["quality_status"] == "user_confirmed"
    assert data["verified_at"]

    await session.refresh(metric)
    assert metric.verified_by_user_id == user_id
    assert metric.verified_at is not None


async def test_confirmed_reading_leaves_pending_list(client, auth, session) -> None:
    await _ingest(client, auth)
    user_id = await _user_id(session, auth["username"])
    metric = await _metric_of(session, user_id)

    await client.post(f"/api/v1/wearables/pending/{metric.id}/confirm", headers=auth)
    response = await client.get("/api/v1/wearables/pending", headers=auth)
    assert response.json()["data"] == []


async def test_repeat_confirm_is_idempotent(client, auth, session) -> None:
    await _ingest(client, auth)
    user_id = await _user_id(session, auth["username"])
    metric = await _metric_of(session, user_id)

    first = await client.post(f"/api/v1/wearables/pending/{metric.id}/confirm", headers=auth)
    stamped = first.json()["data"]["verified_at"]

    second = await client.post(f"/api/v1/wearables/pending/{metric.id}/confirm", headers=auth)
    assert second.status_code == 200
    # 连点不该把确认时刻刷掉：那一刻是用户真的看过数据的时间证据。
    # 两次都按 UTC 序列化，直接比字符串即可
    assert second.json()["data"]["verified_at"] == stamped


async def test_confirm_rejects_other_users_reading(client, auth, session) -> None:
    await _ingest(client, auth)
    user_id = await _user_id(session, auth["username"])
    metric = await _metric_of(session, user_id)

    from tests.helpers import register_user

    other = await register_user(client, f"u{user_id.hex[:8]}")
    other_headers = {"Authorization": f"Bearer {other.json()['data']['access_token']}"}
    response = await client.post(f"/api/v1/wearables/pending/{metric.id}/confirm", headers=other_headers)
    assert response.status_code == 404

    await session.refresh(metric)
    assert metric.quality_status == "pending"


async def test_confirm_rejects_unknown_id(client, auth) -> None:
    response = await client.post(
        "/api/v1/wearables/pending/00000000-0000-0000-0000-000000000000/confirm", headers=auth
    )
    assert response.status_code == 404


async def test_confirm_rejects_manual_metric(client, auth, session) -> None:
    # 手动录入的指标不需要确认，拿它来点确认要明确拒绝，而不是默默改状态
    user_id = await _user_id(session, auth["username"])
    manual = HealthMetricRecord(
        user_id=user_id,
        metric_code="steps",
        value=5000,
        unit="步",
        measured_at=datetime.now(UTC) - timedelta(hours=3),
        source_type="manual",
        quality_status="verified",
    )
    session.add(manual)
    await session.commit()

    response = await client.post(f"/api/v1/wearables/pending/{manual.id}/confirm", headers=auth)
    assert response.status_code == 409


async def test_no_batch_confirm_endpoint(client, auth) -> None:
    """刻意不提供「全部确认」：批量放行等于让用户替没看过的数据背书。

    这里钉住路由表里不存在这个端点，防止以后为了省事加回来。
    """
    for path in ("/api/v1/wearables/pending/confirm", "/api/v1/wearables/pending/confirm-all"):
        response = await client.post(path, headers=auth)
        assert response.status_code in (404, 405), f"{path} 不该存在"