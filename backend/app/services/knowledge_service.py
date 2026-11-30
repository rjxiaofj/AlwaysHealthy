import hashlib
import os
import re
import secrets
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import Conflict, InvalidHealthData, NotFound
from app.core.logging import get_logger
from app.repositories import knowledge as knowledge_repo
from app.tools.knowledge_base.retriever import load_document, read_metadata

log = get_logger(__name__)

# 后台写入的 source_id 就是文件名主干，也是台账主键。只允许字母开头的字母数字下划线，
# 杜绝 `../`、空格、点号这些能跳出 knowledge 目录的写法
SOURCE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,63}$")
DOCUMENT_TYPES = ("guideline", "technical_guideline", "consensus", "standard", "review")
EFFECTIVE_STATUS = ("active", "archived")
# 档案维度受规则引擎约束，写错维度等于让资料永远检索不到
DIMENSIONS = ("cardiovascular", "metabolic", "sleep", "mental", "lifestyle", "common")

MIN_BODY = 40


async def sync_sources(session: AsyncSession) -> int:
    """把 knowledge 目录的元数据头同步成台账。启动时调用，按 source_id 幂等。

    台账只描述资料的出处与适用人群，正文仍从文件读。文件改了 checksum 才更新，
    这样 import_date 能反映最后一次实际改动的时间，而不是每次启动都刷新。
    """
    directory = _directory()
    if not directory.exists():
        return 0

    changed = 0
    for path in sorted(directory.glob("*.md")):
        try:
            meta = read_metadata(path)
        except ValueError as exc:
            # 后台写坏的文件不能拖垮整次启动，跳过并留日志
            log.warning("knowledge source skipped file=%s err=%s", path.name, exc)
            continue
        payload = {
            "title": meta.get("title") or path.stem,
            "issuing_org": meta.get("issuing_org") or "未标注",
            "document_type": meta.get("document_type") or "guideline",
            "version": str(meta.get("version", "")),
            "publish_date": _as_date(meta.get("publish_date")),
            "effective_status": meta.get("effective_status") or "active",
            "applicable_population": meta.get("applicable_population") or "adult",
            "dimensions": meta.get("dimensions") or [],
            "original_url": meta.get("original_url"),
            "checksum": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        if await knowledge_repo.upsert(session, meta["source_id"], payload):
            changed += 1

    await session.commit()
    if changed:
        log.info("knowledge sources synced changed=%s", changed)
    return changed


async def list_sources(session: AsyncSession) -> list[dict[str, Any]]:
    rows = await knowledge_repo.all_sources(session)
    return [knowledge_repo.as_dict(row) for row in rows]


def _as_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _directory() -> Path:
    return Path(get_settings().knowledge_dir)


def _path_of(source_id: str) -> Path:
    return _directory() / f"{source_id}.md"


def _reject_breaks(value: str, field: str) -> str:
    """文件头靠 `---` 分隔，元数据里出现这个串会把正文切走。"""
    text = (value or "").strip()
    if "---" in text:
        raise InvalidHealthData(f"{field} 不能包含连续三个短横线")
    return text


def _normalize(payload: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    for field in ("title", "issuing_org", "version", "license_note", "original_url"):
        value = payload.get(field)
        if value is None:
            if not partial:
                meta[field] = None
            continue
        meta[field] = _reject_breaks(str(value), field) or None

    if not partial or "document_type" in payload:
        document_type = payload.get("document_type") or "guideline"
        if document_type not in DOCUMENT_TYPES:
            raise InvalidHealthData(f"资料类型只能是 {'、'.join(DOCUMENT_TYPES)}")
        meta["document_type"] = document_type

    if not partial or "effective_status" in payload:
        status = payload.get("effective_status") or "active"
        if status not in EFFECTIVE_STATUS:
            raise InvalidHealthData("状态只能是 active 或 archived")
        meta["effective_status"] = status

    if not partial or "applicable_population" in payload:
        meta["applicable_population"] = str(payload.get("applicable_population") or "adult")

    if not partial or "publish_date" in payload:
        raw = payload.get("publish_date")
        if raw in (None, ""):
            meta["publish_date"] = None
        else:
            parsed = _as_date(raw)
            if parsed is None:
                raise InvalidHealthData("发布日期要写成 2024-08-01 这种格式")
            meta["publish_date"] = parsed

    if not partial or "dimensions" in payload:
        dimensions = payload.get("dimensions") or ["common"]
        unknown = [item for item in dimensions if item not in DIMENSIONS]
        if unknown:
            raise InvalidHealthData(f"维度只能是 {'、'.join(DIMENSIONS)}，收到 {'、'.join(unknown)}")
        meta["dimensions"] = list(dimensions)

    return meta


def _render(source_id: str, meta: dict[str, Any], body: str) -> str:
    header = {
        "source_id": source_id,
        "title": meta.get("title") or source_id,
        "issuing_org": meta.get("issuing_org") or "未标注",
        "document_type": meta.get("document_type") or "guideline",
        "version": str(meta.get("version") or ""),
        "publish_date": meta.get("publish_date"),
        "effective_status": meta.get("effective_status") or "active",
        "applicable_population": meta.get("applicable_population") or "adult",
        "dimensions": meta.get("dimensions") or ["common"],
        "original_url": meta.get("original_url"),
        "license_note": meta.get("license_note"),
        "page": None,
    }
    # 用 yaml.safe_dump 而不是手拼字符串：标题里有冒号、引号、井号时手拼会写出
    # 解释不了的 YAML，读回来的元数据就错位了
    block = yaml.safe_dump(header, allow_unicode=True, sort_keys=False, default_flow_style=False)
    return f"---\n{block}---\n\n{body.strip()}\n"


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / f".{secrets.token_hex(8)}.tmp"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def _validate_body(body: str) -> str:
    text = (body or "").strip()
    if len(text) < MIN_BODY:
        raise InvalidHealthData(f"正文至少 {MIN_BODY} 个字，太短的内容检索不到")
    return text


def _split_body(raw_body: str) -> list[dict[str, str]]:
    """按 `## ` 切章节，与检索器建 chunk 的规则保持一致，后台预览的就是索引的单位。"""
    text = raw_body.strip()
    if not text:
        return []
    sections: list[dict[str, str]] = []
    for block in re.split(r"\n##\s+", "\n" + text):
        block = block.strip()
        if not block:
            continue
        lines = block.splitlines()
        chapter = lines[0].strip() if len(lines) > 1 else "概述"
        content = "\n".join(lines[1:]).strip() if len(lines) > 1 else block
        sections.append({"chapter": chapter, "content": content, "indexable": len(content) >= 20})
    return sections


def detail_of(source_id: str) -> dict[str, Any]:
    path = _path_of(source_id)
    if not path.is_file():
        raise NotFound("资料不存在")
    meta, body = load_document(path)
    return {
        "source_id": source_id,
        "meta": meta,
        "body": body.strip(),
        "sections": _split_body(body),
        "indexable_chunks": sum(1 for item in _split_body(body) if item["indexable"]),
    }


async def _sync_one(session: AsyncSession, source_id: str) -> dict[str, Any]:
    path = _path_of(source_id)
    meta = read_metadata(path)
    payload = {
        "title": meta.get("title") or path.stem,
        "issuing_org": meta.get("issuing_org") or "未标注",
        "document_type": meta.get("document_type") or "guideline",
        "version": str(meta.get("version", "")),
        "publish_date": _as_date(meta.get("publish_date")),
        "effective_status": meta.get("effective_status") or "active",
        "applicable_population": meta.get("applicable_population") or "adult",
        "dimensions": meta.get("dimensions") or [],
        "original_url": meta.get("original_url"),
        "checksum": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    await knowledge_repo.upsert(session, source_id, payload)
    # 新建时行还在 pending 里，不 flush 直接 get 会拿到 None，端点返回空 dict
    await session.flush()
    row = await knowledge_repo.source_of(session, source_id)
    return knowledge_repo.as_dict(row) if row else {}


async def create_source(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    source_id = str(payload.get("source_id") or "").strip()
    if not SOURCE_ID.match(source_id):
        raise InvalidHealthData("资料编号只能由字母、数字、下划线组成，字母开头，3 到 64 位")
    path = _path_of(source_id)
    if path.exists() or await knowledge_repo.source_of(session, source_id) is not None:
        raise Conflict("这个资料编号已经存在")

    meta = _normalize(payload)
    if not meta.get("title"):
        raise InvalidHealthData("标题不能为空")
    body = _validate_body(payload.get("body", ""))

    _write_atomic(path, _render(source_id, meta, body))
    try:
        data = await _sync_one(session, source_id)
    except Exception:
        # 台账写失败就把刚落的文件撤掉，避免磁盘上留一份库里不认的孤儿
        path.unlink(missing_ok=True)
        raise
    return data


async def update_source(session: AsyncSession, source_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    path = _path_of(source_id)
    if not path.is_file():
        raise NotFound("资料不存在")
    current_meta, current_body = load_document(path)

    # 只在传了才覆盖，前端表单每次提交全量也没问题
    merged = {
        "title": current_meta.get("title"),
        "issuing_org": current_meta.get("issuing_org"),
        "document_type": current_meta.get("document_type"),
        "version": current_meta.get("version"),
        "publish_date": current_meta.get("publish_date"),
        "effective_status": current_meta.get("effective_status"),
        "applicable_population": current_meta.get("applicable_population"),
        "dimensions": current_meta.get("dimensions"),
        "original_url": current_meta.get("original_url"),
        "license_note": current_meta.get("license_note"),
    }
    touched = {key for key in merged if key in payload}
    changes = _normalize({key: payload[key] for key in touched}, partial=True)
    merged.update(changes)
    if not merged.get("title"):
        raise InvalidHealthData("标题不能为空")

    body = current_body
    if payload.get("body") is not None:
        body = _validate_body(payload["body"])

    _write_atomic(path, _render(source_id, merged, body))
    return await _sync_one(session, source_id)


async def delete_source(session: AsyncSession, source_id: str) -> None:
    path = _path_of(source_id)
    removed_row = await knowledge_repo.drop(session, source_id)
    existed = path.is_file()
    if not removed_row and not existed:
        raise NotFound("资料不存在")
    # 先删文件再提交：文件删不掉就把台账留着，避免出现「后台显示还在、检索也没有」的半截状态
    if existed:
        path.unlink()