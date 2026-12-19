"""红队修复 2 号小队：后台管理、运行时配置、知识库与文件解析加固的回归用例。"""

import io
import json
import os
import uuid
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.core import runtime_config
from app.core.config import get_settings
from app.core.exceptions import InvalidHealthData
from app.db.models import FileAsset, KnowledgeSource
from app.integrations import chroma_client
from app.integrations import llm_client
from app.services import admin_service, document_parser, file_service, knowledge_service
from app.tools.knowledge_base.retriever import KeywordRetriever, load_document
from tests.helpers import collect_events, new_conversation, register_user

ADMIN_CODE = "test-admin-code"
PASSWORD = "demo12345"

BODY = "## 测量要点\n\n家庭自测血压应在安静状态下坐位休息五分钟后测量，连续测量两次取平均值。"

GOOD_DOC = (
    "---\n"
    "source_id: KB_RT_GOOD\n"
    "title: 测试资料\n"
    "issuing_org: 测试机构\n"
    "document_type: guideline\n"
    "issue_date: null\n"
    "effective_status: active\n"
    "dimensions: [lifestyle]\n"
    "---\n\n"
    "## 一节\n\n"
    "每天蔬菜不少于三百克，主食一半换成全谷物，规律三餐并控制总能量。\n"
)


@pytest_asyncio.fixture(autouse=True)
async def _cleanup_created_rows():
    yield
    from app.db.session import SessionLocal

    try:
        async with SessionLocal() as db:
            await db.execute(delete(KnowledgeSource).where(KnowledgeSource.source_id.like("KB_RT_%")))
            await db.commit()
    except Exception:
        # 纯单元用例不启动 app，表还没建时没有需要清理的台账行
        pass


@pytest.fixture
def knowledge_dir(tmp_path, monkeypatch) -> Path:
    directory = tmp_path / "knowledge"
    directory.mkdir()
    monkeypatch.setattr("app.services.knowledge_service._directory", lambda: directory)
    return directory


def _name() -> str:
    return f"u{uuid.uuid4().hex[:10]}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _admin(client, monkeypatch):
    monkeypatch.setattr(
        "app.services.auth_service.get_settings",
        lambda: type("S", (), {"admin_registration_code": ADMIN_CODE})(),
    )
    response = await register_user(client, _name(), PASSWORD, role="admin", admin_code=ADMIN_CODE)
    assert response.status_code == 200, response.text
    return _headers(response.json()["data"])


def _png() -> bytes:
    return bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000d4944415478da6360000002000100ffff03000006000557bfabd40000000049454e44ae426082"
    )


def _blank_pdf() -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


# ---------- 知识库 source_id 路径遍历与 Windows 保留名 ----------


def test_validate_source_id_rejects_traversal_and_reserved_names() -> None:
    for bad in ("../EVIL", "CON", "con", "PRN", "AUX", "NUL", "COM1", "LPT9", "a/b", "a.b"):
        with pytest.raises(InvalidHealthData):
            knowledge_service._validate_source_id(bad)
    assert knowledge_service._validate_source_id("KB_CN_DIETARY_2022") == "KB_CN_DIETARY_2022"


def test_find_path_never_escapes_knowledge_directory(knowledge_dir: Path) -> None:
    outside = knowledge_dir.parent / "OUTSIDE.md"
    outside.write_text(GOOD_DOC, encoding="utf-8")
    assert knowledge_service._find_path("../OUTSIDE") is None
    assert knowledge_service._find_path("..\\OUTSIDE") is None


async def test_knowledge_api_rejects_path_traversal_and_windows_reserved(
    client, monkeypatch, knowledge_dir
) -> None:
    headers = await _admin(client, monkeypatch)
    with pytest.raises(InvalidHealthData):
        knowledge_service.detail_of("../EVIL")
    for bad_id in ("../EVIL", "CON", "aux", "NUL", "COM1"):
        created = await client.post(
            "/api/v1/admin/knowledge/sources",
            headers=headers,
            json={"source_id": bad_id, "title": "x", "body": BODY},
        )
        assert created.status_code == 422, bad_id
    for reserved in ("CON", "aux", "NUL", "COM1"):
        detail = await client.get(f"/api/v1/admin/knowledge/sources/{reserved}", headers=headers)
        assert detail.status_code == 422, reserved


# ---------- 知识库 frontmatter 投毒、URL 白名单、损坏回滚 ----------


async def test_applicable_population_and_original_url_guards(client, monkeypatch, knowledge_dir) -> None:
    headers = await _admin(client, monkeypatch)

    poisoned = await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={
            "source_id": "KB_RT_POP",
            "title": "人群注入",
            "applicable_population": "adult---injected",
            "body": BODY,
        },
    )
    assert poisoned.status_code == 422

    for bad_url in (
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "http://example.com/a b",
    ):
        response = await client.post(
            "/api/v1/admin/knowledge/sources",
            headers=headers,
            json={"source_id": "KB_RT_URL", "title": "链接", "original_url": bad_url, "body": BODY},
        )
        assert response.status_code == 422, bad_url

    valid = await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={
            "source_id": "KB_RT_URL_OK",
            "title": "正常链接",
            "original_url": "HTTPS://Example.com/guide",
            "body": BODY,
        },
    )
    assert valid.status_code == 200, valid.text
    detail = await client.get("/api/v1/admin/knowledge/sources/KB_RT_URL_OK", headers=headers)
    assert detail.json()["data"]["meta"]["original_url"] == "https://Example.com/guide"


async def test_update_source_rolls_back_when_sync_fails(
    client, monkeypatch, session, knowledge_dir
) -> None:
    created = await knowledge_service.create_source(
        session,
        {"source_id": "KB_RT_ROLLBACK", "title": "原标题", "body": BODY},
    )
    assert created["source_id"] == "KB_RT_ROLLBACK"
    target = knowledge_dir / "KB_RT_ROLLBACK.md"
    original = target.read_text(encoding="utf-8")

    async def boom(*_args, **_kwargs):
        raise RuntimeError("sync failed")

    monkeypatch.setattr(knowledge_service, "_sync_one", boom)
    with pytest.raises(RuntimeError):
        await knowledge_service.update_source(session, "KB_RT_ROLLBACK", {"title": "被改坏了"})
    assert target.read_text(encoding="utf-8") == original


async def test_corrupted_knowledge_file_is_skipped_without_crashing(
    session, knowledge_dir: Path
) -> None:
    good = knowledge_dir / "good.md"
    good.write_text(GOOD_DOC, encoding="utf-8")
    broken = knowledge_dir / "broken.md"
    broken.write_text("---\nsource_id: [unclosed\ntitle: x\n---\n\n正文", encoding="utf-8")

    with pytest.raises(ValueError):
        load_document(broken)

    changed = await knowledge_service.sync_sources(session)
    assert changed >= 1
    retriever = KeywordRetriever(knowledge_dir)
    assert any(chunk.source_id == "KB_RT_GOOD" for chunk in retriever._chunks)


def test_retriever_load_document_ignores_dashes_in_body(tmp_path: Path) -> None:
    path = tmp_path / "body_dash.md"
    path.write_text(
        "---\n"
        "source_id: KB_RT_DASH\n"
        "title: 带分隔线的正文\n"
        "dimensions: [lifestyle]\n"
        "---\n\n"
        "## 一节\n\n第一段内容足够长用来进入索引。\n\n---\n\n第二段内容也足够长。\n",
        encoding="utf-8",
    )
    meta, body = load_document(path)
    assert meta["source_id"] == "KB_RT_DASH"
    assert "第二段内容也足够长" in body


# ---------- 向量通道同步清理过期切片 ----------


class _FakeVectorCollection:
    def __init__(self, entries: list[tuple[str, dict, str]]):
        self._entries = entries
        self.deleted: list[str] = []
        self.added: list[str] = []

    def count(self) -> int:
        return len(self._entries)

    def get(self, include=None):
        return {
            "ids": [item[0] for item in self._entries],
            "metadatas": [item[1] for item in self._entries],
            "documents": [item[2] for item in self._entries],
        }

    def delete(self, ids):
        self.deleted.extend(ids)
        self._entries = [item for item in self._entries if item[0] not in set(ids)]

    def add(self, ids, embeddings, documents, metadatas):
        self.added.extend(ids)
        for chunk_id, doc, meta in zip(ids, documents, metadatas):
            self._entries.append((chunk_id, meta, doc))


def test_vector_sync_deletes_stale_and_replaces_changed_sources(tmp_path: Path) -> None:
    doc = tmp_path / "changed.md"
    doc.write_text(GOOD_DOC, encoding="utf-8")

    fake = _FakeVectorCollection(
        [
            ("KB_STALE#0", {"source_id": "KB_STALE"}, "旧资料"),
            ("KB_RT_GOOD#0", {"source_id": "KB_RT_GOOD"}, "已经改过的旧正文"),
        ]
    )
    retriever = chroma_client.VectorRetriever.__new__(chroma_client.VectorRetriever)
    retriever.directory = tmp_path
    retriever.collection = fake
    retriever._encode = lambda texts: [[0.0] * 4 for _ in texts]

    retriever._sync()

    assert "KB_STALE#0" in fake.deleted
    assert "KB_RT_GOOD#0" in fake.deleted
    assert any(meta.get("source_id") == "KB_RT_GOOD" for meta in fake.get()["metadatas"])
    assert fake.added


def test_vector_sync_clears_collection_when_disk_is_empty(tmp_path: Path) -> None:
    fake = _FakeVectorCollection([("KB_OLD#0", {"source_id": "KB_OLD"}, "旧")])
    retriever = chroma_client.VectorRetriever.__new__(chroma_client.VectorRetriever)
    retriever.directory = tmp_path
    retriever.collection = fake
    retriever._encode = lambda texts: [[0.0] * 4 for _ in texts]

    retriever._sync()

    assert fake.deleted == ["KB_OLD#0"]
    assert fake.count() == 0


# ---------- 运行时 base_url SSRF 与模型 id 校验 ----------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/v1",
        "http://localhost:8000/v1",
        "http://foo.localhost/v1",
        "http://metadata.internal/v1",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.1/v1",
        "http://172.16.1.1/v1",
        "http://192.168.1.1/v1",
        "http://[::1]/v1",
        "http://[::ffff:127.0.0.1]/v1",
        "http://user:pass@example.com/v1",
        "ftp://example.com/v1",
    ],
)
def test_runtime_blocks_ssrf_base_urls(url: str, monkeypatch) -> None:
    monkeypatch.delenv("ALLOW_PRIVATE_LLM_BASE_URL", raising=False)
    with pytest.raises(ValueError):
        runtime_config.validate_model_patch({"model": "m", "base_url": url})


def test_runtime_private_base_url_needs_explicit_flag_and_metadata_always_blocked(monkeypatch) -> None:
    with pytest.raises(ValueError):
        runtime_config.validate_agent_patch({"base_url": "http://192.168.1.10:8080/v1"})

    monkeypatch.setenv("ALLOW_PRIVATE_LLM_BASE_URL", "true")
    assert runtime_config.validate_agent_patch({"base_url": "http://192.168.1.10:8080/v1"})
    assert runtime_config.validate_agent_patch({"base_url": "http://127.0.0.1:8000/v1"})
    with pytest.raises(ValueError):
        runtime_config.validate_agent_patch({"base_url": "http://169.254.169.254/latest"})
    assert runtime_config.validate_agent_patch({"base_url": "https://1.1.1.1/v1"})


def test_runtime_model_id_validation() -> None:
    for bad_id in ("bad id", "../evict", "id/with/slash", "x" * 65, ""):
        with pytest.raises(ValueError):
            runtime_config.create_model({"id": bad_id, "model": "gpt-4o"})
    with pytest.raises(ValueError):
        runtime_config.update_model("", {"label": "x"})
    with pytest.raises(ValueError):
        runtime_config.update_model("../x", {"label": "x"})

    created = runtime_config.create_model({"id": "model.1_ok-2", "model": "m"})
    assert created["id"] == "model.1_ok-2"
    assert runtime_config.update_model("model.1_ok-2", {"label": "改过"})["label"] == "改过"


async def test_llm_client_disables_redirects(monkeypatch) -> None:
    captured: list[dict] = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, *_args, **_kwargs):
            return FakeResponse()

    runtime_config.create_model(
        {"id": "rt-llm", "model": "m", "api_key": "k", "base_url": "https://1.1.1.1/v1"}
    )
    monkeypatch.setattr(llm_client.httpx, "AsyncClient", FakeAsyncClient)
    result = await llm_client.LLMClient().complete("sys", "user")
    assert result == "ok"
    assert captured and captured[0].get("follow_redirects") is False


# ---------- 后台模型 CRUD 审计、CSV 注入、日期与管理员护栏 ----------


async def test_model_crud_audited_and_exportable(client, monkeypatch) -> None:
    headers = await _admin(client, monkeypatch)
    base = {"id": "rt-model", "label": "RT", "model": "m", "base_url": "https://1.1.1.1/v1"}
    assert (await client.post("/api/v1/admin/models", headers=headers, json=base)).status_code == 200
    assert (
        await client.patch("/api/v1/admin/models/rt-model", headers=headers, json={"label": "RT2"})
    ).status_code == 200
    assert (
        await client.post("/api/v1/admin/models/rt-model/activate", headers=headers, json={})
    ).status_code == 200

    listed = await client.get(
        "/api/v1/admin/audit-logs",
        headers=headers,
        params={"category": "runtime", "action": "create_model"},
    )
    items = listed.json()["data"]["items"]
    assert items and items[0]["action"] == "create_model"
    assert items[0]["action_label"] == "新增模型"

    exported = await client.get(
        "/api/v1/admin/audit-logs/export",
        headers=headers,
        params={"category": "runtime", "action": "create_model"},
    )
    text = exported.content.decode("utf-8-sig")
    assert "新增模型" in text
    assert "rt-model" in text

    assert (await client.delete("/api/v1/admin/models/rt-model", headers=headers)).status_code == 200


def test_csv_cell_neutralizes_formula_payloads() -> None:
    for raw in ("=CMD()", "+1+1", "-2+3", "@SUM(A1)", "\t=1+1", "\t@SUM", " =1+1", "  +cmd"):
        cell = admin_service._csv_cell(raw)
        assert cell.lstrip('"').startswith("'"), raw
    assert admin_service._csv_cell("=a,b").startswith("=\"") is False


async def test_admin_invalid_date_filter_returns_422(client, monkeypatch) -> None:
    headers = await _admin(client, monkeypatch)
    for bad in ("2024-1-01", "20240101", "2024-13-40", "not-a-date"):
        response = await client.get(
            "/api/v1/admin/audit-logs", headers=headers, params={"date_from": bad}
        )
        assert response.status_code == 422, bad
        assert "YYYY-MM-DD" in response.json()["message"]


async def test_second_admin_can_be_disabled_and_deleted(client, monkeypatch, session) -> None:
    from app.db.models import User
    from sqlalchemy import select

    headers = await _admin(client, monkeypatch)
    other_name = _name()
    other = await register_user(client, other_name, PASSWORD, role="admin", admin_code=ADMIN_CODE)
    assert other.status_code == 200, other.text
    target_id = await session.scalar(select(User.id).where(User.username == other_name))

    disabled = await client.patch(
        f"/api/v1/admin/users/{target_id}/status", headers=headers, json={"status": "disabled"}
    )
    assert disabled.status_code == 200, disabled.text
    enabled = await client.patch(
        f"/api/v1/admin/users/{target_id}/status", headers=headers, json={"status": "active"}
    )
    assert enabled.status_code == 200, enabled.text
    deleted = await client.delete(
        f"/api/v1/admin/users/{target_id}",
        headers=headers,
        params={"confirm_username": other_name},
    )
    assert deleted.status_code == 200, deleted.text


async def test_last_active_admin_guard_is_atomic(session) -> None:
    """仅剩一个启用中的管理员时，直接改库模拟并发场景也不能把他降权或停用。"""
    from app.db.models import User
    from sqlalchemy import update

    username = _name()
    user = User(username=username, password_hash="x", role="admin", status="active")
    session.add(user)
    await session.commit()
    await session.execute(update(User).where(User.id != user.id).values(role="user"))
    await session.commit()

    from types import SimpleNamespace

    actor = SimpleNamespace(id=uuid.uuid4())
    with pytest.raises(Exception, match="至少"):
        await admin_service.set_role(
            session, actor=actor, target_id=user.id, role="user", request_id="rt"
        )
    with pytest.raises(Exception, match="至少"):
        await admin_service.set_status(
            session, actor=actor, target_id=user.id, status="disabled", request_id="rt"
        )
    with pytest.raises(Exception, match="至少"):
        await admin_service.delete_user(
            session,
            actor=actor,
            target_id=user.id,
            confirm_username=username,
            request_id="rt",
        )
    refreshed = await session.get(User, user.id)
    assert refreshed is not None and refreshed.role == "admin" and refreshed.status == "active"


# ---------- 文件上传压缩炸弹、解析校验、预览头、聊天图片清理 ----------


def _zip_bomb_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", b"A" * 300_000)
    return buffer.getvalue()


async def test_office_zip_bomb_upload_rejected(client, auth) -> None:
    files = {
        "file": (
            "bomb.docx",
            _zip_bomb_bytes(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    }
    response = await client.post("/api/v1/profiles/me/documents", files=files, headers=auth)
    assert response.status_code == 422
    assert "压缩" in response.json()["message"] or "解压" in response.json()["message"]


async def test_office_invalid_zip_and_broken_pdf_rejected(client, auth) -> None:
    invalid_zip = {"file": ("fake.docx", b"PK\x03\x04not-a-zip", "application/octet-stream")}
    response = await client.post("/api/v1/profiles/me/documents", files=invalid_zip, headers=auth)
    assert response.status_code == 422

    broken_pdf = {
        "file": ("broken.pdf", b"%PDF-1.4\n" + b"garbage-payload" * 10, "application/pdf")
    }
    response = await client.post("/api/v1/profiles/me/documents", files=broken_pdf, headers=auth)
    assert response.status_code == 422


def test_document_parser_sanitizes_birth_date_and_occupation() -> None:
    def field(key: str, value: str):
        return document_parser._sanitize_profile({"key": key, "value": value, "raw": value})

    assert field("birth_date", "2999-01-01") is None
    assert field("birth_date", "2025-02-30") is None
    assert field("birth_date", "1899-12-31") is None
    assert field("birth_date", "1990-05-20") is not None
    occupation = field("occupation", "很长的职业" * 40)
    assert occupation is not None and len(occupation.value) == 64


async def test_apply_rejects_future_birth_date(client, auth, session) -> None:
    upload = await client.post(
        "/api/v1/profiles/me/documents",
        headers=auth,
        files={"file": ("report.pdf", _blank_pdf(), "application/pdf")},
    )
    assert upload.status_code == 200, upload.text
    file_id = uuid.UUID(upload.json()["data"]["id"])
    asset = await session.get(FileAsset, file_id)
    asset.parsed_payload = {
        "fields": [],
        "profile_fields": [
            {"field_key": "birth_date", "value": "2999-01-01", "raw": "出生日期 2999-01-01"}
        ],
    }
    await session.commit()
    response = await client.post(
        f"/api/v1/profiles/me/documents/{file_id}/apply",
        headers=auth,
        json={"metric_codes": [], "profile_keys": ["birth_date"]},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_HEALTH_DATA"


async def test_preview_response_sets_nosniff(client, auth) -> None:
    created = await client.post(
        "/api/v1/reports/records", headers=auth, json={"title": "预览用例"}
    )
    record_id = created.json()["data"]["id"]
    upload = await client.post(
        f"/api/v1/reports/records/{record_id}/files",
        headers=auth,
        files={"file": ("a.pdf", b"%PDF-1.4\n%test", "application/pdf")},
    )
    assert upload.status_code == 200, upload.text
    file_id = upload.json()["data"]["id"]
    preview = await client.get(f"/api/v1/files/{file_id}/preview", headers=auth)
    assert preview.status_code == 200
    assert preview.headers.get("x-content-type-options") == "nosniff"


async def test_chat_images_are_cleaned_after_stream(client, auth) -> None:
    directory = Path(get_settings().storage_dir) / "chat_images"
    before = set(directory.glob("*")) if directory.exists() else set()
    conversation_id = await new_conversation(client, auth)
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages/stream-with-images",
        headers=auth,
        data={"content": "帮我看下这张图"},
        files={"images": ("pic.png", io.BytesIO(_png()), "image/png")},
    )
    assert response.status_code == 200, response.text
    after = set(directory.glob("*")) if directory.exists() else set()
    assert after == before


async def test_chat_images_limit_four(client, auth) -> None:
    conversation_id = await new_conversation(client, auth)
    files = [("images", (f"p{i}.png", io.BytesIO(_png()), "image/png")) for i in range(5)]
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages/stream-with-images",
        headers=auth,
        data={"content": "看图"},
        files=files,
    )
    assert response.status_code == 400
    assert "最多" in response.json()["message"]


def test_cleanup_chat_images_refuses_outside_path(tmp_path: Path, monkeypatch) -> None:
    outside = tmp_path / "keep.txt"
    outside.write_text("keep", encoding="utf-8")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "storage"))
    get_settings.cache_clear()
    try:
        file_service.cleanup_chat_images([str(outside)])
        assert outside.exists()
    finally:
        get_settings.cache_clear()
