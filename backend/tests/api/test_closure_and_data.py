"""主链路闭环与数据管理的回归用例。

覆盖 2026-12-01 这一轮：评估落报告、证据标题、确认卡片恢复、提醒全部已读、
指标明细删除、体检资料与既往史删除/重新识别、后台知识库状态。
"""

import io
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pypdf import PdfWriter
from sqlalchemy import select, update

from app.db.models import FileAsset, MedicalHistory, Notification, User
from tests.helpers import (
    ASSESS_TEXT,
    collect_events,
    new_conversation,
    patch_profile,
    register_another,
    register_user,
)


def blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


async def _upload_blank_pdf(client, headers) -> dict:
    files = {"file": ("report.pdf", blank_pdf(), "application/pdf")}
    response = await client.post("/api/v1/profiles/me/documents", files=files, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _make_admin(session, username: str) -> None:
    user_id = await session.scalar(select(User.id).where(User.username == username))
    await session.execute(update(User).where(User.id == user_id).values(role="admin"))
    await session.commit()


# ---------------------------------------------------------------- 评估与报告


async def test_direct_assessment_creates_report(client, auth) -> None:
    """评估页直连评估也必须落报告，不能只有助手链路才有报告。"""
    await patch_profile(client, auth)

    created = await client.post("/api/v1/assessments", headers=auth, json={})
    assert created.status_code == 200, created.text
    assessment = created.json()["data"]

    reports = await client.get("/api/v1/reports", headers=auth)
    assert reports.status_code == 200
    items = reports.json()["data"]
    assert len(items) == 1
    assert items[0]["report_type"] == "assessment"
    assert items[0]["title"].startswith("健康评估报告")

    detail = await client.get(f"/api/v1/reports/{items[0]['id']}", headers=auth)
    assert detail.status_code == 200
    content = detail.json()["data"]["content"]
    headings = [section["heading"] for section in content["sections"]]
    assert "五维评估结果" in headings
    assert assessment["id"]  # 评估与报告都已返回


async def test_assessment_evidence_uses_source_title(client, auth) -> None:
    """评估详情的医学依据要给标题与版本，不能把 source_id 当标题展示。"""
    await patch_profile(client, auth)
    created = await client.post("/api/v1/assessments", headers=auth, json={})
    assessment = created.json()["data"]

    sources = [
        source
        for dimension in assessment["dimensions"]
        for source in dimension["evidence_sources"]
    ]
    assert sources, "规则检索没有关联到资料，这条断言就失去了意义"
    assert any(source["title"] != source["source_id"] for source in sources)
    assert any(source["version"] for source in sources)


# ---------------------------------------------------------------- 确认卡片恢复


async def test_conversation_detail_returns_pending_confirmation(client, auth) -> None:
    """刷新页面后靠会话详情的 pending 恢复确认卡片。"""
    await patch_profile(client, auth)
    conversation_id = await new_conversation(client, auth)
    events = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        auth,
        {"content": ASSESS_TEXT},
    )
    confirmation = next(data for name, data in events if name == "confirmation_required")

    response = await client.get(f"/api/v1/conversations/{conversation_id}", headers=auth)
    assert response.status_code == 200
    pending = response.json()["data"]["pending"]
    assert pending is not None
    assert pending["run_id"] == confirmation["run_id"]
    assert pending["status"] == "waiting_user"
    assert pending["meta"]["approval_type"] == "profile"
    assert pending["meta"]["summary"]["age"] == 39
    assert pending["meta"]["message"] == confirmation["message"]


# ---------------------------------------------------------------- 提醒


async def test_reminders_read_all_is_idempotent(client, auth, session) -> None:
    user_id = await session.scalar(select(User.id).where(User.username == auth["username"]))
    session.add(
        Notification(
            user_id=user_id,
            notification_type="task_due",
            title="今日任务待完成",
            content="测试提醒",
            dedup_key=f"test:{uuid.uuid4().hex}",
        )
    )
    await session.commit()

    first = await client.post("/api/v1/reminders/read-all", headers=auth, json={})
    assert first.status_code == 200
    assert first.json()["data"]["updated"] == 1

    second = await client.post("/api/v1/reminders/read-all", headers=auth, json={})
    assert second.json()["data"]["updated"] == 0

    listed = await client.get("/api/v1/reminders", headers=auth)
    assert all(item["read_at"] for item in listed.json()["data"])


# ---------------------------------------------------------------- 指标明细


async def test_metric_list_total_matches_days_window(client, auth) -> None:
    now = datetime.now(UTC).isoformat()
    for value in (120, 126):
        created = await client.post(
            "/api/v1/tracking/metrics",
            headers=auth,
            json={"metric_code": "systolic_bp", "value": value, "measured_at": now},
        )
        assert created.status_code == 200, created.text

    response = await client.get("/api/v1/tracking/metrics?days=7&page=1&page_size=1", headers=auth)
    assert response.status_code == 200
    page = response.json()["data"]
    assert page["total"] == 2
    assert len(page["items"]) == 1
    assert page["items"][0]["label"] == "收缩压"


async def test_metric_delete_is_scoped_to_owner(client, auth) -> None:
    created = await client.post(
        "/api/v1/tracking/metrics",
        headers=auth,
        json={"metric_code": "weight_kg", "value": 70, "measured_at": datetime.now(UTC).isoformat()},
    )
    metric_id = created.json()["data"]["id"]

    other = await register_another(client)
    blocked = await client.delete(f"/api/v1/tracking/metrics/{metric_id}", headers=other)
    assert blocked.status_code == 404

    deleted = await client.delete(f"/api/v1/tracking/metrics/{metric_id}", headers=auth)
    assert deleted.status_code == 200
    listed = await client.get("/api/v1/tracking/metrics?days=7", headers=auth)
    assert listed.json()["data"]["total"] == 0


# ---------------------------------------------------------------- 资料与病史


async def test_document_delete_removes_row_and_file(client, auth, session) -> None:
    data = await _upload_blank_pdf(client, auth)
    asset = await session.get(FileAsset, uuid.UUID(data["id"]))
    stored = Path(asset.storage_path)
    assert stored.is_file()

    response = await client.delete(f"/api/v1/profiles/me/documents/{data['id']}", headers=auth)
    assert response.status_code == 200

    # 请求走的另一个 session，这里必须丢掉身份映射里的旧对象，否则 get 还会返回已删行
    session.expire_all()
    assert await session.get(FileAsset, uuid.UUID(data["id"])) is None
    assert not stored.exists()

    listed = await client.get("/api/v1/profiles/me/documents", headers=auth)
    assert listed.json()["data"] == []


async def test_document_reparse_updates_status(client, auth, session) -> None:
    data = await _upload_blank_pdf(client, auth)
    asset = await session.get(FileAsset, uuid.UUID(data["id"]))
    asset.parse_status = "failed"
    await session.commit()

    response = await client.post(f"/api/v1/profiles/me/documents/{data['id']}/reparse", headers=auth, json={})
    assert response.status_code == 200
    assert response.json()["data"]["parse_status"] == "unsupported"

    listed = await client.get("/api/v1/profiles/me/documents", headers=auth)
    assert listed.json()["data"][0]["parse_status"] == "unsupported"


async def test_document_delete_requires_ownership(client, auth) -> None:
    data = await _upload_blank_pdf(client, auth)
    other = await register_another(client)
    response = await client.delete(f"/api/v1/profiles/me/documents/{data['id']}", headers=other)
    assert response.status_code == 404


async def test_history_delete_requires_ownership(client, auth, session) -> None:
    created = await client.post(
        "/api/v1/profiles/me/histories",
        headers=auth,
        json={"history_type": "personal", "condition_code": "hypertension"},
    )
    history_id = created.json()["data"]["id"]

    other = await register_another(client)
    blocked = await client.delete(f"/api/v1/profiles/me/histories/{history_id}", headers=other)
    assert blocked.status_code == 404

    deleted = await client.delete(f"/api/v1/profiles/me/histories/{history_id}", headers=auth)
    assert deleted.status_code == 200
    assert await session.get(MedicalHistory, uuid.UUID(history_id)) is None

    profile = await client.get("/api/v1/profiles/me", headers=auth)
    assert profile.json()["data"]["medical_histories"] == []


# ---------------------------------------------------------------- 后台知识库


async def test_admin_knowledge_status_has_sources_and_sync_time(client, auth, session) -> None:
    await _make_admin(session, auth["username"])
    response = await client.get("/api/v1/admin/knowledge", headers=auth)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sources"] > 0
    assert data["chunks"] > 0
    assert data["synced_at"]