from uuid import UUID

from fastapi import APIRouter, Depends, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, db_session, request_id
from app.core.response import ok
from app.db.models import User
from app.repositories import chat as chat_repo
from app.schemas.report import ReportRecordIn, ReportRecordPatchIn
from app.services import file_service, report_record_service

router = APIRouter(tags=["report-record"])


@router.get("/reports/records")
async def list_records(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(request, await report_record_service.list_records(session, user.id))


@router.post("/reports/records")
async def create_record(
    request: Request,
    payload: ReportRecordIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    data = await report_record_service.create_record(session, user.id, payload)
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="report_record_create",
        resource_type="report_record",
        resource_id=str(data["id"]),
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    return ok(request, data, "报告记录已创建")


@router.get("/reports/records/{record_id}")
async def record_detail(
    record_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(request, await report_record_service.detail(session, user.id, record_id))


@router.patch("/reports/records/{record_id}")
async def update_record(
    record_id: UUID,
    payload: ReportRecordPatchIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(
        request,
        await report_record_service.update_record(session, user.id, record_id, payload),
        "报告记录已更新",
    )


@router.delete("/reports/records/{record_id}")
async def delete_record(
    record_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    await report_record_service.delete_record(session, user.id, record_id)
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="report_record_delete",
        resource_type="report_record",
        resource_id=str(record_id),
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    return ok(request, None, "报告记录已删除")


@router.post("/reports/records/{record_id}/files")
async def upload_record_file(
    record_id: UUID,
    request: Request,
    file: UploadFile,
    auto_parse: bool = True,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """往报告记录里传文件。先确认记录属于本人，再走统一的准入与（可选）解析。"""
    await report_record_service.detail(session, user.id, record_id)
    asset = await file_service.save_upload(
        session,
        user.id,
        file,
        report_record_id=record_id,
        auto_parse=auto_parse,
    )
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="report_record_upload",
        resource_type="report_record",
        resource_id=str(record_id),
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    return ok(
        request,
        {"id": str(asset.id), "parse_status": asset.parse_status, "parse_message": asset.parse_message},
        "文件已上传",
    )


@router.post("/reports/records/{record_id}/analyze")
async def analyze_record(
    record_id: UUID,
    request: Request,
    force: bool = False,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """一次性对该报告记录下的全部文件执行识别与 AI 综合分析。"""
    data = await report_record_service.analyze_record(session, user.id, record_id, force=force)
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="report_record_analyze",
        resource_type="report_record",
        resource_id=str(record_id),
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    return ok(request, data, "AI 分析完成")


@router.post("/reports/records/{record_id}/files/{file_id}")
async def attach_record_file(
    record_id: UUID,
    file_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """把已上传但未归档的旧文件挂到这条记录。"""
    return ok(
        request,
        await report_record_service.attach_file(session, user.id, record_id, file_id),
        "文件已归档",
    )


@router.delete("/reports/records/{record_id}/files/{file_id}")
async def detach_record_file(
    record_id: UUID,
    file_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    await report_record_service.detach_file(session, user.id, record_id, file_id)
    return ok(request, None, "文件已移出记录")


@router.get("/files/{file_id}/preview")
async def preview_file(
    file_id: UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """浏览器内预览。只允许图片与 PDF 内联打开，Office 文件一律按下载处理，
    避免把用户上传的 HTML/SVG 之类当成页面渲染。"""
    path, asset = await file_service.resolve_file(session, user.id, file_id)
    inline = asset.mime_type in {"application/pdf", "image/jpeg", "image/png", "image/webp"}
    return FileResponse(
        path,
        media_type=asset.mime_type,
        filename=asset.original_filename,
        content_disposition_type="inline" if inline else "attachment",
    )
