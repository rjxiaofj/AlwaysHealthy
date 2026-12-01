async def test_nickname_requires_login(client) -> None:
    response = await client.patch("/api/v1/users/me", json={"nickname": "小娜"})
    assert response.status_code == 401


async def test_nickname_update_and_read(client, auth) -> None:
    response = await client.patch("/api/v1/users/me", json={"nickname": "  小娜  "}, headers=auth)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    # 前后空格要裁掉，否则侧栏跑马灯会被空白撑开
    assert data["nickname"] == "小娜"

    me = await client.get("/api/v1/users/me", headers=auth)
    assert me.json()["data"]["nickname"] == "小娜"


async def test_nickname_empty_clears(client, auth) -> None:
    await client.patch("/api/v1/users/me", json={"nickname": "临时"}, headers=auth)
    cleared = await client.patch("/api/v1/users/me", json={"nickname": "   "}, headers=auth)
    assert cleared.status_code == 200
    # 空串落 NULL，前端回落到 username 显示
    assert cleared.json()["data"]["nickname"] is None


async def test_nickname_rejects_overlong(client, auth) -> None:
    response = await client.patch("/api/v1/users/me", json={"nickname": "x" * 33}, headers=auth)
    assert response.status_code == 422
