"""FIX-1 红队修复回归：认证令牌边界、审计清洗、锁定与 SQLite 级联。

覆盖 RT4-01 / RT1-06 / RT1-02 / RT1-03 / RT1-07 / RT1-08 / RT2-10 / RT4-10 /
RT1-11 / RT2-13 / RT4-15 / RT4-17 中可在进程内验证的部分。
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
from sqlalchemy import delete, select, text, update

from app.core.config import DEV_JWT_SECRET, Settings, get_settings
from app.core.security import digest_token
from app.db.models import (
    HealthProfile,
    RefreshToken,
    SecurityAuditLog,
    SecurityIncident,
    User,
)
from app.services import security_service
from tests.helpers import register_user

STRONG_SECRET = "redteam-strong-secret-key-at-least-32-bytes"


def _name() -> str:
    return f"u{uuid.uuid4().hex[:10]}"


def _settings(**kwargs) -> Settings:
    kwargs.setdefault("jwt_secret", STRONG_SECRET)
    kwargs.setdefault("admin_registration_code", "")
    return Settings(_env_file=None, **kwargs)


def _legal_payload(user_id: str | None = None, **extra) -> dict:
    now = datetime.now(UTC)
    payload = {
        "sub": user_id or str(uuid.uuid4()),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    payload.update(extra)
    return payload


def _encode(payload: dict) -> str:
    settings = get_settings()
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


# ---------- 生产配置与 CORS ----------


@pytest.mark.parametrize("env_value", ["prod", "PROD", "production", " Production "])
def test_prod_rejects_weak_secret(env_value) -> None:
    with pytest.raises(ValueError):
        _settings(env=env_value, jwt_secret=DEV_JWT_SECRET)


@pytest.mark.parametrize(
    "secret",
    [
        "",
        "   ",
        DEV_JWT_SECRET,
        "change-this-before-demo",
        "dev-secret-" + "x" * 30,
        "change-this-" + "x" * 30,
        "a" * 31,
    ],
)
def test_prod_rejects_placeholder_or_short_secret(secret) -> None:
    with pytest.raises(ValueError):
        _settings(env="prod", jwt_secret=secret)


def test_prod_accepts_strong_secret_and_closed_admin_code() -> None:
    settings = _settings(env="production", jwt_secret="s" * 40)
    assert settings.is_production is True


def test_prod_rejects_public_admin_code() -> None:
    with pytest.raises(ValueError):
        _settings(env="prod", jwt_secret=STRONG_SECRET, admin_registration_code="alwayshealthy-admin")


def test_app_env_triggers_prod_validation(monkeypatch) -> None:
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.setenv("APP_ENV", "Production")
    monkeypatch.setenv("JWT_SECRET", DEV_JWT_SECRET)
    with pytest.raises(ValueError):
        Settings(_env_file=None)


def test_dev_default_startup_still_allowed(monkeypatch) -> None:
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    settings = Settings(_env_file=None, env="dev")
    assert settings.jwt_secret == DEV_JWT_SECRET
    assert settings.is_production is False
    blank = Settings(_env_file=None, env="dev", jwt_secret="")
    assert blank.jwt_secret == DEV_JWT_SECRET


@pytest.mark.parametrize(
    "origins",
    [
        "*",
        "http://localhost:5174,*",
        "ftp://example.com",
        "http://example.com/path",
        "http://user:pass@example.com",
        "not-an-origin",
        "javascript:alert(1)",
    ],
)
def test_cors_rejects_wildcard_or_invalid_origin(origins) -> None:
    with pytest.raises(ValueError):
        _settings(env="dev", cors_origins=origins)


def test_cors_accepts_explicit_origins() -> None:
    settings = _settings(env="dev", cors_origins="http://localhost:8085,https://example.com:8443/")
    assert settings.cors_origin_list == ["http://localhost:8085", "https://example.com:8443"]


# ---------- JWT 校验 ----------


async def test_token_without_exp_rejected(client, auth) -> None:
    me = await client.get("/api/v1/users/me", headers=auth)
    payload = _legal_payload(me.json()["data"]["id"])
    payload.pop("exp")
    response = await client.get(
        "/api/v1/users/me", headers={"Authorization": f"Bearer {_encode(payload)}"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_UNAUTHORIZED"


async def test_token_with_malformed_sub_rejected(client, auth) -> None:
    response = await client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {_encode(_legal_payload('not-a-uuid'))}"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_UNAUTHORIZED"


# ---------- 刷新令牌并发轮换 ----------


async def test_concurrent_refresh_allows_only_one_rotation(client) -> None:
    username = _name()
    registered = await register_user(client, username)
    assert registered.status_code == 200
    refresh_token = registered.json()["data"]["refresh_token"]

    responses = await asyncio.gather(
        *(
            client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
            for _ in range(4)
        )
    )
    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 401, 401, 401]


# ---------- 审计与停用账号 ----------


async def test_admin_registration_failure_is_audited(client, session) -> None:
    username = _name()
    response = await register_user(client, username, role="admin", admin_code="guessed-code")
    assert response.status_code == 403

    rows = list(
        await session.scalars(
            select(SecurityAuditLog).where(
                SecurityAuditLog.action == "register_admin",
                SecurityAuditLog.result == "fail",
                SecurityAuditLog.resource_id == username,
            )
        )
    )
    assert len(rows) == 1
    assert "guessed-code" not in (rows[0].resource_id or "")


async def test_wrong_admin_code_is_audited_without_code_leak(client, monkeypatch, session) -> None:
    monkeypatch.setattr(
        "app.services.auth_service.get_settings",
        lambda: SimpleNamespace(admin_registration_code="configured-code"),
    )
    username = _name()
    response = await register_user(client, username, role="admin", admin_code="wrong-code")
    assert response.status_code == 403

    rows = list(
        await session.scalars(
            select(SecurityAuditLog).where(
                SecurityAuditLog.action == "register_admin",
                SecurityAuditLog.result == "fail",
                SecurityAuditLog.resource_id == username,
            )
        )
    )
    assert len(rows) == 1
    assert rows[0].resource_id == username
    assert "configured-code" not in (rows[0].resource_id or "")
    assert "wrong-code" not in (rows[0].resource_id or "")


async def test_disabled_account_login_and_refresh_are_audited(client, session) -> None:
    username = _name()
    registered = await register_user(client, username)
    assert registered.status_code == 200
    tokens = registered.json()["data"]
    user_id = tokens["user_id"]
    refresh_token = tokens["refresh_token"]

    await session.execute(
        update(User).where(User.id == uuid.UUID(user_id)).values(status="disabled")
    )
    await session.commit()

    login = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": "demo12345"}
    )
    assert login.status_code == 401
    login_audits = list(
        await session.scalars(
            select(SecurityAuditLog).where(
                SecurityAuditLog.action == "login",
                SecurityAuditLog.result == "fail",
                SecurityAuditLog.resource_id == str(user_id),
            )
        )
    )
    assert login_audits
    assert login_audits[0].actor_user_id == uuid.UUID(user_id)

    refreshed = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert refreshed.status_code == 401
    record = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == digest_token(refresh_token))
    )
    assert record is not None
    assert record.revoked_at is not None
    refresh_audits = list(
        await session.scalars(
            select(SecurityAuditLog).where(
                SecurityAuditLog.action == "token_refresh",
                SecurityAuditLog.resource_type == "refresh_token",
                SecurityAuditLog.resource_id == str(record.id),
                SecurityAuditLog.result == "fail",
            )
        )
    )
    assert refresh_audits


# ---------- 账号清洗与锁定 ----------


async def test_login_failure_sanitizes_username_newlines(client, session) -> None:
    raw = "evil\nfake\tline\rx"
    response = await client.post(
        "/api/v1/auth/login", json={"username": raw, "password": "wrong-password"}
    )
    assert response.status_code == 401

    expected = security_service.sanitize_account(raw)
    assert expected == "evil fake line x"
    rows = list(
        await session.scalars(
            select(SecurityAuditLog).where(
                SecurityAuditLog.action == "login",
                SecurityAuditLog.result == "fail",
                SecurityAuditLog.resource_id == expected,
            )
        )
    )
    assert rows
    assert "\n" not in rows[0].resource_id and "\r" not in rows[0].resource_id
    assert "\t" not in rows[0].resource_id


async def test_login_incident_description_is_single_line(client, session) -> None:
    raw = f"evil\n{uuid.uuid4().hex[:8]}\tend\r"
    for _ in range(5):
        response = await client.post(
            "/api/v1/auth/login", json={"username": raw, "password": "wrong-password"}
        )
        assert response.status_code == 401

    expected = security_service.sanitize_account(raw)
    rows = list(await session.scalars(select(SecurityIncident)))
    matching = [row for row in rows if row.description.startswith(f"account={expected} ")]
    assert len(matching) == 1
    assert "\n" not in matching[0].description and "\r" not in matching[0].description
    assert "\t" not in matching[0].description


async def test_login_locked_after_ten_failures(client) -> None:
    username = _name()
    registered = await register_user(client, username)
    assert registered.status_code == 200

    for _ in range(10):
        response = await client.post(
            "/api/v1/auth/login", json={"username": username, "password": "wrong-password"}
        )
        assert response.status_code == 401
        assert response.json()["code"] == "AUTH_INVALID_CREDENTIALS"

    blocked = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": "demo12345"}
    )
    assert blocked.status_code == 401
    assert blocked.json()["code"] == "AUTH_UNAUTHORIZED"
    assert "次数过多" in blocked.json()["message"]


# ---------- 档案 id 稳定与 SQLite 外键级联 ----------


async def test_new_user_profile_id_is_stable(client, auth) -> None:
    first = await client.get("/api/v1/profiles/me", headers=auth)
    second = await client.get("/api/v1/profiles/me", headers=auth)
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["data"]["id"] == second.json()["data"]["id"]


async def test_concurrent_first_profile_access_keeps_single_id(client, auth) -> None:
    first, second = await asyncio.gather(
        client.get("/api/v1/profiles/me", headers=auth),
        client.get("/api/v1/profiles/me", headers=auth),
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["data"]["id"] == second.json()["data"]["id"]


async def test_sqlite_foreign_keys_cascade_on_user_delete(client, session) -> None:
    username = _name()
    registered = await register_user(client, username)
    assert registered.status_code == 200
    tokens = registered.json()["data"]
    user_id = uuid.UUID(tokens["user_id"])
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    profile = await client.get("/api/v1/profiles/me", headers=headers)
    assert profile.status_code == 200

    assert await session.scalar(text("PRAGMA foreign_keys")) == 1

    await session.execute(delete(User).where(User.id == user_id))
    await session.commit()

    tokens_left = list(
        await session.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id))
    )
    profiles_left = list(
        await session.scalars(select(HealthProfile).where(HealthProfile.user_id == user_id))
    )
    assert tokens_left == []
    assert profiles_left == []
