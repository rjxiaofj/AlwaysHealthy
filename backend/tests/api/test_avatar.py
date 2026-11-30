import uuid

import pytest
from sqlalchemy import select

from app.db.models import User
from tests.helpers import register_user

PNG = b"\x89PNG\r\n\x1a\n" + b"avatar-content"
JPEG = b"\xff\xd8\xff" + b"avatar-content"
WEBP = b"RIFF\x04\x00\x00\x00WEBP" + b"avatar-content"


async def test_avatar_requires_login(client) -> None:
    response = await client.get("/api/v1/users/me/avatar")
    assert response.status_code == 401
    upload = await client.put("/api/v1/users/me/avatar", files={"upload": ("a.png", PNG, "image/png")})
    assert upload.status_code == 401


async def test_missing_avatar_returns_not_found(client, auth) -> None:
    response = await client.get("/api/v1/users/me/avatar", headers=auth)
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("filename", "content", "mime"),
    [("a.png", PNG, "image/png"), ("a.jpg", JPEG, "image/jpeg"), ("a.webp", WEBP, "image/webp")],
)
async def test_avatar_upload_and_read(client, auth, filename, content, mime) -> None:
    response = await client.put(
        "/api/v1/users/me/avatar",
        files={"upload": (filename, content, mime)},
        headers=auth,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["avatar_url"] == "/api/v1/users/me/avatar"
    assert data["avatar_updated_at"]

    avatar = await client.get("/api/v1/users/me/avatar", headers=auth)
    assert avatar.status_code == 200
    assert avatar.content == content
    assert avatar.headers["content-type"].startswith(mime)
    me = await client.get("/api/v1/users/me", headers=auth)
    assert me.json()["data"]["avatar_url"] == data["avatar_url"]


async def test_avatar_rejects_fake_image_and_svg(client, auth) -> None:
    fake = await client.put(
        "/api/v1/users/me/avatar",
        files={"upload": ("a.png", b"%PDF-not-an-image", "image/png")},
        headers=auth,
    )
    assert fake.status_code == 400
    svg = await client.put(
        "/api/v1/users/me/avatar",
        files={"upload": ("a.svg", b"<svg></svg>", "image/svg+xml")},
        headers=auth,
    )
    assert svg.status_code == 400


async def test_avatar_rejects_oversize(client, auth) -> None:
    response = await client.put(
        "/api/v1/users/me/avatar",
        files={"upload": ("a.png", PNG + b"0" * (2 * 1024 * 1024), "image/png")},
        headers=auth,
    )
    assert response.status_code == 400
    assert "2MB" in response.json()["message"]


async def test_avatar_is_private_to_current_user(client, auth) -> None:
    uploaded = await client.put(
        "/api/v1/users/me/avatar",
        files={"upload": ("a.png", PNG, "image/png")},
        headers=auth,
    )
    assert uploaded.status_code == 200
    other = await register_user(client, f"u{uuid.uuid4().hex[:10]}")
    headers = {"Authorization": f"Bearer {other.json()['data']['access_token']}"}
    response = await client.get("/api/v1/users/me/avatar", headers=headers)
    assert response.status_code == 404


async def test_avatar_rejects_path_outside_user_directory(client, auth, session, tmp_path) -> None:
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG)
    user_id = await session.scalar(select(User.id).where(User.username == auth["username"]))
    user = await session.get(User, user_id)
    user.avatar_path = str(outside)
    user.avatar_mime = "image/png"
    await session.commit()

    response = await client.get("/api/v1/users/me/avatar", headers=auth)
    assert response.status_code == 404
