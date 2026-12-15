from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import Conflict, NotFound
from app.core.logging import get_logger
from app.db.models import FileAsset, ReportRecord, utcnow
from app.repositories import chat as chat_repo

log = get_logger(__name__)


def _summary(files: list[FileAsset]) -> str:
    """一句话说明这些文件的识别状态，卡片上直接显示，不让用户自己数。

    不重复带文件总数：页面模板已经写了「N 份文件 ·」，这里再写一遍会变成
    「2 份文件 · 2 份文件待识别」。只说状态。
    """
    if not files:
        return "还没有文件"
    parsed = sum(1 for item in files if item.parse_status == "parsed")
    failed = sum(1 for item in files if item.parse_status == "failed")
    pending = sum(1 for item in files if item.parse_status == "pending")
    if pending == len(files):
        return "全部待识别"
    if parsed == len(files):
        return "全部已识别"
    if failed == len(files):
        return "全部识别失败"
    parts = []
    if pending:
        parts.append(f"{pending} 份待识别")
    if parsed:
        parts.append(f"{parsed} 份已识别")
    if failed:
        parts.append(f"{failed} 份识别失败")
    return "，".join(parts)


def _as_dict(record: ReportRecord, files: list[FileAsset]) -> dict:
    cover = next((item.id for item in files if item.mime_type.startswith("image/")), None)
    return {
        "id": record.id,
        "title": record.title,
        "record_date": record.record_date,
        "note": record.note,
        "file_count": len(files),
        "parse_summary": _summary(files),
        "cover_file_id": cover,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        # 分析结果读快照，不重算。没生成过就是 null，前端据此决定按钮文案
        "ai_analysis": record.ai_analysis,
        "ai_analyzed_at": record.ai_analyzed_at,
    }


def _file_dict(asset: FileAsset) -> dict:
    return {
        "id": asset.id,
        "original_filename": asset.original_filename,
        "mime_type": asset.mime_type,
        "file_size": asset.file_size,
        "parse_status": asset.parse_status,
        "created_at": asset.created_at,
        "report_record_id": asset.report_record_id,
    }


async def list_records(session: AsyncSession, user_id: UUID) -> list[dict]:
    records = await chat_repo.records_of(session, user_id)
    if not records:
        return []
    # 一次把本人的文件全取回来按记录分组，避免每条记录查一次
    files = await session.scalars(select(FileAsset).where(FileAsset.user_id == user_id))
    by_record: dict[UUID, list[FileAsset]] = {}
    for asset in files:
        if asset.report_record_id is not None:
            by_record.setdefault(asset.report_record_id, []).append(asset)
    return [_as_dict(record, by_record.get(record.id, [])) for record in records]


async def create_record(session: AsyncSession, user_id: UUID, payload) -> dict:
    record = ReportRecord(
        user_id=user_id,
        title=payload.title.strip(),
        record_date=payload.record_date,
        note=payload.note,
    )
    session.add(record)
    await session.commit()
    await session.refresh(record)
    return _as_dict(record, [])


async def detail(session: AsyncSession, user_id: UUID, record_id: UUID) -> dict:
    record = await chat_repo.record_of(session, user_id, record_id)
    if record is None:
        raise NotFound("报告记录不存在")
    files = await chat_repo.files_of(session, user_id, report_record_id=record_id)
    data = _as_dict(record, files)
    data["files"] = [_file_dict(asset) for asset in files]
    return data


async def update_record(session: AsyncSession, user_id: UUID, record_id: UUID, payload) -> dict:
    record = await chat_repo.record_of(session, user_id, record_id)
    if record is None:
        raise NotFound("报告记录不存在")
    changes = payload.model_dump(exclude_unset=True)
    if "title" in changes and changes["title"] is not None:
        record.title = changes["title"].strip()
    if "record_date" in changes:
        record.record_date = changes["record_date"]
    if "note" in changes:
        record.note = changes["note"] or None
    record.updated_at = utcnow()
    await session.commit()
    await session.refresh(record)
    files = await chat_repo.files_of(session, user_id, report_record_id=record_id)
    data = _as_dict(record, files)
    data["files"] = [_file_dict(asset) for asset in files]
    return data


async def delete_record(session: AsyncSession, user_id: UUID, record_id: UUID) -> None:
    """删除记录与其下文件。先删库再尽力删盘：库删成功而盘删失败只会留下孤儿文件，
    反过来则记录还在但文件打不开，用户看到的是坏掉的卡片。

    文件行显式删掉，不只依赖外键 ondelete=CASCADE：SQLite 默认不开 foreign_keys，
    只写级联在本地会留下指向已删记录的孤儿行，线上 Postgres 与本地行为就不一致了。
    """
    record = await chat_repo.record_of(session, user_id, record_id)
    if record is None:
        raise NotFound("报告记录不存在")
    files = await chat_repo.files_of(session, user_id, report_record_id=record_id)
    root = (Path(get_settings().storage_dir) / "uploads").resolve()
    for asset in files:
        await session.delete(asset)
    await session.delete(record)
    await session.commit()
    for asset in files:
        path = Path(asset.storage_path).resolve()
        if root in path.parents and path.is_file():
            try:
                path.unlink()
            except OSError as exc:
                log.warning("record file delete failed path=%s err=%s", path, exc)


async def attach_file(session: AsyncSession, user_id: UUID, record_id: UUID, file_id: UUID) -> dict:
    """把一份已上传但未归档的文件挂到记录下。文件必须属于本人且尚未归档。"""
    record = await chat_repo.record_of(session, user_id, record_id)
    if record is None:
        raise NotFound("报告记录不存在")
    asset = await chat_repo.file_of(session, user_id, file_id)
    if asset is None:
        raise NotFound("文件不存在")
    if asset.report_record_id is not None and asset.report_record_id != record_id:
        raise Conflict("这份文件已经归档到另一条记录")
    asset.report_record_id = record_id
    await session.commit()
    await session.refresh(record)
    files = await chat_repo.files_of(session, user_id, report_record_id=record_id)
    data = _as_dict(record, files)
    data["files"] = [_file_dict(item) for item in files]
    return data


async def detach_file(session: AsyncSession, user_id: UUID, record_id: UUID, file_id: UUID) -> None:
    """把文件从记录里移出，不删原件。用于用户传错记录的情况。"""
    asset = await chat_repo.file_of(session, user_id, file_id)
    if asset is None:
        raise NotFound("文件不存在")
    if asset.report_record_id != record_id:
        raise NotFound("这份文件不在该记录下")
    asset.report_record_id = None
    await session.commit()
