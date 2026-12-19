from uuid import UUID

from fastapi import APIRouter, Depends, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, db_session, request_id
from app.core.response import ok
from app.db.models import User
from app.repositories import chat as chat_repo
from app.schemas.report import ReportRecordIn, ReportRecordPatchIn
from app.services import file_service, report_analysis_service, report_record_service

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
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """往报告记录里传文件。只做准入与落盘，不解析。

    返回 parse_status='pending' 是事实：文件已经存好了，识别还没跑。
    识别由用户点「AI 识别」或后续生成分析时统一触发，见 `/files/{file_id}/parse`。
    """
    await report_record_service.detail(session, user.id, record_id)
    asset = await file_service.save_upload(session, user.id, file, report_record_id=record_id)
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
        {
            "id": str(asset.id),
            "original_filename": asset.original_filename,
            "parse_status": asset.parse_status,
            "parse_message": asset.parse_message,
        },
        "文件已上传，等待识别",
    )


@router.post("/reports/records/{record_id}/analyze")
async def analyze_record(
    record_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """对整条记录生成 AI 分析。

    只吃已经识别出来的字段，不会边传边分析。结果落 `report_records.ai_analysis`，
    下次打开直接读，不会重跑模型。
    """
    analysis = await report_analysis_service.analyze(session, user.id, record_id)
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
    return ok(request, analysis, "分析已生成")


@router.delete("/reports/records/{record_id}/analyze")
async def clear_record_analysis(
    record_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """清掉分析结果，下次重新生成。文件与识别结果都不动。"""
    await report_analysis_service.clear_analysis(session, user.id, record_id)
    return ok(request, None, "分析已清除")


@router.post("/reports/records/{record_id}/files/{file_id}/parse")
async def parse_record_file(
    record_id: UUID,
    file_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """对这条记录下的某份文件跑 AI 识别。识别结果落在文件上，重复调用会覆盖。

    这是唯一会调模型的入口。拆出来之后上传不再受模型响应时长影响，
    一份 PDF 解析三十秒也不会让用户以为文件没传上去。
    """
    await report_record_service.detail(session, user.id, record_id)
    asset = await file_service.parse_file(session, user.id, file_id)
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="report_record_parse",
        resource_type="report_record",
        resource_id=str(record_id),
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    return ok(
        request,
        {
            "id": str(asset.id),
            "parse_status": asset.parse_status,
            "parse_message": asset.parse_message,
        },
        "识别完成",
    )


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
        headers={"X-Content-Type-Options": "nosniff"},
    )
