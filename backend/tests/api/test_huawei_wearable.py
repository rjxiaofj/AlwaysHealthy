"""华为 Health Kit 绑定与步数同步的接口用例。

真实华为接口不在这里调用：OAuth 换 token 与采样读取都用假客户端替换，
验证的是我们自己的状态机、加密落库、幂等聚合与错误收敛。
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.crypto import decrypt_secret
from app.integrations.huawei_health import HuaweiHealthError, HuaweiToken
from app.services import wearable_service


class FakeHuaweiClient:
    configured = True

    def __init__(self) -> None:
        self.refreshed = False
        self.fetched_days = [
            (datetime.now(UTC).date(), 8200),
            ((datetime.now(UTC) - timedelta(days=1)).date(), 6100),
        ]

    def authorization_url(self, state: str) -> str:
        return f"https://oauth.example/authorize?state={state}"

    async def exchange_code(self, code: str) -> HuaweiToken:
        assert code == "good-code"
        return HuaweiToken(
            access_token="access-plain",
            refresh_token="refresh-plain",
            expires_in=3600,
            refresh_expires_in=86400,
            scope="https://www.huawei.com/healthkit/step.read",
            open_id="openid-1",
        )

    async def refresh(self, refresh_token: str) -> HuaweiToken:
        assert refresh_token == "refresh-plain"
        self.refreshed = True
        return HuaweiToken(
            access_token="access-new",
            refresh_token="refresh-new",
            expires_in=3600,
            refresh_expires_in=86400,
            scope="https://www.huawei.com/healthkit/step.read",
            open_id="openid-1",
        )

    async def fetch_step_days(self, access_token: str, user_id: UUID, days: int):
        assert access_token in {"access-plain", "access-new"}
        return self.fetched_days


@pytest.fixture
def fake_huawei(monkeypatch):
    client = FakeHuaweiClient()
    monkeypatch.setattr(wearable_service, "_client", lambda: client)
    settings = get_settings()
    monkeypatch.setattr(settings, "huawei_client_id", "client-id")
    monkeypatch.setattr(settings, "huawei_client_secret", "client-secret")
    return client


async def _user_id(session, username: str) -> UUID:
    from app.db.models import User

    return await session.scalar(select(User.id).where(User.username == username))


async def _bind(client, auth, session, fake_huawei) -> UUID:
    user_id = await _user_id(session, auth["username"])
    state = await wearable_service.issue_state(session, user_id)
    response = await client.get(
        f"/api/v1/wearables/huawei/callback?code=good-code&state={state}",
        follow_redirects=False,
    )
    assert response.status_code in (302, 307)
    assert "wearable=connected" in response.headers["location"]
    return user_id


async def test_status_unconfigured_by_default(client, auth) -> None:
    response = await client.get("/api/v1/wearables/huawei", headers=auth)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["configured"] is False
    assert data["bound"] is False
    assert data["sync_metric"] == "steps"


async def test_authorize_rejects_when_not_configured(client, auth) -> None:
    response = await client.get("/api/v1/wearables/huawei/authorize", headers=auth)
    assert response.status_code == 409
    assert "HUAWEI_CLIENT_ID" in response.json()["message"]


async def test_authorize_returns_huawei_url_when_configured(client, auth, fake_huawei, monkeypatch) -> None:
    response = await client.get("/api/v1/wearables/huawei/authorize", headers=auth)
    assert response.status_code == 200
    url = response.json()["data"]["url"]
    assert url.startswith("https://oauth.example/authorize?state=")


async def test_callback_stores_encrypted_tokens(client, auth, session, fake_huawei) -> None:
    user_id = await _bind(client, auth, session, fake_huawei)

    from app.db.models import WearableBinding

    row = await session.scalar(select(WearableBinding).where(WearableBinding.user_id == user_id))
    assert row is not None
    assert row.status == "connected"
    assert row.scope == "https://www.huawei.com/healthkit/step.read"
    assert row.access_token_enc != "access-plain"
    assert decrypt_secret(row.access_token_enc) == "access-plain"
    assert row.refresh_token_enc is not None
    assert decrypt_secret(row.refresh_token_enc) == "refresh-plain"

    status = await client.get("/api/v1/wearables/huawei", headers=auth)
    assert status.json()["data"]["bound"] is True
    assert "access-plain" not in status.text
    assert "refresh-plain" not in status.text


async def test_callback_rejects_bad_state(client) -> None:
    response = await client.get(
        "/api/v1/wearables/huawei/callback?code=good-code&state=forged",
        follow_redirects=False,
    )
    assert response.status_code in (302, 307)
    assert "wearable=error" in response.headers["location"]


async def test_state_is_single_use(client, auth, session, fake_huawei) -> None:
    user_id = await _user_id(session, auth["username"])
    state = await wearable_service.issue_state(session, user_id)

    first = await client.get(
        f"/api/v1/wearables/huawei/callback?code=good-code&state={state}",
        follow_redirects=False,
    )
    assert "wearable=connected" in first.headers["location"]

    second = await client.get(
        f"/api/v1/wearables/huawei/callback?code=good-code&state={state}",
        follow_redirects=False,
    )
    assert "wearable=error" in second.headers["location"]


async def test_sync_aggregates_steps_and_is_idempotent(client, auth, session, fake_huawei) -> None:
    await _bind(client, auth, session, fake_huawei)

    first = await client.post("/api/v1/wearables/huawei/sync", headers=auth, json={})
    assert first.status_code == 200, first.text
    assert first.json()["data"]["written"] == 2
    assert first.json()["data"]["updated"] == 0

    second = await client.post("/api/v1/wearables/huawei/sync", headers=auth, json={})
    assert second.status_code == 200
    assert second.json()["data"]["written"] == 0
    assert second.json()["data"]["updated"] == 2

    from app.db.models import HealthMetricRecord

    rows = list(
        await session.scalars(
            select(HealthMetricRecord).where(
                HealthMetricRecord.user_id == await _user_id(session, auth["username"]),
                HealthMetricRecord.metric_code == "steps",
            )
        )
    )
    assert len(rows) == 2
    assert {float(row.value) for row in rows} == {8200.0, 6100.0}
    assert all(row.quality_status == "pending" for row in rows)
    assert all(row.unit == "步" for row in rows)


async def test_sync_reports_permission_error(client, auth, session, fake_huawei, monkeypatch) -> None:
    await _bind(client, auth, session, fake_huawei)

    async def deny(access_token, user_id, days):
        raise HuaweiHealthError("华为健康服务权限不足，请确认应用已审批 step.read", 403)

    monkeypatch.setattr(fake_huawei, "fetch_step_days", deny)
    response = await client.post("/api/v1/wearables/huawei/sync", headers=auth, json={})
    assert response.status_code == 409
    assert "step.read" in response.json()["message"]

    status = await client.get("/api/v1/wearables/huawei", headers=auth)
    assert "step.read" in status.json()["data"]["last_error"]


async def test_unbind_removes_binding(client, auth, session, fake_huawei) -> None:
    await _bind(client, auth, session, fake_huawei)

    response = await client.delete("/api/v1/wearables/huawei", headers=auth)
    assert response.status_code == 200

    status = await client.get("/api/v1/wearables/huawei", headers=auth)
    assert status.json()["data"]["bound"] is False
    again = await client.delete("/api/v1/wearables/huawei", headers=auth)
    assert again.status_code == 200


async def test_sync_without_binding_returns_conflict(client, auth) -> None:
    response = await client.post("/api/v1/wearables/huawei/sync", headers=auth, json={})
    assert response.status_code == 409
    assert "尚未绑定" in response.json()["message"]