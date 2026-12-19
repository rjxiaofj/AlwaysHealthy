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
# Windows 上这些名字会被当成设备名而不是普通文件，即使带扩展名也会被系统解析成设备
WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
URL_SCHEME = re.compile(r"^(https?)://", re.I)
DOCUMENT_TYPES = ("guideline", "technical_guideline", "consensus", "standard", "review")
EFFECTIVE_STATUS = ("active", "archived")
# 档案维度受规则引擎约束，写错维度等于让资料永远检索不到
DIMENSIONS = ("cardiovascular", "metabolic", "sleep", "mental", "lifestyle", "common")

MIN_BODY = 40
MAX_APPLICABLE_POPULATION = 64


def _validate_source_id(source_id: str) -> str:
    """source_id 是文件名主干，必须同时满足格式与平台设备名约束。"""
    text = str(source_id or "").strip()
    if not SOURCE_ID.fullmatch(text):
        raise InvalidHealthData("资料编号只能由字母、数字、下划线组成，字母开头，3 到 64 位")
    # 忽略大小写，带点/扩展名同样会被 Windows 当设备名
    if text.split(".")[0].upper() in WINDOWS_RESERVED_NAMES:
        raise InvalidHealthData("资料编号不能使用系统保留设备名")
    return text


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
        except (ValueError, yaml.YAMLError) as exc:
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
    """新建文件用 source_id 命名；历史资料的元数据编号与文件名可能不同。"""
    return _directory() / f"{source_id}.md"


def _find_path(source_id: str) -> Path | None:
    """按台账编号找实际文件。

    仓库里的 knowledge/*.md 是「文件名是标题、source_id 在文件头」的写法，
    直接拿 source_id 拼路径会让后台打开任何历史资料都报「资料不存在」。
    这里先试同名文件，再扫描文件头匹配；14 份资料的量级，扫描成本可以忽略。
    """
    directory = _directory()
    direct = _path_of(source_id)
    # 入口已校验过 source_id，这里再按真实路径确认一遍，任何目录逃逸都不认
    try:
        directory_resolved = directory.resolve()
        direct_resolved = direct.resolve()
    except OSError:
        return None
    if directory_resolved in direct_resolved.parents and direct_resolved.is_file():
        return direct
    if not directory.exists():
        return None
    for path in sorted(directory.glob("*.md")):
        try:
            meta = read_metadata(path)
        except (ValueError, yaml.YAMLError):
            continue
        if meta.get("source_id") == source_id:
            return path
    return None


def _reject_breaks(value: str, field: str) -> str:
    """文件头靠 `---` 分隔，元数据里出现这个串会把正文切走。

    换行与控制符一律剥离，避免把额外 YAML 行注入文件头。
    """
    text = CONTROL_CHARS.sub("", value or "").strip()
    if "---" in text:
        raise InvalidHealthData(f"{field} 不能包含连续三个短横线")
    return text


def _normalize_url(value: str) -> str | None:
    """原文链接只放行 http/https，拒绝 javascript:、data:、空白与控制字符。"""
    text = str(value).strip()
    if not text:
        return None
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7f for ch in text):
        raise InvalidHealthData("原文链接不能包含空白或控制字符")
    if "---" in text:
        raise InvalidHealthData("original_url 不能包含连续三个短横线")
    match = URL_SCHEME.match(text)
    if match is None:
        raise InvalidHealthData("原文链接必须以 http:// 或 https:// 开头")
    rest = text[match.end():]
    if not rest or rest.startswith("/"):
        raise InvalidHealthData("原文链接缺少有效主机名")
    return f"{match.group(1).lower()}://{rest}"


def _normalize(payload: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    for field in ("title", "issuing_org", "version", "license_note"):
        value = payload.get(field)
        if value is None:
            if not partial:
                meta[field] = None
            continue
        meta[field] = _reject_breaks(str(value), field) or None

    if not partial or "original_url" in payload:
        raw_url = payload.get("original_url")
        if raw_url is None or str(raw_url).strip() == "":
            meta["original_url"] = None
        else:
            meta["original_url"] = _normalize_url(str(raw_url))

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
        population = _reject_breaks(str(payload.get("applicable_population") or "adult"), "applicable_population")
        if len(population) > MAX_APPLICABLE_POPULATION:
            raise InvalidHealthData(f"适用人群不能超过 {MAX_APPLICABLE_POPULATION} 个字符")
        meta["applicable_population"] = population or "adult"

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
    source_id = _validate_source_id(source_id)
    path = _find_path(source_id)
    if path is None:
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
    path = _find_path(source_id)
    if path is None:
        raise NotFound("资料不存在")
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


MAX_IMPORT_BYTES = 2 * 1024 * 1024


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """导入的 Markdown 可以带 YAML 文件头，也可以只是正文。"""
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---"):
        return {}, normalized
    match = re.match(r"^---\s*\n(.*?)\n---[ \t]*\n?(.*)$", normalized, re.S)
    if not match:
        raise InvalidHealthData("文件头的 --- 没有闭合，无法读取元数据")
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise InvalidHealthData("文件头的 YAML 解析失败，请检查格式") from exc
    if not isinstance(meta, dict):
        raise InvalidHealthData("文件头必须是键值对")
    return meta, match.group(2)


def _derive_source_id(filename: str, meta: dict[str, Any]) -> str:
    raw = str(meta.get("source_id") or "").strip()
    if raw:
        return _validate_source_id(raw)
    stem = Path(filename or "import").stem
    candidate = re.sub(r"[^A-Za-z0-9_]", "_", stem)
    if not candidate or not candidate[0].isalpha():
        candidate = f"KB_{candidate}"
    candidate = candidate[:64]
    try:
        return _validate_source_id(candidate)
    except InvalidHealthData:
        return f"KB_IMPORT_{secrets.token_hex(4).upper()}"


async def import_source(session: AsyncSession, filename: str, content: bytes) -> dict[str, Any]:
    """导入已经切好的 Markdown：有文件头就按文件头，没有就按文件名生成编号。

    只接受 .md/.markdown，超过 2MB 拒绝；不做 OCR、不改写章节，正文原样进入索引。
    """
    suffix = Path(filename or "").suffix.lower()
    if suffix not in (".md", ".markdown"):
        raise InvalidHealthData("只支持导入 .md 或 .markdown 文件")
    if len(content) > MAX_IMPORT_BYTES:
        raise InvalidHealthData("Markdown 文件不能超过 2MB")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidHealthData("Markdown 文件必须是 UTF-8 编码") from exc

    meta, body = _split_front_matter(text)
    source_id = _derive_source_id(filename, meta)
    if not meta.get("title"):
        heading = re.search(r"^#\s+(.+)$", body, re.M)
        meta["title"] = heading.group(1).strip() if heading else Path(filename or source_id).stem
    normalized = _normalize(meta)
    body = _validate_body(body)

    path = _path_of(source_id)
    if _find_path(source_id) is not None or await knowledge_repo.source_of(session, source_id) is not None:
        raise Conflict(f"资料编号 {source_id} 已经存在，请先删除或改文件头里的 source_id")

    _write_atomic(path, _render(source_id, normalized, body))
    try:
        return await _sync_one(session, source_id)
    except Exception:
        path.unlink(missing_ok=True)
        raise


async def create_source(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    source_id = _validate_source_id(str(payload.get("source_id") or ""))
    path = _path_of(source_id)
    if _find_path(source_id) is not None or await knowledge_repo.source_of(session, source_id) is not None:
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
    source_id = _validate_source_id(source_id)
    path = _find_path(source_id)
    if path is None:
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

    original_text = path.read_text(encoding="utf-8")
    _write_atomic(path, _render(source_id, merged, body))
    try:
        return await _sync_one(session, source_id)
    except Exception:
        # 写盘成功但回读/同步失败（元数据坏或台账写失败）时立即原子恢复原文件，
        # 不让一份读不回来的坏资料留在磁盘上拖垮后续启动同步
        try:
            _write_atomic(path, original_text)
        except OSError as exc:
            log.warning("knowledge source rollback failed path=%s err=%s", path, exc)
        raise


async def delete_source(session: AsyncSession, source_id: str) -> None:
    source_id = _validate_source_id(source_id)
    path = _find_path(source_id)
    removed_row = await knowledge_repo.drop(session, source_id)
    existed = path is not None and path.is_file()
    if not removed_row and not existed:
        raise NotFound("资料不存在")
    # 先删文件再提交：文件删不掉就把台账留着，避免出现「后台显示还在、检索也没有」的半截状态
    if existed and path is not None:
        path.unlink()