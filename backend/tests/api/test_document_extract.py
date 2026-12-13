import io
import uuid

from pypdf import PdfWriter
from sqlalchemy import select

from app.db.models import FileAsset, HealthMetricRecord, User
from tests.helpers import register_user


def blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


async def upload(client, headers, *, parse: bool = True) -> dict:
    """上传一个空白 PDF。默认顺手触发识别，保持原有断言口径。

    上传本身不再解析（只落盘、状态 pending），识别是单独一步。
    """
    files = {"file": ("report.pdf", blank_pdf(), "application/pdf")}
    response = await client.post("/api/v1/profiles/me/documents", files=files, headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    if not parse:
        return data
    parsed = await client.post(f"/api/v1/profiles/me/documents/{data['id']}/reparse", headers=headers, json={})
    assert parsed.status_code == 200, parsed.text
    data["parse_status"] = parsed.json()["data"]["parse_status"]
    return data


async def test_upload_records_real_parse_state(client, auth) -> None:
    """上传只落盘，状态是 pending；识别后才变成真实结果。"""
    raw = await upload(client, auth, parse=False)
    assert raw["parse_status"] == "pending"

    data = await upload(client, auth)
    assert data["parse_status"] == "unsupported"

    listed = await client.get("/api/v1/profiles/me/documents", headers=auth)
    item = listed.json()["data"][0]
    assert item["parse_status"] == "unsupported"


async def test_extracted_of_blank_pdf_is_empty(client, auth) -> None:
    data = await upload(client, auth)
    response = await client.get(f"/api/v1/profiles/me/documents/{data['id']}/extracted", headers=auth)
    assert response.status_code == 200
    body = response.json()["data"]
    assert body["fields"] == []
    assert "文字层" in body["parse_message"]


async def test_extracted_requires_ownership(client, auth) -> None:
    data = await upload(client, auth)

    other = await register_user(client, f"x{uuid.uuid4().hex[:8]}")
    other_headers = {"Authorization": f"Bearer {other.json()['data']['access_token']}"}

    response = await client.get(f"/api/v1/profiles/me/documents/{data['id']}/extracted", headers=other_headers)
    assert response.status_code == 404

    applied = await client.post(
        f"/api/v1/profiles/me/documents/{data['id']}/apply",
        json={"metric_codes": ["systolic_bp"]},
        headers=other_headers,
    )
    assert applied.status_code == 404


async def test_apply_rejects_code_not_in_payload(client, auth, session) -> None:
    data = await upload(client, auth)
    file_id = uuid.UUID(data["id"])

    response = await client.post(
        f"/api/v1/profiles/me/documents/{file_id}/apply",
        json={"metric_codes": ["hba1c"]},
        headers=auth,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_HEALTH_DATA"


async def test_apply_writes_metrics_and_is_idempotent(client, auth, session) -> None:
    data = await upload(client, auth)
    file_id = uuid.UUID(data["id"])

    asset = await session.get(FileAsset, file_id)
    asset.parsed_payload = {
        "fields": [
            {"metric_code": "systolic_bp", "value": 148.0, "raw": "收缩压 148"},
            {"metric_code": "diastolic_bp", "value": 96.0, "raw": "舒张压 96"},
        ]
    }
    await session.commit()

    body = {"metric_codes": ["systolic_bp", "diastolic_bp"], "profile_keys": []}
    first = await client.post(f"/api/v1/profiles/me/documents/{file_id}/apply", json=body, headers=auth)
    assert first.status_code == 200
    assert first.json()["data"] == {"applied": 2, "skipped": 0, "profile_applied": 0}

    second = await client.post(f"/api/v1/profiles/me/documents/{file_id}/apply", json=body, headers=auth)
    assert second.json()["data"] == {"applied": 0, "skipped": 2, "profile_applied": 0}

    rows = await session.scalars(
        select(HealthMetricRecord).where(HealthMetricRecord.source_type == "document")
    )
    records = list(rows)
    assert len(records) == 2
    assert {item.metric_code for item in records} == {"systolic_bp", "diastolic_bp"}
    assert records[0].measurement_context["file_id"] == str(file_id)


async def test_upload_records_admission_status(client, auth, session) -> None:
    data = await upload(client, auth)
    asset = await session.get(FileAsset, uuid.UUID(data["id"]))
    assert asset is not None
    assert asset.admission_status == "passed"


async def test_upload_with_fake_signature_is_rejected(client, auth, session) -> None:
    files = {"file": ("report.pdf", b"not a real pdf", "application/pdf")}
    response = await client.post("/api/v1/profiles/me/documents", files=files, headers=auth)
    assert response.status_code == 400
    assert response.json()["code"] == "FILE_REJECTED"

    user_id = await session.scalar(select(User.id).where(User.username == auth["username"]))
    rows = await session.scalars(select(FileAsset).where(FileAsset.user_id == user_id))
    assert list(rows) == []


def _make_docx_bytes(lines: list[str]) -> bytes:
    import docx

    document = docx.Document()
    for line in lines:
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


async def test_upload_docx_is_accepted_and_parsed(client, auth) -> None:
    files = {
        "file": (
            "report.docx",
            _make_docx_bytes(["本次血压 146/92 mmHg", "空腹血糖 6.4 mmol/L"]),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    }
    response = await client.post("/api/v1/profiles/me/documents", files=files, headers=auth)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    # 上传只存原件，识别要另外触发
    assert data["parse_status"] == "pending"

    parsed = await client.post(f"/api/v1/profiles/me/documents/{data['id']}/reparse", headers=auth, json={})
    assert parsed.status_code == 200, parsed.text
    assert parsed.json()["data"]["parse_status"] == "parsed"


async def test_apply_profile_fields_writes_profile(client, auth, session) -> None:
    data = await upload(client, auth)
    file_id = uuid.UUID(data["id"])
    asset = await session.get(FileAsset, file_id)
    asset.parsed_payload = {
        "fields": [],
        "profile_fields": [
            {"field_key": "height_cm", "value": "172", "raw": "身高 172cm"},
            {"field_key": "weight_kg", "value": "68", "raw": "体重 68kg"},
        ],
    }
    await session.commit()

    body = {"metric_codes": [], "profile_keys": ["height_cm", "weight_kg"]}
    first = await client.post(f"/api/v1/profiles/me/documents/{file_id}/apply", json=body, headers=auth)
    assert first.status_code == 200, first.text
    assert first.json()["data"]["profile_applied"] == 2

    profile = await client.get("/api/v1/profiles/me", headers=auth)
    profile_data = profile.json()["data"]
    assert profile_data["height_cm"] == 172.0
    assert profile_data["weight_kg"] == 68.0


async def test_apply_rejects_profile_key_not_in_payload(client, auth) -> None:
    data = await upload(client, auth)
    response = await client.post(
        f"/api/v1/profiles/me/documents/{data['id']}/apply",
        json={"metric_codes": [], "profile_keys": ["occupation"]},
        headers=auth,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_HEALTH_DATA"


async def test_apply_requires_at_least_one_selection(client, auth) -> None:
    data = await upload(client, auth)
    response = await client.post(
        f"/api/v1/profiles/me/documents/{data['id']}/apply",
        json={"metric_codes": [], "profile_keys": []},
        headers=auth,
    )
    assert response.status_code == 422
