from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, db_session
from app.core.exceptions import FileRejected, NotFound
from app.core.response import ok
from app.core.sse import SSEEventMapper
from app.db.models import User
from app.repositories import chat as chat_repo
from app.schemas.chat import ConversationIn, MessageIn, ResumeIn
from app.services import conversation_service, file_service

router = APIRouter(tags=["conversation"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}
MAX_CHAT_IMAGES = 4


@router.post("/conversations")
async def create_conversation(
    request: Request,
    payload: ConversationIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    conversation = await conversation_service.create(session, user.id, payload.title)
    return ok(request, {"id": str(conversation.id), "thread_id": conversation.thread_id})


@router.get("/conversations")
async def list_conversations(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(request, await conversation_service.list_conversations(session, user.id))


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    thread_id = await conversation_service.delete_conversation(session, user.id, conversation_id)
    await request.app.state.graph_service.drop_thread(thread_id)
    return ok(request, {"deleted": str(conversation_id)})


@router.delete("/conversations")
async def clear_conversations(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    thread_ids = await conversation_service.clear_conversations(session, user.id)
    for thread_id in thread_ids:
        await request.app.state.graph_service.drop_thread(thread_id)
    return ok(request, {"deleted": len(thread_ids)})


@router.get("/conversations/{conversation_id}")
async def conversation_detail(
    conversation_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    conversation = await conversation_service.get_conversation(session, user.id, conversation_id)
    runs = await chat_repo.runs_of_conversation(session, conversation.id)
    # 最近一条等待用户确认的运行。刷新页面后前端靠它把确认卡片画回来，
    # 只在最近五条 run 里找不够稳，这里按会话全量取一次。
    pending_run = next((run for run in runs if run.status == "waiting_user"), None)
    return ok(
        request,
        {
            "id": str(conversation.id),
            "title": conversation.title,
            "status": conversation.status,
            "runs": [
                {
                    "id": str(run.id),
                    "status": run.status,
                    "started_at": run.started_at,
                    "meta": run.meta,
                }
                for run in runs[:5]
            ],
            "pending": (
                {
                    "run_id": str(pending_run.id),
                    "status": pending_run.status,
                    "meta": pending_run.meta,
                }
                if pending_run is not None
                else None
            ),
        },
    )


@router.get("/conversations/{conversation_id}/messages")
async def messages(
    conversation_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(request, await conversation_service.messages(session, user.id, conversation_id))


@router.post("/conversations/{conversation_id}/messages/stream")
async def stream_message(
    conversation_id: UUID,
    payload: MessageIn,
    request: Request,
    user: User = Depends(current_user),
):
    graph_service = request.app.state.graph_service

    async def event_stream():
        yield SSEEventMapper.heartbeat()
        async for event, data in graph_service.start_run(user.id, conversation_id, payload.content):
            yield SSEEventMapper.format(event, data)

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/conversations/{conversation_id}/messages/stream-with-images")
async def stream_message_with_images(
    conversation_id: UUID,
    request: Request,
    content: str = Form(default=""),
    images: list[UploadFile] = File(default=[]),
    user: User = Depends(current_user),
):
    """带图片的消息走这条多部分接口：图片先落临时目录，识别成文字后并进正文。

    纯文本仍可走上面的 JSON 端点，两条分开是为了不破坏已有的 JSON 请求契约。
    """
    graph_service = request.app.state.graph_service
    text = content.strip()
    if not text and not images:
        raise FileRejected("消息正文和图片不能都为空")
    if len(images) > MAX_CHAT_IMAGES:
        raise FileRejected(f"单条消息最多上传 {MAX_CHAT_IMAGES} 张图片")

    saved: list[tuple[str, str]] = []
    try:
        for upload in images:
            saved.append(await file_service.save_chat_image(upload))
    except Exception:
        file_service.cleanup_chat_images([str(path) for path, _mime in saved])
        raise
    image_paths = [str(path) for path, _mime in saved]

    async def event_stream():
        try:
            yield SSEEventMapper.heartbeat()
            async for event, data in graph_service.start_run(user.id, conversation_id, text, saved):
                yield SSEEventMapper.format(event, data)
        finally:
            # 无论成功、失败还是客户端断开，临时图片都只在这次请求生命周期内需要
            file_service.cleanup_chat_images(image_paths)

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/runs/{run_id}")
async def run_detail(
    run_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    run = await chat_repo.run_of(session, user.id, run_id)
    if run is None:
        raise NotFound("运行记录不存在")
    return ok(
        request,
        {
            "id": str(run.id),
            "status": run.status,
            "run_type": run.run_type,
            "started_at": run.started_at,
            "completed_at": run.completed_at,
            "error_code": run.error_code,
            "meta": run.meta,
        },
    )


@router.post("/runs/{run_id}/resume/stream")
async def resume_run(
    run_id: UUID,
    payload: ResumeIn,
    request: Request,
    user: User = Depends(current_user),
):
    graph_service = request.app.state.graph_service

    async def event_stream():
        yield SSEEventMapper.heartbeat()
        async for event, data in graph_service.resume_run(user.id, run_id, payload):
            yield SSEEventMapper.format(event, data)

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=SSE_HEADERS)
