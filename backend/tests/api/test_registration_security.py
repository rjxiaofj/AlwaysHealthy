import re
import time
import uuid

from app.services import captcha_service
from tests.helpers import register_user


def _payload(challenge, username):
    match = re.search(r"(\d+) ([+-]) (\d+) = \?", challenge["svg"])
    assert match
    left, operator, right = match.groups()
    answer = int(left) + int(right) if operator == "+" else int(left) - int(right)
    return {
        "username": username,
        "password": "demo12345",
        "confirm_password": "demo12345",
        "captcha_id": challenge["captcha_id"],
        "captcha_answer": str(answer),
    }


async def test_captcha_issues_svg_without_answer(client) -> None:
    response = await client.get("/api/v1/auth/captcha")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["captcha_id"]
    assert data["svg"].startswith("<svg")
    assert re.search(r"\d+ [+-] \d+ = \?", data["svg"])


async def test_registration_rejects_password_mismatch(client) -> None:
    response = await register_user(client, f"u{uuid.uuid4().hex[:10]}", confirm_password="different1")
    assert response.status_code == 422
    assert "两次输入" in response.json()["message"]


async def test_registration_rejects_wrong_captcha(client) -> None:
    challenge = (await client.get("/api/v1/auth/captcha")).json()["data"]
    payload = _payload(challenge, f"u{uuid.uuid4().hex[:10]}")
    payload["captcha_answer"] = "99"
    response = await client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 422
    assert "验证码" in response.json()["message"]


async def test_captcha_is_consumed_after_success(client) -> None:
    challenge = (await client.get("/api/v1/auth/captcha")).json()["data"]
    payload = _payload(challenge, f"u{uuid.uuid4().hex[:10]}")
    first = await client.post("/api/v1/auth/register", json=payload)
    assert first.status_code == 200
    second = await client.post("/api/v1/auth/register", json=payload)
    assert second.status_code == 422
    assert "验证码" in second.json()["message"]


async def test_captcha_is_consumed_after_failure(client) -> None:
    challenge = (await client.get("/api/v1/auth/captcha")).json()["data"]
    payload = _payload(challenge, f"u{uuid.uuid4().hex[:10]}")
    payload["confirm_password"] = "different1"
    # 密码不一致会在验证码前被拦截，这个验证码仍可用于修正后的提交
    rejected = await client.post("/api/v1/auth/register", json=payload)
    assert rejected.status_code == 422
    payload["confirm_password"] = payload["password"]
    payload["captcha_answer"] = "99"
    await client.post("/api/v1/auth/register", json=payload)
    corrected = _payload(challenge, payload["username"])
    repeated = await client.post("/api/v1/auth/register", json=corrected)
    assert repeated.status_code == 422


async def test_expired_captcha_rejected(client) -> None:
    challenge = (await client.get("/api/v1/auth/captcha")).json()["data"]
    answer = _payload(challenge, "unused")["captcha_answer"]
    captcha_service._challenges[challenge["captcha_id"]] = (answer, time.monotonic() - 1)
    response = await client.post("/api/v1/auth/register", json=_payload(challenge, f"u{uuid.uuid4().hex[:10]}"))
    assert response.status_code == 422
    assert "过期" in response.json()["message"]


async def test_configured_frontend_origin_is_allowed(client) -> None:
    response = await client.get("/api/v1/auth/captcha", headers={"Origin": "http://localhost:5174"})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5174"
