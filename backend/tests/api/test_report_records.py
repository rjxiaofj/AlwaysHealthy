"""报告记录：新建、上传、归档、预览、删除的归属与状态收敛。"""
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db.models import FileAsset, ReportRecord
from tests.helpers import register_user

PASSWORD = "demo12345"


async def _record(client, headers, **payload):
    body = {"title": "2026 年体检", **payload}
    return await client.post("/api/v1/reports/records", headers=headers, json=body)


async def test_create_and_list_records(client, auth) -> None:
    created = await _record(client, auth, record_date="2026-03-01", note="入职体检")
    assert created.status_code == 200
    data = created.json()["data"]
    assert data["title"] == "2026 年体检"
    assert data["file_count"] == 0
    assert data["parse_summary"] == "还没有文件"

    listed = await client.get("/api/v1/reports/records", headers=auth)
    assert listed.status_code == 200
    items = listed.json()["data"]
    assert any(item["id"] == data["id"] for item in items)


async def test_record_title_required(client, auth) -> None:
    response = await client.post("/api/v1/reports/records", headers=auth, json={"title": ""})
    assert response.status_code == 422


async def test_records_are_isolated_between_users(client, auth) -> None:
    created = await _record(client, auth)
    record_id = created.json()["data"]["id"]

    other_response = await register_user(client, f"u{uuid.uuid4().hex[:10]}", PASSWORD)
    other = {"Authorization": f"Bearer {other_response.json()['data']['access_token']}"}

    assert (await client.get(f"/api/v1/reports/records/{record_id}", headers=other)).status_code == 404
    assert (await client.delete(f"/api/v1/reports/records/{record_id}", headers=other)).status_code == 404
    # 原账号仍能读到
    assert (await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)).status_code == 200


async def test_upload_pptx_into_record(client, auth, session) -> None:
    created = await _record(client, auth)
    record_id = created.json()["data"]["id"]

    # 造一个真的 pptx，走完整的准入与解析链路
    from pptx import Presentation
    import io

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "体检结论"
    buffer = io.BytesIO()
    prs.save(buffer)
    buffer.seek(0)

    response = await client.post(
        f"/api/v1/reports/records/{record_id}/files",
        headers=auth,
        files={
            "file": (
                "report.pptx",
                buffer.read(),
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
    )
    assert response.status_code == 200, response.text

    detail = await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)
    data = detail.json()["data"]
    assert data["file_count"] == 1
    assert data["files"][0]["original_filename"] == "report.pptx"
    # 上传只落盘不解析，识别要用户显式触发
    assert data["files"][0]["parse_status"] == "pending"
    assert data["parse_summary"] == "全部待识别"

    parsed = await client.post(
        f"/api/v1/reports/records/{record_id}/files/{data['files'][0]['id']}/parse",
        headers=auth,
        json={},
    )
    assert parsed.status_code == 200, parsed.text
    detail = await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)
    data = detail.json()["data"]
    assert data["files"][0]["parse_status"] == "parsed"
    assert data["parse_summary"] == "全部已识别"


async def test_upload_rejects_unknown_record(client, auth) -> None:
    response = await client.post(
        f"/api/v1/reports/records/{uuid.uuid4()}/files",
        headers=auth,
        files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")},
    )
    assert response.status_code == 404


async def test_detach_file_keeps_asset(client, auth, session) -> None:
    created = await _record(client, auth)
    record_id = created.json()["data"]["id"]
    upload = await client.post(
        f"/api/v1/reports/records/{record_id}/files",
        headers=auth,
        files={"file": ("a.pdf", b"%PDF-1.4\n%test", "application/pdf")},
    )
    file_id = upload.json()["data"]["id"]

    removed = await client.delete(f"/api/v1/reports/records/{record_id}/files/{file_id}", headers=auth)
    assert removed.status_code == 200

    detail = await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)
    assert detail.json()["data"]["file_count"] == 0
    # 原件还在库里，只是不归档了
    asset = await session.get(FileAsset, uuid.UUID(file_id))
    assert asset is not None and asset.report_record_id is None


async def test_delete_record_removes_files(client, auth, session) -> None:
    created = await _record(client, auth)
    record_id = created.json()["data"]["id"]
    upload = await client.post(
        f"/api/v1/reports/records/{record_id}/files",
        headers=auth,
        files={"file": ("a.pdf", b"%PDF-1.4\n%test", "application/pdf")},
    )
    file_id = upload.json()["data"]["id"]

    assert (await client.delete(f"/api/v1/reports/records/{record_id}", headers=auth)).status_code == 200
    assert (await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)).status_code == 404
    assert await session.get(ReportRecord, uuid.UUID(record_id)) is None
    assert await session.get(FileAsset, uuid.UUID(file_id)) is None


async def test_preview_only_inlines_safe_types(client, auth) -> None:
    created = await _record(client, auth)
    record_id = created.json()["data"]["id"]
    upload = await client.post(
        f"/api/v1/reports/records/{record_id}/files",
        headers=auth,
        files={"file": ("a.pdf", b"%PDF-1.4\n%test", "application/pdf")},
    )
    file_id = upload.json()["data"]["id"]

    preview = await client.get(f"/api/v1/files/{file_id}/preview", headers=auth)
    assert preview.status_code == 200
    assert "inline" in preview.headers.get("content-disposition", "")


def test_mime_column_fits_office_types() -> None:
    """Office 三件套的 MIME 都超过 64 字符，列宽不够会在 Postgres 上报
    「value too long for type character varying(64)」。

    测试库是 SQLite，不校验 varchar 长度，上面几条上传用例全都测不出来，
    所以这里直接盯列宽本身，别再改回 64。
    """
    from app.db.models import FileAsset
    from app.services.file_service import ALLOWED

    column = FileAsset.__table__.c.mime_type
    width = column.type.length
    assert width is not None
    longest = max(len(mime) for mime, _ in ALLOWED.values())
    assert longest <= width, f"最长的准入 MIME 有 {longest} 字符，列宽只有 {width}"

    # 文件头签名表里不能有两个扩展名撞同一个 MIME 之外的笔误，顺手核一遍长度上限
    assert longest == len("application/vnd.openxmlformats-officedocument.presentationml.presentation")
