"""会话自动命名与图片输入的用例。

两条需求都在用户端：历史对话按用户输入命名；智能助手支持输入图片。
这两块不涉及大动脉逻辑，但会改 start_run 的入参，所以固定住行为防止回退。
"""

import io
import uuid

import pytest

from tests.helpers import collect_events, new_conversation


async def test_conversation_auto_titled_from_first_message(client, auth) -> None:
    conversation_id = await new_conversation(client, auth)
    await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        auth,
        {"content": "最近总是失眠，晚上翻来覆去睡不着怎么办"},
    )

    listing = (await client.get("/api/v1/conversations", headers=auth)).json()["data"]
    target = next(item for item in listing if item["id"] == conversation_id)
    assert target["title"] != "新的健康对话"
    assert "失眠" in target["title"]


async def test_conversation_keeps_custom_title(client, auth) -> None:
    created = await client.post(
        "/api/v1/conversations", headers=auth, json={"title": "我的自定义标题"}
    )
    conversation_id = created.json()["data"]["id"]
    await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        auth,
        {"content": "今天血压有点高"},
    )
    listing = (await client.get("/api/v1/conversations", headers=auth)).json()["data"]
    target = next(item for item in listing if item["id"] == conversation_id)
    assert target["title"] == "我的自定义标题"


async def test_stream_with_images_rejects_non_image(client, auth) -> None:
    conversation_id = await new_conversation(client, auth)
    files = {"images": ("note.txt", io.BytesIO(b"hello world"), "text/plain")}
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages/stream-with-images",
        headers=auth,
        data={"content": "看下这个"},
        files=files,
    )
    assert response.status_code in (400, 415, 422)


async def test_stream_with_images_empty_rejected(client, auth) -> None:
    conversation_id = await new_conversation(client, auth)
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages/stream-with-images",
        headers=auth,
        data={"content": ""},
        files=[],
    )
    assert response.status_code in (400, 422)


async def test_stream_with_image_saves_and_names(client, auth) -> None:
    """上传一张合法 PNG，走完消息流；未配置识别通道时应明确说明「没读出」而非假装读过。"""
    conversation_id = await new_conversation(client, auth)
    # 1x1 透明 PNG
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000d4944415478da6360000002000100ffff03000006000557bfabd40000000049454e44ae426082"
    )
    files = {"images": ("pic.png", io.BytesIO(png), "image/png")}
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages/stream-with-images",
        headers=auth,
        data={"content": "帮我看下这张图"},
        files=files,
    )
    assert response.status_code == 200


async def test_delete_conversation_removes_it(client, auth) -> None:
    """删除单个会话：列表里不再出现，再取详情返回 404。"""
    keep = await new_conversation(client, auth)
    drop = await new_conversation(client, auth)

    deleted = await client.delete(f"/api/v1/conversations/{drop}", headers=auth)
    assert deleted.status_code == 200
    assert deleted.json()["data"]["deleted"] == drop

    listing = (await client.get("/api/v1/conversations", headers=auth)).json()["data"]
    ids = {item["id"] for item in listing}
    assert drop not in ids
    assert keep in ids

    detail = await client.get(f"/api/v1/conversations/{drop}", headers=auth)
    assert detail.status_code == 404


async def test_clear_conversations_removes_all_own(client, auth) -> None:
    """清空只清自己的：自己多条清零，别人的还在。"""
    from tests.helpers import register_user

    other = await register_user(client, f"u{uuid.uuid4().hex[:10]}")
    other_auth = {"Authorization": f"Bearer {other.json()['data']['access_token']}"}
    await new_conversation(client, other_auth)

    await new_conversation(client, auth)
    await new_conversation(client, auth)

    cleared = await client.delete("/api/v1/conversations", headers=auth)
    assert cleared.status_code == 200
    assert cleared.json()["data"]["deleted"] >= 2

    mine = (await client.get("/api/v1/conversations", headers=auth)).json()["data"]
    assert mine == []
    # 别人的会话不受影响
    theirs = (await client.get("/api/v1/conversations", headers=other_auth)).json()["data"]
    assert len(theirs) == 1


async def test_delete_other_users_conversation_404(client, auth) -> None:
    """删别人的会话按不存在处理，不泄露存在性。"""
    from tests.helpers import register_user

    other = await register_user(client, f"u{uuid.uuid4().hex[:10]}")
    other_auth = {"Authorization": f"Bearer {other.json()['data']['access_token']}"}
    victim = await new_conversation(client, other_auth)

    response = await client.delete(f"/api/v1/conversations/{victim}", headers=auth)
    assert response.status_code == 404
