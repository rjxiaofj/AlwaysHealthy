import json
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import Conflict, NotFound
from app.core.logging import get_logger
from app.db.models import FileAsset, ReportRecord, utcnow
from app.integrations.llm_client import get_llm
from app.repositories import chat as chat_repo
from app.services import document_parser
from app.tools.metrics import METRIC_DEFS, PROFILE_FIELD_DEFS
from app.tools.plan_validator import FORBIDDEN as FORBIDDEN_MEDICAL_WORDS

log = get_logger(__name__)


def _summary(files: list[FileAsset]) -> str:
    """一句话说明这些文件的识别状态，卡片上直接显示，不让用户自己数。"""
    if not files:
        return "还没有文件"
    parsed = sum(1 for item in files if item.parse_status == "parsed")
    failed = sum(1 for item in files if item.parse_status == "failed")
    pending = sum(1 for item in files if item.parse_status == "pending")
    if parsed == len(files):
        return f"{len(files)} 份文件均已识别"
    if pending == len(files):
        return f"{len(files)} 份文件待分析"
    if failed == len(files):
        return f"{len(files)} 份文件识别失败"
    return f"{len(files)} 份文件，{parsed} 份已识别"


def _as_dict(record: ReportRecord, files: list[FileAsset]) -> dict:
    return {
        "id": record.id,
        "title": record.title,
        "record_date": record.record_date,
        "note": record.note,
        "file_count": len(files),
        "parse_summary": _summary(files),
        "created_at": record.created_at,
        "updated_at": record.updated_at,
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
    data["analysis"] = record.analysis_payload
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
    data["analysis"] = record.analysis_payload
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
    data["analysis"] = record.analysis_payload
    return data


_ANALYSIS_SYSTEM_PROMPT = (
    "你是健康管理助手，需要根据用户一次体检归档中提取出的客观指标与档案字段，生成一份简明、克制的综合分析。\n"
    "硬性边界：\n"
    "1. 只输出 JSON，不要多余解释，格式为 "
    "{\"summary\":\"一句话总体概览\",\"highlights\":[\"客观要点1\"],\"suggestions\":[\"日常跟进建议1\"]}。\n"
    "2. 不做疾病诊断，不输出确诊结论，不开处方，不给药物剂量，不指导停药换药。\n"
    "3. 不把单次异常表述成疾病，不编造输入里未出现的数值。\n"
    "4. 信息不足或部分文件未识别出指标时，如实说明。"
)


def _contains_forbidden(text: str) -> bool:
    return any(word in text for word in FORBIDDEN_MEDICAL_WORDS)


def _parse_analysis_json(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        begin, end = text.find("{"), text.rfind("}")
        if begin == -1 or end == -1 or end <= begin:
            return None
        try:
            parsed = json.loads(text[begin : end + 1])
        except json.JSONDecodeError:
            return None
    if not isinstance(parsed, dict):
        return None
    summary = str(parsed.get("summary") or "").strip()
    highlights = [str(item).strip() for item in (parsed.get("highlights") or []) if str(item).strip()][:6]
    suggestions = [str(item).strip() for item in (parsed.get("suggestions") or []) if str(item).strip()][:5]
    if not summary:
        return None
    joined = " ".join([summary, *highlights, *suggestions])
    if _contains_forbidden(joined):
        return None
    return {"summary": summary, "highlights": highlights, "suggestions": suggestions}


def _fallback_analysis_text(
    title: str,
    files: list[FileAsset],
    metrics: list[dict[str, Any]],
    profile_fields: list[dict[str, Any]],
) -> dict[str, Any]:
    parsed_count = sum(1 for item in files if item.parse_status == "parsed")
    failed_count = sum(1 for item in files if item.parse_status in {"failed", "unsupported"})
    if not files:
        return {
            "summary": "当前记录还没有可分析的文件，上传体检资料后会自动进行分析。",
            "highlights": [],
            "suggestions": ["上传体检报告照片、PDF 或表格文件后再进行分析"],
        }
    if not metrics and not profile_fields:
        return {
            "summary": f"已检查「{title}」下的 {len(files)} 份文件，其中 {parsed_count} 份完成识别，暂未提取到结构化健康指标。",
            "highlights": [
                f"共 {len(files)} 份文件：{parsed_count} 份已识别，{failed_count} 份未能识别或不支持"
            ],
            "suggestions": [
                "如上传的是模糊拍照件，可更换更清晰的原图后重新点击 AI 分析",
                "也可在健康档案或指标趋势页手动补录关键检验数值",
            ],
        }
    metric_preview = "、".join(
        f"{item['label']} {item['value']}{item['unit']}" for item in metrics[:5]
    )
    summary = (
        f"已完成「{title}」全部 {len(files)} 份文件的汇总分析，共提取到 {len(metrics)} 项健康指标"
        + (f"与 {len(profile_fields)} 项档案信息" if profile_fields else "")
        + "。"
    )
    highlights = []
    if metric_preview:
        highlights.append(f"主要提取指标：{metric_preview}")
    if profile_fields:
        profile_preview = "、".join(f"{item['label']} {item['value']}" for item in profile_fields[:4])
        highlights.append(f"提取档案信息：{profile_preview}")
    if failed_count:
        highlights.append(f"另有 {failed_count} 份文件未能识别出文字或指标，请核对原件清晰度")
    suggestions = [
        "以上结果仅基于已上传资料客观汇总，不构成医疗诊断",
        "建议结合个人基线定期复测关键指标，如有明显异常请及时咨询专业医生",
    ]
    return {"summary": summary, "highlights": highlights, "suggestions": suggestions}


async def analyze_record(
    session: AsyncSession,
    user_id: UUID,
    record_id: UUID,
    *,
    force: bool = False,
    llm=None,
) -> dict:
    """一次性解析并综合分析报告记录下的全部文件。

    解析结果只落盘在 file_assets.parsed_payload 与 report_records.analysis_payload，
    不直接写入 health_metric_records 或 health_profiles。
    """
    record = await chat_repo.record_of(session, user_id, record_id)
    if record is None:
        raise NotFound("报告记录不存在")

    files = await chat_repo.files_of(session, user_id, report_record_id=record_id)
    root = (Path(get_settings().storage_dir) / "uploads").resolve()

    for asset in files:
        needs_parse = force or asset.parse_status in {"pending", "failed"} or asset.parsed_payload is None
        if not needs_parse:
            continue
        path = Path(asset.storage_path).resolve()
        if root not in path.parents or not path.is_file():
            asset.parse_status = "failed"
            asset.parse_message = "原文件已缺失，无法识别"
            continue
        suffix = Path(asset.stored_filename).suffix.lower().lstrip(".")
        outcome = await document_parser.smart_parse(path, suffix, asset.mime_type)
        asset.parse_status = outcome.status
        asset.parse_message = outcome.message
        asset.parsed_payload = {
            "fields": [
                {"metric_code": item.metric_code, "value": item.value, "raw": item.raw}
                for item in outcome.metric_fields
            ],
            "profile_fields": [
                {"field_key": item.field_key, "value": item.value, "raw": item.raw}
                for item in outcome.profile_fields
            ],
        }

    # 汇总整条记录下全部文件提取出的指标与档案字段（同编码保留首次命中）
    metrics_by_code: dict[str, dict[str, Any]] = {}
    profile_by_key: dict[str, dict[str, Any]] = {}
    for asset in files:
        payload = asset.parsed_payload or {}
        for item in payload.get("fields") or []:
            code = item.get("metric_code")
            definition = METRIC_DEFS.get(code)
            if definition is None or code in metrics_by_code:
                continue
            metrics_by_code[code] = {
                "metric_code": code,
                "label": definition.label,
                "unit": definition.unit,
                "value": float(item["value"]),
                "raw": str(item.get("raw") or ""),
                "source_filename": asset.original_filename,
            }
        for item in payload.get("profile_fields") or []:
            key = item.get("field_key")
            definition = PROFILE_FIELD_DEFS.get(key)
            if definition is None or key in profile_by_key:
                continue
            profile_by_key[key] = {
                "field_key": key,
                "label": definition.label,
                "value": str(item["value"]),
                "raw": str(item.get("raw") or ""),
                "source_filename": asset.original_filename,
            }

    metrics = list(metrics_by_code.values())
    profile_fields = list(profile_by_key.values())
    parsed_count = sum(1 for item in files if item.parse_status == "parsed")
    failed_count = sum(1 for item in files if item.parse_status in {"failed", "unsupported"})

    narrative: dict[str, Any] | None = None
    client = llm if llm is not None else get_llm()
    if files and (metrics or profile_fields) and client is not None and getattr(client, "ready", False):
        lines = [
            f"体检记录标题：{record.title}",
            f"检查日期：{record.record_date.isoformat() if record.record_date else '未填写'}",
            f"文件总数：{len(files)}（已识别 {parsed_count}，未识别 {failed_count}）",
        ]
        if metrics:
            lines.append(
                "提取指标："
                + "；".join(f"{m['label']}={m['value']}{m['unit']}" for m in metrics)
            )
        if profile_fields:
            lines.append(
                "提取档案信息："
                + "；".join(f"{p['label']}={p['value']}" for p in profile_fields)
            )
        raw = await client.try_complete(
            _ANALYSIS_SYSTEM_PROMPT,
            "\n".join(lines),
            temperature=0.2,
            agent="report",
        )
        if raw:
            narrative = _parse_analysis_json(raw)

    if narrative is None:
        narrative = _fallback_analysis_text(record.title, files, metrics, profile_fields)

    if not files:
        status = "empty"
    elif failed_count == 0 and parsed_count == len(files):
        status = "completed"
    else:
        status = "partial"

    record.analysis_payload = {
        "status": status,
        "analyzed_at": utcnow().isoformat(),
        "summary": narrative["summary"],
        "highlights": narrative["highlights"],
        "suggestions": narrative["suggestions"],
        "metrics": metrics,
        "profile_fields": profile_fields,
        "file_count": len(files),
        "parsed_count": parsed_count,
        "failed_count": failed_count,
    }
    record.updated_at = utcnow()
    await session.commit()
    await session.refresh(record)

    data = _as_dict(record, files)
    data["files"] = [_file_dict(asset) for asset in files]
    data["analysis"] = record.analysis_payload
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
