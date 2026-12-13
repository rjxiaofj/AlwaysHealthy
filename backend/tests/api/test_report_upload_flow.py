"""报告中心：先上传、后识别、再分析，三步分开。

原来的问题：上传请求里串着解析，一份 PDF 跑模型三十秒，前端等到超时提示「上传失败」，
其实文件已经落盘了。用户重复传，库里积一堆重复文件。

现在拆成三步：
1. 上传只做准入与落盘，立即返回 `parse_status='pending'`；
2. 用户点「AI 识别」，解析结果写回文件（`file_assets.parsed_payload`）；
3. 用户点「生成分析」，汇总所有已识别字段交给模型，结果落 `report_records.ai_analysis` 并保留。
"""

import io
import uuid

from pypdf import PdfWriter
from sqlalchemy import select

from app.db.models import FileAsset, ReportRecord
from tests.helpers import register_user


def blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


async def make_record(client, auth) -> str:
    response = await client.post(
        "/api/v1/reports/records",
        headers=auth,
        json={"title": "体检资料", "record_date": "2026-12-13"},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["id"]


async def upload_file(client, auth, record_id: str, name: str = "report.pdf") -> dict:
    response = await client.post(
        f"/api/v1/reports/records/{record_id}/files",
        headers=auth,
        files={"file": (name, blank_pdf(), "application/pdf")},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_upload_returns_immediately_without_parsing(client, auth) -> None:
    """上传只落盘。状态是 pending，不是等模型跑完的 parsed。"""
    record_id = await make_record(client, auth)
    data = await upload_file(client, auth, record_id)

    assert data["parse_status"] == "pending"
    assert data["parse_message"] is None

    detail = (await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)).json()["data"]
    assert detail["file_count"] == 1
    assert detail["files"][0]["parse_status"] == "pending"
    assert detail["parse_summary"] == "全部待识别"


async def test_parse_is_separate_step(client, auth) -> None:
    """识别是显式的一步动作，结果写回文件本身。"""
    record_id = await make_record(client, auth)
    data = await upload_file(client, auth, record_id)

    response = await client.post(
        f"/api/v1/reports/records/{record_id}/files/{data['id']}/parse",
        headers=auth,
        json={},
    )
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    # 空白 PDF 没有文字层，识别结论是 unsupported，但状态不能再是 pending
    assert result["parse_status"] in ("unsupported", "parsed", "failed")
    assert result["parse_status"] != "pending"

    detail = (await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)).json()["data"]
    assert detail["files"][0]["parse_status"] == result["parse_status"]


async def test_parse_requires_ownership(client, auth) -> None:
    """别人的记录不能触发识别。"""
    record_id = await make_record(client, auth)
    data = await upload_file(client, auth, record_id)

    other = await register_user(client, f"u{uuid.uuid4().hex[:8]}")
    other_headers = {"Authorization": f"Bearer {other.json()['data']['access_token']}"}
    response = await client.post(
        f"/api/v1/reports/records/{record_id}/files/{data['id']}/parse",
        headers=other_headers,
        json={},
    )
    assert response.status_code == 404


async def test_analyze_rejects_empty_record(client, auth) -> None:
    """一条记录连文件都没有时，不该拿空数据去跑模型。"""
    record_id = await make_record(client, auth)
    response = await client.post(f"/api/v1/reports/records/{record_id}/analyze", headers=auth, json={})
    assert response.status_code == 409
    assert "还没有文件" in response.json()["message"]


async def test_analyze_rejects_when_nothing_parsed(client, auth) -> None:
    """文件都还停在 pending 时，先让用户去点识别。"""
    record_id = await make_record(client, auth)
    await upload_file(client, auth, record_id)

    response = await client.post(f"/api/v1/reports/records/{record_id}/analyze", headers=auth, json={})
    assert response.status_code == 409
    assert "识别" in response.json()["message"]


async def test_analysis_is_persisted_and_reused(client, auth, session) -> None:
    """分析结果要落库，第二次读记录直接拿到同一份，不重算。"""
    record_id = await make_record(client, auth)
    data = await upload_file(client, auth, record_id)
    await client.post(f"/api/v1/reports/records/{record_id}/files/{data['id']}/parse", headers=auth, json={})

    # 测试环境没有模型密钥，直接写一份分析结果，验证读写链路
    record = await session.get(ReportRecord, uuid.UUID(record_id))
    from datetime import datetime, timezone

    record.ai_analysis = {
        "summary": "本次资料共识别 2 项指标，血压偏高。",
        "sections": [{"heading": "需要关注", "paragraphs": ["收缩压 150 mmHg 高于常见参考范围。"], "items": []}],
        "metric_count": 2,
    }
    record.ai_analyzed_at = datetime.now(timezone.utc)
    await session.commit()

    detail = (await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)).json()["data"]
    assert detail["ai_analysis"]["summary"] == "本次资料共识别 2 项指标，血压偏高。"
    assert detail["ai_analysis"]["sections"][0]["heading"] == "需要关注"
    assert detail["ai_analyzed_at"] is not None

    # 再读一次还是同一份，说明读的是存的快照
    again = (await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)).json()["data"]
    assert again["ai_analysis"] == detail["ai_analysis"]


async def test_clear_analysis_keeps_files(client, auth, session) -> None:
    """清除分析只清分析，文件与识别结果都留着。"""
    record_id = await make_record(client, auth)
    data = await upload_file(client, auth, record_id)
    await client.post(f"/api/v1/reports/records/{record_id}/files/{data['id']}/parse", headers=auth, json={})

    record = await session.get(ReportRecord, uuid.UUID(record_id))
    record.ai_analysis = {"summary": "旧的", "sections": []}
    await session.commit()

    response = await client.delete(f"/api/v1/reports/records/{record_id}/analyze", headers=auth)
    assert response.status_code == 200, response.text

    detail = (await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)).json()["data"]
    assert detail["ai_analysis"] is None
    assert detail["file_count"] == 1
    assert detail["files"][0]["parse_status"] != "pending"


async def test_analysis_survives_file_reparse(client, auth, session) -> None:
    """重新识别文件不该把已有分析冲掉。分析是记录级快照，只有用户点重新生成才变。"""
    record_id = await make_record(client, auth)
    data = await upload_file(client, auth, record_id)
    record = await session.get(ReportRecord, uuid.UUID(record_id))
    record.ai_analysis = {"summary": "保留我", "sections": []}
    await session.commit()

    await client.post(f"/api/v1/reports/records/{record_id}/files/{data['id']}/parse", headers=auth, json={})

    detail = (await client.get(f"/api/v1/reports/records/{record_id}", headers=auth)).json()["data"]
    assert detail["ai_analysis"]["summary"] == "保留我"


async def test_parse_result_written_to_file_asset(client, auth, session) -> None:
    """识别结果必须落到 file_assets，之后要分析直接取，不重跑模型。"""
    record_id = await make_record(client, auth)
    data = await upload_file(client, auth, record_id)
    await client.post(f"/api/v1/reports/records/{record_id}/files/{data['id']}/parse", headers=auth, json={})

    asset = await session.get(FileAsset, uuid.UUID(data["id"]))
    assert asset is not None
    assert asset.parse_status != "pending"
    assert isinstance(asset.parsed_payload, dict)
    assert "fields" in asset.parsed_payload
    assert "profile_fields" in asset.parsed_payload
