"""后台知识库管理：权限、字段校验、停用语义、删除与审计。

这个面板让管理员不登录服务器、不改数据库就能维护 knowledge/*.md。
风险点有三个：普通用户能不能绕过前端直接打接口、写文件的入参是否被约束住、
以及「停用」是否真的把资料挡在检索之外（只改台账不改索引就是假停用）。
"""

import os
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.db.models import KnowledgeSource, SecurityAuditLog
from app.tools.knowledge_base.retriever import KeywordRetriever, reload_retriever
from tests.helpers import register_user

ADMIN_CODE = "test-admin-code"
PASSWORD = "demo12345"

BODY = "## 测量要点\n\n家庭自测血压应在安静状态下坐位休息五分钟后测量，连续测量两次取平均值。"


@pytest_asyncio.fixture(autouse=True)
async def _cleanup_knowledge_ledger():
    """测试库与仓库共用 sqlite，退出时把本模块造的台账删掉。

    这些行没有对应的真实文件，留着会让 test_knowledge_sources 的「行数 == 文件数」断言失真。
    """
    yield
    from app.db.session import SessionLocal

    real = {path.stem for path in Path(os.environ["KNOWLEDGE_DIR"]).glob("*.md")}
    async with SessionLocal() as db:
        rows = list(await db.scalars(select(KnowledgeSource)))
        for row in rows:
            if row.source_id not in real:
                await db.delete(row)
        await db.commit()


def _name() -> str:
    return f"u{uuid.uuid4().hex[:10]}"


def _admin_headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _admin(client, monkeypatch):
    """把注册码临时打开，注册一个真管理员，返回 (token, headers)。"""
    monkeypatch.setattr(
        "app.services.auth_service.get_settings",
        lambda: type("S", (), {"admin_registration_code": ADMIN_CODE})(),
    )
    username = _name()
    response = await register_user(
        client, username, PASSWORD, role="admin", admin_code=ADMIN_CODE
    )
    assert response.status_code == 200, response.text
    tokens = response.json()["data"]
    return tokens, _admin_headers(tokens)


@pytest.fixture
def knowledge_dir(tmp_path, monkeypatch) -> Path:
    """把知识目录指到临时目录，写文件不污染仓库内的 knowledge/。"""
    directory = tmp_path / "knowledge"
    directory.mkdir()
    monkeypatch.setattr(
        "app.services.knowledge_service._directory", lambda: directory
    )
    return directory


# ---------- 权限 ----------


async def test_knowledge_management_requires_login(client) -> None:
    assert (await client.get("/api/v1/admin/knowledge/sources")).status_code == 401
    assert (await client.post("/api/v1/admin/knowledge/sources", json={})).status_code == 401


async def test_regular_user_cannot_manage_knowledge(client, auth) -> None:
    assert (
        await client.get("/api/v1/admin/knowledge/sources", headers=auth)
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/admin/knowledge/sources",
            headers=auth,
            json={"source_id": "KB_X", "title": "x", "body": BODY},
        )
    ).status_code == 403


# ---------- 历史资料按文件头编号定位 ----------


async def test_detail_finds_file_by_metadata_source_id(client, monkeypatch, knowledge_dir) -> None:
    """仓库里的 md 文件名与 source_id 不同，编辑资料不能因此报「资料不存在」。"""
    _, headers = await _admin(client, monkeypatch)
    (knowledge_dir / "hypertension_named_title.md").write_text(
        "---\n"
        "source_id: KB_CN_HYPERTENSION_CUSTOM\n"
        "title: 高血压指南\n"
        "issuing_org: 测试机构\n"
        "document_type: guideline\n"
        "version: '2024'\n"
        "effective_status: active\n"
        "dimensions: [cardiovascular]\n"
        "---\n\n"
        "## 测量\n\n"
        + BODY,
        encoding="utf-8",
    )

    response = await client.get(
        "/api/v1/admin/knowledge/sources/KB_CN_HYPERTENSION_CUSTOM", headers=headers
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["source_id"] == "KB_CN_HYPERTENSION_CUSTOM"
    assert data["body"].startswith("## 测量")


# ---------- 导入已切分的 Markdown ----------


async def test_import_markdown_with_front_matter(client, monkeypatch, session, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    content = (
        "---\n"
        "source_id: KB_IMPORT_HYPER\n"
        "title: 导入的高血压资料\n"
        "issuing_org: 测试机构\n"
        "document_type: guideline\n"
        "effective_status: active\n"
        "dimensions: [cardiovascular]\n"
        "---\n\n"
        "## 测量要点\n\n"
        "家庭自测血压应在安静状态下坐位休息五分钟，连续测量两次取平均值。"
    ).encode()

    response = await client.post(
        "/api/v1/admin/knowledge/import",
        headers=headers,
        files={"file": ("hypertension.md", content, "text/markdown")},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["source_id"] == "KB_IMPORT_HYPER"
    assert (knowledge_dir / "KB_IMPORT_HYPER.md").is_file()

    detail = await client.get("/api/v1/admin/knowledge/sources/KB_IMPORT_HYPER", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["sections"][0]["chapter"] == "测量要点"


async def test_import_markdown_without_front_matter_uses_filename(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    content = "## 饮食\n\n每天蔬菜三百到五百克，主食一半换成全谷物，少喝含糖饮料，规律三餐并控制总能量。".encode()

    response = await client.post(
        "/api/v1/admin/knowledge/import",
        headers=headers,
        files={"file": ("diet_note.md", content, "text/markdown")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["source_id"] == "diet_note"


async def test_import_rejects_non_markdown(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    response = await client.post(
        "/api/v1/admin/knowledge/import",
        headers=headers,
        files={"file": ("note.txt", b"plain text", "text/plain")},
    )
    assert response.status_code == 422
    assert "md" in response.json()["message"]


async def test_import_conflict_keeps_existing_file(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    (knowledge_dir / "KB_DUP.md").write_text(
        "---\nsource_id: KB_DUP\ntitle: 已存在\n---\n\n" + BODY, encoding="utf-8"
    )
    content = "---\nsource_id: KB_DUP\ntitle: 重复\n---\n\n" + BODY
    response = await client.post(
        "/api/v1/admin/knowledge/import",
        headers=headers,
        files={"file": ("KB_DUP.md", content.encode(), "text/markdown")},
    )
    assert response.status_code == 409
    assert "已经存在" in response.json()["message"]


# ---------- 新建 ----------


async def test_create_writes_file_and_ledger(client, monkeypatch, session, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)

    response = await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={
            "source_id": "KB_TEST_CREATE",
            "title": "测试资料",
            "issuing_org": "测试机构",
            "document_type": "guideline",
            "effective_status": "active",
            "dimensions": ["cardiovascular"],
            "body": BODY,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["source_id"] == "KB_TEST_CREATE"
    assert data["title"] == "测试资料"

    # 文件真的落盘，且能被检索器读回来
    target = knowledge_dir / "KB_TEST_CREATE.md"
    assert target.is_file()
    assert target.read_text(encoding="utf-8").startswith("---")

    row = await session.get(KnowledgeSource, "KB_TEST_CREATE")
    assert row is not None
    assert row.effective_status == "active"


async def test_create_rejects_bad_source_id(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    bad = await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={"source_id": "1bad", "title": "x", "body": BODY},
    )
    assert bad.status_code == 422


async def test_create_rejects_short_body(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    short = await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={"source_id": "KB_SHORT", "title": "x", "body": "太短"},
    )
    # pydantic min_length=40 直接拦在入口
    assert short.status_code == 422


async def test_create_rejects_duplicate(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    payload = {"source_id": "KB_DUP", "title": "x", "body": BODY}
    first = await client.post("/api/v1/admin/knowledge/sources", headers=headers, json=payload)
    assert first.status_code == 200, first.text
    second = await client.post("/api/v1/admin/knowledge/sources", headers=headers, json=payload)
    assert second.status_code == 409


async def test_create_rejects_frontmatter_break(client, monkeypatch, knowledge_dir) -> None:
    """标题里塞 `---` 会把文件头的分隔符切断，读回来元数据错位。"""
    _, headers = await _admin(client, monkeypatch)
    response = await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={"source_id": "KB_BREAK", "title": "标题---注入", "body": BODY},
    )
    assert response.status_code == 422


# ---------- 列表 / 详情 ----------


async def test_list_and_detail(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={
            "source_id": "KB_LISTED",
            "title": "列表示例",
            "dimensions": ["sleep"],
            "body": BODY,
        },
    )

    listed = await client.get("/api/v1/admin/knowledge/sources", headers=headers)
    assert listed.status_code == 200
    data = listed.json()["data"]
    # 仓库自带语料也在库里，不按总数断言，只认自己刚建的那条
    ids = {item["source_id"] for item in data["items"]}
    assert "KB_LISTED" in ids
    assert data["total"] == len(data["items"])

    detail = await client.get("/api/v1/admin/knowledge/sources/KB_LISTED", headers=headers)
    assert detail.status_code == 200
    body = detail.json()["data"]
    assert body["meta"]["title"] == "列表示例"
    assert body["body"].strip()
    assert body["indexable_chunks"] >= 1


async def test_detail_missing_returns_404(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    response = await client.get(
        "/api/v1/admin/knowledge/sources/KB_NOPE", headers=headers
    )
    assert response.status_code == 404


# ---------- 停用语义 ----------


async def test_archived_source_leaves_index(client, monkeypatch, knowledge_dir) -> None:
    """停用后文件还在，但检索器不该再命中它。"""
    _, headers = await _admin(client, monkeypatch)
    await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={
            "source_id": "KB_ARCHIVE",
            "title": "家庭血压测量",
            "dimensions": ["cardiovascular"],
            "body": "## 测量要点\n\n家庭自测血压应在安静状态下坐位休息五分钟后测量，连续测量两次取平均值，记录收缩压与舒张压。",
        },
    )

    # 停用前能命中「家庭血压」
    active = KeywordRetriever(knowledge_dir)
    assert any(chunk.source_id == "KB_ARCHIVE" for chunk in active._chunks)

    updated = await client.patch(
        "/api/v1/admin/knowledge/sources/KB_ARCHIVE",
        headers=headers,
        json={"effective_status": "archived"},
    )
    assert updated.status_code == 200, updated.text

    # 文件仍在，但重建索引后不再包含该资料的切片
    assert (knowledge_dir / "KB_ARCHIVE.md").is_file()
    archived = KeywordRetriever(knowledge_dir)
    assert not any(chunk.source_id == "KB_ARCHIVE" for chunk in archived._chunks)

    # 端点重建后持有的是这份新索引
    reload_retriever()


# ---------- 更新正文 ----------


async def test_update_body_only(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={"source_id": "KB_UPDATE", "title": "原标题", "body": BODY},
    )

    new_body = "## 新章节\n\n这是一段全新的正文内容，长度足够通过四十个字的校验，用来验证正文可以单独更新。"
    response = await client.patch(
        "/api/v1/admin/knowledge/sources/KB_UPDATE",
        headers=headers,
        json={"body": new_body},
    )
    assert response.status_code == 200, response.text

    detail = await client.get(
        "/api/v1/admin/knowledge/sources/KB_UPDATE", headers=headers
    )
    text = detail.json()["data"]["body"]
    assert "新章节" in text
    # 标题没传，保持原样
    assert detail.json()["data"]["meta"]["title"] == "原标题"


# ---------- 删除 ----------


async def test_delete_removes_file_and_ledger(client, monkeypatch, session, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={"source_id": "KB_DELETE", "title": "待删除", "body": BODY},
    )
    assert (knowledge_dir / "KB_DELETE.md").is_file()

    response = await client.delete(
        "/api/v1/admin/knowledge/sources/KB_DELETE", headers=headers
    )
    assert response.status_code == 200
    assert not (knowledge_dir / "KB_DELETE.md").exists()
    assert await session.get(KnowledgeSource, "KB_DELETE") is None


async def test_delete_missing_returns_404(client, monkeypatch, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    response = await client.delete(
        "/api/v1/admin/knowledge/sources/KB_GHOST", headers=headers
    )
    assert response.status_code == 404


# ---------- 审计 ----------


async def test_write_operations_are_audited(client, monkeypatch, session, knowledge_dir) -> None:
    _, headers = await _admin(client, monkeypatch)
    await client.post(
        "/api/v1/admin/knowledge/sources",
        headers=headers,
        json={"source_id": "KB_AUDIT", "title": "审计用例", "body": BODY},
    )

    rows = await session.scalars(
        select(SecurityAuditLog).where(
            SecurityAuditLog.action == "create_knowledge_source",
            SecurityAuditLog.resource_id == "KB_AUDIT",
        )
    )
    entries = list(rows)
    assert entries, "新建资料要留审计"
    assert entries[0].result == "success"
