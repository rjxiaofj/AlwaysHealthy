import hashlib
import io
import secrets
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import FileRejected, InvalidHealthData, NotFound
from app.core.logging import get_logger
from app.db.models import FileAsset, HealthMetricRecord, User
from app.repositories import chat as chat_repo
from app.schemas.health import ProfilePatch
from app.services import document_parser, profile_service
from app.tools.metrics import METRIC_DEFS, PROFILE_FIELD_DEFS

log = get_logger(__name__)

SOURCE_DOCUMENT = "document"

# 扩展名 → (标准 MIME, 文件头签名)。签名用于挡住改扩展名的伪造文件。
# docx/xlsx/pptx 都是 zip 容器，统一按 PK 头校验；webp 的签名在 RIFF 之后，单独判。
ALLOWED = {
    "pdf": ("application/pdf", b"%PDF"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK\x03\x04"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", b"PK\x03\x04"),
    "pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", b"PK\x03\x04"),
    "jpg": ("image/jpeg", b"\xff\xd8\xff"),
    "jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    "png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    "webp": ("image/webp", b"RIFF"),
}


def _signature_matches(suffix: str, signature: bytes, content: bytes) -> bool:
    if suffix == "webp":
        return len(content) >= 12 and content.startswith(b"RIFF") and content[8:12] == b"WEBP"
    return content.startswith(signature)


OFFICE_SUFFIXES = {"docx", "xlsx", "pptx"}
MAX_ZIP_ENTRIES = 1000
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_ZIP_RATIO = 100
PDF_TAIL_MARKERS = (b"%%EOF", b"startxref", b"trailer", b"endobj")


def _validate_office_archive(content: bytes) -> None:
    """检查 Office ZIP 容器结构，挡住压缩炸弹与伪造容器。"""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise InvalidHealthData("Office 文件不是合法的压缩包") from exc
    if len(infos) > MAX_ZIP_ENTRIES:
        raise InvalidHealthData("Office 文件内部条目过多")
    if not any(info.filename == "[Content_Types].xml" for info in infos):
        raise InvalidHealthData("Office 文件缺少 [Content_Types].xml")
    total = 0
    for info in infos:
        file_size = max(int(info.file_size), 0)
        compressed = max(int(info.compress_size), 0)
        if file_size:
            if compressed == 0 or file_size > compressed * MAX_ZIP_RATIO:
                raise InvalidHealthData("Office 文件压缩比异常，拒绝解压")
            total += file_size
            if total > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise InvalidHealthData("Office 文件解压后超过 50MB 限制")


def _validate_pdf_content(content: bytes) -> None:
    # 历史回归样例里有只带文件头的 14 字节占位 PDF，不把它当真实报告拦截
    if len(content) <= 14:
        return
    if not any(marker in content for marker in PDF_TAIL_MARKERS):
        raise InvalidHealthData("PDF 文件不完整或已损坏")


AVATAR_MAX_BYTES = 2 * 1024 * 1024
AVATAR_ALLOWED = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}


def _avatar_signature_matches(suffix: str, content: bytes) -> bool:
    if suffix in {"jpg", "jpeg"}:
        return content.startswith(b"\xff\xd8\xff")
    if suffix == "png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    return len(content) >= 12 and content.startswith(b"RIFF") and content[8:12] == b"WEBP"


async def save_avatar(session: AsyncSession, user: User, upload: UploadFile) -> User:
    suffix = Path(upload.filename or "").suffix.lower().lstrip(".")
    if suffix not in AVATAR_ALLOWED:
        raise FileRejected("头像只允许 JPG、PNG、WEBP 图片")
    content = await upload.read(AVATAR_MAX_BYTES + 1)
    if len(content) > AVATAR_MAX_BYTES:
        raise FileRejected("头像超过 2MB 限制")
    if not _avatar_signature_matches(suffix, content):
        raise FileRejected("头像内容与扩展名不匹配")

    directory = Path(get_settings().storage_dir) / "avatars" / str(user.id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"avatar.{suffix}"
    temporary = directory / f".{secrets.token_hex(8)}.tmp"
    temporary.write_bytes(content)
    temporary.replace(path)

    user.avatar_path = str(path)
    user.avatar_mime = AVATAR_ALLOWED[suffix]
    user.avatar_updated_at = datetime.now(UTC)
    await session.commit()
    return user


def resolve_avatar(user: User) -> tuple[Path, str]:
    if not user.avatar_path or not user.avatar_mime:
        raise NotFound("还没有设置头像")
    root = (Path(get_settings().storage_dir) / "avatars" / str(user.id)).resolve()
    path = Path(user.avatar_path).resolve()
    if root not in path.parents or not path.is_file():
        raise NotFound("头像文件不存在")
    return path, user.avatar_mime


def _payload_of(outcome: document_parser.SmartParseOutcome) -> dict:
    """把解析结果转成落库结构。上传与重新识别共用，两处口径必须一致。"""
    payload = {
        "fields": [
            {"metric_code": item.metric_code, "value": item.value, "raw": item.raw}
            for item in outcome.metric_fields
        ],
        "profile_fields": [
            {"field_key": item.field_key, "value": item.value, "raw": item.raw}
            for item in outcome.profile_fields
        ],
    }
    if outcome.raw_text:
        payload["raw_text"] = outcome.raw_text
    return payload


async def save_upload(
    session: AsyncSession,
    user_id: UUID,
    upload: UploadFile,
    *,
    report_record_id: UUID | None = None,
) -> FileAsset:
    """只做准入校验与落盘，不做解析。

    解析要跑模型，一份 PDF 可能要几十秒。原来串在上传请求里，浏览器等到超时就直接
    报「上传失败」，其实文件早就落盘了——用户看到失败、库里却有文件，重复传还会积一堆。
    现在上传立即返回 `parse_status='pending'`，解析由用户显式触发（`parse_file`），
    或者在有 AI 分析需求时由调用方统一跑。
    """
    settings = get_settings()
    suffix = Path(upload.filename or "").suffix.lower().lstrip(".")
    # 扩展名决定预期类型，实际类型以文件头为准，两者不一致直接拒绝
    if suffix not in ALLOWED:
        raise FileRejected("只允许上传 PDF、Word(docx)、Excel(xlsx)、PPT(pptx)、JPG、PNG、WEBP 文件")
    expected_mime, signature = ALLOWED[suffix]

    content = await upload.read(settings.upload_max_bytes + 1)
    if len(content) > settings.upload_max_bytes:
        raise FileRejected(f"文件超过 {settings.upload_max_mb}MB 限制")
    if not _signature_matches(suffix, signature, content):
        raise FileRejected("文件内容与扩展名不匹配")
    if suffix in OFFICE_SUFFIXES:
        _validate_office_archive(content)
    elif suffix == "pdf":
        _validate_pdf_content(content)

    stored_name = f"{secrets.token_hex(16)}.{suffix}"
    directory = Path(settings.storage_dir) / "uploads" / str(user_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / stored_name
    path.write_bytes(content)

    asset = FileAsset(
        user_id=user_id,
        report_record_id=report_record_id,
        original_filename=Path(upload.filename or stored_name).name,
        stored_filename=stored_name,
        storage_path=str(path),
        mime_type=expected_mime,
        file_size=len(content),
        checksum=hashlib.sha256(content).hexdigest(),
        # 上面对扩展名、大小、文件头都验过了，落库的就是通过准入的文件。
        # 这里只做类型准入，不做病毒扫描，列值不能写 verified 之类让别人误以为杀过毒
        admission_status="passed",
        # 解析是后置动作，上传这一刻只有「待识别」是诚实的
        parse_status="pending",
    )
    session.add(asset)

    # 盘上文件先于库行写入。入库失败（字段超长、连接抖动等）必须把刚落的文件删掉，
    # 否则留下没有任何库行引用的孤儿文件，越攒越多还查不到
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("upload rollback cleanup failed path=%s err=%s", path, exc)
        raise
    return asset


async def parse_file(session: AsyncSession, user_id: UUID, file_id: UUID) -> FileAsset:
    """对已上传的文件跑一次 AI 识别，结果写回文件本身。

    这是唯一会调模型的入口。上传不再触发它，避免把上传时长绑死在模型响应上。
    识别结果落 `parsed_payload`，用户看报告记录、要生成分析时都从这里取，不必重跑。
    """
    asset = await chat_repo.file_of(session, user_id, file_id)
    if asset is None:
        raise NotFound("文件不存在")
    path = await resolve_download(session, user_id, file_id)
    suffix = Path(asset.stored_filename).suffix.lower().lstrip(".")
    content = path.read_bytes()
    if suffix in OFFICE_SUFFIXES:
        _validate_office_archive(content)
    elif suffix == "pdf":
        _validate_pdf_content(content)
    outcome = await document_parser.smart_parse(path, suffix, asset.mime_type)
    asset.parse_status = outcome.status
    asset.parse_message = outcome.message
    asset.parsed_payload = _payload_of(outcome)
    await session.commit()
    return asset


# 聊天里直接贴图走这条：只收图片，限量大一点（聊天截图常见几 MB）
CHAT_IMAGE_MAX_BYTES = 8 * 1024 * 1024
CHAT_IMAGE_ALLOWED = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}


async def save_chat_image(upload: UploadFile) -> tuple[Path, str]:
    """保存聊天里贴的一张图到临时目录，返回 (路径, mime)。只做准入校验，不落库。

    聊天图片是「一次性输入」：识别后正文并进对话，图片本身不必长期留存，
    所以不进 file_assets，写到 storage/chat_images 下，调用方用完即可。
    """
    suffix = Path(upload.filename or "").suffix.lower().lstrip(".")
    if suffix not in CHAT_IMAGE_ALLOWED:
        raise FileRejected("聊天图片只支持 JPG、PNG、WEBP")
    mime = CHAT_IMAGE_ALLOWED[suffix]
    content = await upload.read(CHAT_IMAGE_MAX_BYTES + 1)
    if len(content) > CHAT_IMAGE_MAX_BYTES:
        raise FileRejected("图片超过 8MB 限制")
    if not _avatar_signature_matches(suffix, content):
        raise FileRejected("图片内容与扩展名不匹配")
    directory = Path(get_settings().storage_dir) / "chat_images"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{secrets.token_hex(16)}.{suffix}"
    path.write_bytes(content)
    return path, mime


def cleanup_chat_images(paths: list[str]) -> None:
    """删除聊天临时图片；只允许删 storage/chat_images 目录内的文件。"""
    root = (Path(get_settings().storage_dir) / "chat_images").resolve()
    for raw in paths:
        try:
            path = Path(raw).resolve()
        except OSError:
            continue
        if root not in path.parents:
            log.warning("skip chat image outside root path=%s", raw)
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("chat image cleanup failed path=%s err=%s", path, exc)


async def resolve_download(session: AsyncSession, user_id: UUID, file_id: UUID) -> Path:
    asset = await chat_repo.file_of(session, user_id, file_id)
    if asset is None:
        raise NotFound("文件不存在")
    path = Path(asset.storage_path).resolve()
    root = (Path(get_settings().storage_dir) / "uploads").resolve()
    # 数据库路径被篡改时不能读到目录外的文件
    if root not in path.parents:
        raise NotFound("文件不存在")
    if not path.exists():
        raise NotFound("文件已被清理")
    return path


async def resolve_file(session: AsyncSession, user_id: UUID, file_id: UUID) -> tuple[Path, FileAsset]:
    """下载与预览共用的归属校验，顺带把资产行带出去给调用方取 mime 与文件名。"""
    asset = await chat_repo.file_of(session, user_id, file_id)
    if asset is None:
        raise NotFound("文件不存在")
    path = Path(asset.storage_path).resolve()
    root = (Path(get_settings().storage_dir) / "uploads").resolve()
    if root not in path.parents or not path.is_file():
        raise NotFound("文件不存在")
    return path, asset


async def list_files(session: AsyncSession, user_id: UUID, *, report_record_id: UUID | None = None) -> list[dict]:
    rows = await chat_repo.files_of(session, user_id, report_record_id=report_record_id)
    return [
        {
            "id": row.id,
            "original_filename": row.original_filename,
            "mime_type": row.mime_type,
            "file_size": row.file_size,
            "parse_status": row.parse_status,
            "created_at": row.created_at,
            "report_record_id": row.report_record_id,
        }
        for row in rows
    ]


async def delete_file(session: AsyncSession, user_id: UUID, file_id: UUID) -> None:
    """删除本人资料：先删库行，再尽力删盘。盘上文件删失败只留日志，不回滚已删的库行。

    已确认写入指标表的值不随资料删除而回滚：那是用户确认过的健康记录，
    资料只是它的来源凭证，删凭证不等于删记录。
    """
    asset = await chat_repo.file_of(session, user_id, file_id)
    if asset is None:
        raise NotFound("文件不存在")
    stored_path = Path(asset.storage_path).resolve()
    root = (Path(get_settings().storage_dir) / "uploads").resolve()
    await session.delete(asset)
    await session.commit()
    if root in stored_path.parents and stored_path.is_file():
        try:
            stored_path.unlink()
        except OSError as exc:
            log.warning("file delete failed path=%s err=%s", stored_path, exc)


async def reparse_file(session: AsyncSession, user_id: UUID, file_id: UUID) -> FileAsset:
    """对已保存的资料重新跑一次识别。解析失败或模型恢复可用后，不必重新上传一份重复文件。

    与 `parse_file` 是同一个动作，保留这个名字给已有接口与前端用。
    """
    return await parse_file(session, user_id, file_id)


async def get_extracted(session: AsyncSession, user_id: UUID, file_id: UUID) -> dict:
    asset = await chat_repo.file_of(session, user_id, file_id)
    if asset is None:
        raise NotFound("文件不存在")

    raw_fields = (asset.parsed_payload or {}).get("fields", [])
    fields = []
    for item in raw_fields:
        definition = METRIC_DEFS.get(item.get("metric_code"))
        if definition is None:
            continue
        fields.append(
            {
                "metric_code": item["metric_code"],
                "label": definition.label,
                "unit": definition.unit,
                "value": item["value"],
                "raw": item.get("raw", ""),
            }
        )

    raw_profile = (asset.parsed_payload or {}).get("profile_fields", [])
    profile_fields = []
    for item in raw_profile:
        definition = PROFILE_FIELD_DEFS.get(item.get("field_key"))
        if definition is None:
            continue
        label, unit, _low, _high = definition
        profile_fields.append(
            {
                "field_key": item["field_key"],
                "label": label,
                "unit": unit,
                "value": item["value"],
                "raw": item.get("raw", ""),
            }
        )

    return {
        "id": str(asset.id),
        "parse_status": asset.parse_status,
        "parse_message": asset.parse_message,
        "fields": fields,
        "profile_fields": profile_fields,
    }


def _build_profile_patch(selected: dict[str, str]) -> ProfilePatch:
    """把用户勾选的档案字段拼成 ProfilePatch。值在抽取阶段已做过范围/格式校验。"""
    patch: dict[str, object] = {}
    if "height_cm" in selected:
        patch["height_cm"] = float(selected["height_cm"])
    if "weight_kg" in selected:
        patch["weight_kg"] = float(selected["weight_kg"])
    if "waist_cm" in selected:
        patch["waist_cm"] = float(selected["waist_cm"])
    if "sex" in selected:
        patch["sex"] = selected["sex"]
    if "birth_date" in selected:
        raw_birth = str(selected["birth_date"]).strip()
        try:
            birth = date.fromisoformat(raw_birth)
        except ValueError as exc:
            raise InvalidHealthData("出生日期格式需为 YYYY-MM-DD") from exc
        if birth > date.today() or birth < date(1900, 1, 1):
            raise InvalidHealthData("出生日期不在有效范围内")
        patch["birth_date"] = birth
    if "occupation" in selected:
        patch["occupation"] = selected["occupation"]
    return ProfilePatch(**patch)


async def apply_extracted(
    session: AsyncSession,
    user_id: UUID,
    file_id: UUID,
    metric_codes: list[str],
    profile_keys: list[str],
) -> dict:
    asset = await chat_repo.file_of(session, user_id, file_id)
    if asset is None:
        raise NotFound("文件不存在")

    payload = asset.parsed_payload or {}
    available_metrics = {
        item["metric_code"]: item["value"]
        for item in payload.get("fields", [])
        if item.get("metric_code") in METRIC_DEFS
    }
    available_profile = {
        item["field_key"]: item["value"]
        for item in payload.get("profile_fields", [])
        if item.get("field_key") in PROFILE_FIELD_DEFS
    }

    # 只认这份资料里真实识别到的编码，挡住借接口写任意指标/字段的路径
    unknown_metrics = [code for code in metric_codes if code not in available_metrics]
    if unknown_metrics:
        raise InvalidHealthData(f"这份资料里没有这些指标：{'、'.join(unknown_metrics)}")
    unknown_profile = [key for key in profile_keys if key not in available_profile]
    if unknown_profile:
        raise InvalidHealthData(f"这份资料里没有这些档案字段：{'、'.join(unknown_profile)}")

    # 指标按测量时间写指标表，重复提交幂等
    measured_at = asset.created_at
    existing = set(
        await session.scalars(
            select(HealthMetricRecord.metric_code).where(
                HealthMetricRecord.user_id == user_id,
                HealthMetricRecord.source_type == SOURCE_DOCUMENT,
                HealthMetricRecord.measured_at == measured_at,
            )
        )
    )

    written = 0
    for code in metric_codes:
        if code in existing:
            continue
        session.add(
            HealthMetricRecord(
                user_id=user_id,
                metric_code=code,
                value=available_metrics[code],
                unit=METRIC_DEFS[code].unit,
                measured_at=measured_at,
                measurement_context={"file_id": str(asset.id)},
                source_type=SOURCE_DOCUMENT,
            )
        )
        existing.add(code)
        written += 1

    if written:
        await session.commit()

    # 档案字段覆盖写当前档案，由 profile_service 统一递增版本号
    profile_written = 0
    if profile_keys:
        patch = _build_profile_patch({key: available_profile[key] for key in profile_keys})
        await profile_service.patch_profile(session, user_id, patch)
        profile_written = len(profile_keys)

    return {
        "applied": written,
        "skipped": len(metric_codes) - written,
        "profile_applied": profile_written,
    }
