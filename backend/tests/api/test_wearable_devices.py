"""设备台账的接口用例。

四类来源都进 `wearable_devices`，但只有云侧厂商会有 `wearable_bindings` 里的令牌。
这里验证的是台账本身：同一台蓝牙设备重复回传要归到同一行、能力标签要合并上去、
删设备不碰已同步的读数、跨用户删别人的设备要被挡。
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.db.models import HealthMetricRecord, User, WearableDevice, WearableBinding


async def _user_id(session, username: str):
    return await session.scalar(select(User.id).where(User.username == username))


def _reading(**overrides):
    payload = {
        "external_id": "gap-1",
        "device_name": "Mi Body Composition Scale 2",
        "device_model": "XMTZC05HM",
        "metric_code": "weight_kg",
        "value": 68.4,
        "unit": "kg",
        "measured_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
    }
    payload.update(overrides)
    return payload


async def test_ingest_creates_bluetooth_device_row(client, auth, session) -> None:
    response = await client.post("/api/v1/wearables/bluetooth/ingest", headers=auth, json=_reading())
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["written"] == 1
    assert data["updated"] == 0

    user_id = await _user_id(session, auth["username"])
    device = await session.scalar(select(WearableDevice).where(WearableDevice.user_id == user_id))
    assert device is not None
    assert device.provider == "bluetooth"
    assert device.external_id == "gap-1"
    assert device.status == "connected"
    assert device.capibility == ["weight_kg"]

    # 蓝牙设备没有令牌，不该在 wearable_bindings 里冒出一行
    binding = await session.scalar(select(WearableBinding).where(WearableBinding.user_id == user_id))
    assert binding is None


async def test_ingest_same_device_reuses_row_and_merges_capability(client, auth, session) -> None:
    await client.post("/api/v1/wearables/bluetooth/ingest", headers=auth, json=_reading())
    response = await client.post(
        "/api/v1/wearables/bluetooth/ingest",
        headers=auth,
        json=_reading(
            metric_code="heart_rate",
            value=72,
            unit="bpm",
            measured_at=(datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
        ),
    )
    assert response.status_code == 200

    user_id = await _user_id(session, auth["username"])
    rows = list(await session.scalars(select(WearableDevice).where(WearableDevice.user_id == user_id)))
    assert len(rows) == 1, "同一台设备重复回传不该多出一行台账"
    assert sorted(rows[0].capibility) == ["heart_rate", "weight_kg"]


async def test_ingest_same_minute_overwrites_instead_of_duplicating(client, auth, session) -> None:
    measured_at = (datetime.now(UTC) - timedelta(hours=2)).replace(microsecond=0).isoformat()
    first = await client.post(
        "/api/v1/wearables/bluetooth/ingest",
        headers=auth,
        json=_reading(measured_at=measured_at, value=68.4),
    )
    second = await client.post(
        "/api/v1/wearables/bluetooth/ingest",
        headers=auth,
        json=_reading(measured_at=measured_at, value=68.9),
    )
    assert first.json()["data"]["written"] == 1
    assert second.json()["data"]["written"] == 0
    assert second.json()["data"]["updated"] == 1

    user_id = await _user_id(session, auth["username"])
    rows = list(
        await session.scalars(
            select(HealthMetricRecord).where(
                HealthMetricRecord.user_id == user_id,
                HealthMetricRecord.metric_code == "weight_kg",
            )
        )
    )
    assert len(rows) == 1
    assert float(rows[0].value) == pytest.approx(68.9)


async def test_ingest_rejects_unknown_metric(client, auth) -> None:
    response = await client.post(
        "/api/v1/wearables/bluetooth/ingest", headers=auth, json=_reading(metric_code="mood_score")
    )
    assert response.status_code == 422


async def test_ingest_rejects_out_of_range_value(client, auth) -> None:
    # 体重上限由 METRIC_DEFS 定，500kg 过不去
    response = await client.post(
        "/api/v1/wearables/bluetooth/ingest", headers=auth, json=_reading(value=500)
    )
    assert response.status_code == 422


async def test_list_devices_only_returns_own(client, auth, session) -> None:
    await client.post("/api/v1/wearables/bluetooth/ingest", headers=auth, json=_reading())

    response = await client.get("/api/v1/wearables/devices", headers=auth)
    assert response.status_code == 200
    items = response.json()["data"]
    assert len(items) == 1
    assert items[0]["provider"] == "bluetooth"
    assert items[0]["capibility"] == ["weight_kg"]


async def test_list_devices_is_empty_for_new_user(client, auth) -> None:
    response = await client.get("/api/v1/wearables/devices", headers=auth)
    assert response.json()["data"] == []


async def test_delete_device_keeps_synced_readings(client, auth, session) -> None:
    user_id = await _user_id(session, auth["username"])
    await client.post("/api/v1/wearables/bluetooth/ingest", headers=auth, json=_reading())

    device = await session.scalar(select(WearableDevice).where(WearableDevice.user_id == user_id))
    response = await client.delete(f"/api/v1/wearables/devices/{device.id}", headers=auth)
    assert response.status_code == 200

    remaining = await session.scalar(select(WearableDevice).where(WearableDevice.user_id == user_id))
    assert remaining is None
    # 台账删了，已同步的读数还在，否则趋势图会凭空少一段
    metric = await session.scalar(
        select(HealthMetricRecord).where(HealthMetricRecord.user_id == user_id)
    )
    assert metric is not None


async def test_delete_device_rejects_other_users_device(client, auth, session) -> None:
    await client.post("/api/v1/wearables/bluetooth/ingest", headers=auth, json=_reading())
    user_id = await _user_id(session, auth["username"])
    device = await session.scalar(select(WearableDevice).where(WearableDevice.user_id == user_id))

    # 换一个用户去删：不该成功
    from tests.helpers import register_user

    other = await register_user(client, f"u{user_id.hex[:8]}")
    other_headers = {"Authorization": f"Bearer {other.json()['data']['access_token']}"}
    response = await client.delete(f"/api/v1/wearables/devices/{device.id}", headers=other_headers)
    assert response.status_code == 404

    still_there = await session.scalar(select(WearableDevice).where(WearableDevice.id == device.id))
    assert still_there is not None


async def test_delete_unknown_device_is_404(client, auth) -> None:
    response = await client.delete(
        "/api/v1/wearables/devices/00000000-0000-0000-0000-000000000000", headers=auth
    )
    assert response.status_code == 404