from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, db_session, request_id
from app.core.response import ok, paged
from app.db.models import User
from app.repositories import chat as chat_repo
from app.schemas.admin import (
    AgentConfigPatchIn,
    KnowledgeSourceIn,
    KnowledgeSourcePatchIn,
    RolePatchIn,
    RuntimePatchIn,
    StatusPatchIn,
)
from app.services import admin_service, knowledge_service
from app.tools.knowledge_base.retriever import reload_retriever

router = APIRouter(prefix="/admin", tags=["admin"])


def _apply_retriever(request: Request):
    """知识库文件被改过之后，把新索引实例换到端点和图持有的那一份引用上。

    图节点是 `partial(node, deps=deps)` 绑定的，`deps` 是同一个对象，
    所以改 `deps.retriever` 就生效，不需要重建整张图。
    """
    retriever = reload_retriever()
    request.app.state.retriever = retriever
    deps = getattr(request.app.state, "graph_deps", None)
    if deps is not None:
        deps.retriever = retriever
    return retriever


@router.get("/overview")
async def overview(
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(request, await admin_service.overview(session))


@router.get("/analytics")
async def analytics(
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    """可视化看板数据：账号分布、7 日新增与登录失败曲线、审计动作 Top N、事件分级、工作流状态。"""
    return ok(request, await admin_service.analytics(session))


@router.get("/audit-timeline")
async def audit_timeline(
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    """审计折线：近 14 天每个动作一条线，外加失败明细，供折线下方当日志看。"""
    return ok(request, await admin_service.audit_timeline(session))


@router.get("/incidents/overview")
async def incident_overview(
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    """安全事件可视化：分级分布、处置进度、近 7 天发生趋势。"""
    return ok(request, await admin_service.incident_overview(session))


@router.get("/users")
async def list_users(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    keyword: str | None = Query(default=None),
    role: str | None = Query(default=None),
    status: str | None = Query(default=None),
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    items, total = await admin_service.list_users(
        session, page, page_size, keyword=keyword, role=role, status=status
    )
    return paged(request, items, total, page, page_size)


@router.patch("/users/{user_id}/role")
async def set_role(
    request: Request,
    user_id: UUID,
    payload: RolePatchIn,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    data = await admin_service.set_role(
        session, actor=user, target_id=user_id, role=payload.role, request_id=request_id(request)
    )
    return ok(request, data, "角色已更新")


@router.patch("/users/{user_id}/status")
async def set_status(
    request: Request,
    user_id: UUID,
    payload: StatusPatchIn,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    data = await admin_service.set_status(
        session, actor=user, target_id=user_id, status=payload.status, request_id=request_id(request)
    )
    return ok(request, data, "账号状态已更新")


@router.delete("/users/{user_id}")
async def delete_user(
    request: Request,
    user_id: UUID,
    confirm_username: str = Query(...),
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    await admin_service.delete_user(
        session,
        actor=user,
        target_id=user_id,
        confirm_username=confirm_username,
        request_id=request_id(request),
    )
    return ok(request, None, "账号已删除")


@router.get("/audit-logs")
async def list_audits(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    action: str | None = Query(default=None),
    actor_user_id: UUID | None = Query(default=None),
    result: str | None = Query(default=None),
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    items, total = await admin_service.list_audits(
        session, page, page_size, action=action, actor_user_id=actor_user_id, result=result
    )
    return paged(request, items, total, page, page_size)


@router.get("/incidents")
async def list_incidents(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(
        request,
        await admin_service.list_incidents(session, limit, status=status, severity=severity),
    )


@router.post("/incidents/{incident_id}/resolve")
async def resolve_incident(
    request: Request,
    incident_id: UUID,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    data = await admin_service.resolve_incident(
        session, actor=user, incident_id=incident_id, request_id=request_id(request)
    )
    return ok(request, data, "事件已处置")


@router.get("/runtime")
async def get_runtime(
    request: Request,
    user: User = Depends(admin_user),
):
    return ok(request, admin_service.get_runtime())


@router.patch("/runtime")
async def set_runtime(
    request: Request,
    payload: RuntimePatchIn,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    data = admin_service.set_runtime(
        actor=user, session=session, payload=payload, request_id=request_id(request)
    )
    await session.commit()
    return ok(request, data, "运行配置已更新")


@router.get("/agents")
async def list_agents(
    request: Request,
    user: User = Depends(admin_user),
):
    graph_service = getattr(request.app.state, "graph_service", None)
    return ok(request, admin_service.agent_status(graph_service))


@router.patch("/agents/{name}")
async def update_agent_config(
    name: str,
    payload: AgentConfigPatchIn,
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    """改单个 Agent 的独立模型端点（base_url / model / api_key / temperature / timeout）。"""
    data = admin_service.set_agent_config(
        actor=user, session=session, name=name, payload=payload, request_id=request_id(request)
    )
    await session.commit()
    return ok(request, data, "Agent 配置已更新")


@router.get("/workflow-stats")
async def workflow_stats(
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(request, await admin_service.workflow_stats(session))


@router.get("/knowledge")
async def knowledge_status(
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    retriever = getattr(request.app.state, "retriever", None)
    return ok(request, await admin_service.knowledge_status(session, retriever))


@router.get("/knowledge/sources")
async def list_knowledge_sources(
    request: Request,
    keyword: str | None = Query(default=None),
    effective_status: str | None = Query(default=None),
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    rows = await knowledge_service.list_sources(session)
    items = [
        row
        for row in rows
        if (not keyword or keyword.lower() in f"{row['source_id']}{row['title']}{row['issuing_org']}".lower())
        and (not effective_status or row["effective_status"] == effective_status)
    ]
    retriever = getattr(request.app.state, "retriever", None)
    return ok(
        request,
        {
            "items": items,
            "total": len(items),
            "chunks": getattr(retriever, "size", 0),
        },
    )


@router.get("/knowledge/sources/{source_id}")
async def knowledge_source_detail(
    source_id: str,
    request: Request,
    user: User = Depends(admin_user),
):
    return ok(request, knowledge_service.detail_of(source_id))


@router.post("/knowledge/import")
async def import_knowledge_source(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    """导入已经切好的 Markdown。文件头有 source_id 就沿用，否则按文件名生成。"""
    content = await file.read(2 * 1024 * 1024 + 1)
    data = await knowledge_service.import_source(session, file.filename or "upload.md", content)
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="import_knowledge_source",
        resource_type="knowledge_source",
        resource_id=data.get("source_id", ""),
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    _apply_retriever(request)
    return ok(request, data, "资料已导入")


@router.post("/knowledge/sources")
async def create_knowledge_source(
    request: Request,
    payload: KnowledgeSourceIn,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    data = await knowledge_service.create_source(session, payload.model_dump())
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="create_knowledge_source",
        resource_type="knowledge_source",
        resource_id=payload.source_id,
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    _apply_retriever(request)
    return ok(request, data, "资料已入库")


@router.patch("/knowledge/sources/{source_id}")
async def update_knowledge_source(
    source_id: str,
    request: Request,
    payload: KnowledgeSourcePatchIn,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    changes = payload.model_dump(exclude_unset=True)
    data = await knowledge_service.update_source(session, source_id, changes)
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="update_knowledge_source",
        resource_type="knowledge_source",
        resource_id=source_id,
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    _apply_retriever(request)
    return ok(request, data, "资料已更新")


@router.delete("/knowledge/sources/{source_id}")
async def delete_knowledge_source(
    source_id: str,
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    await knowledge_service.delete_source(session, source_id)
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="delete_knowledge_source",
        resource_type="knowledge_source",
        resource_id=source_id,
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    _apply_retriever(request)
    return ok(request, None, "资料已删除")


@router.post("/knowledge/reindex")
async def reindex_knowledge(
    request: Request,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(db_session),
):
    """手动重建索引。改了服务器上的 md 文件、或者换了检索通道之后用这个。"""
    synced = await knowledge_service.sync_sources(session)
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="reindex_knowledge",
        resource_type="knowledge_base",
        resource_id="all",
        result="success",
        request_id=request_id(request),
    )
    await session.commit()
    retriever = _apply_retriever(request)
    return ok(request, {"synced": synced, "chunks": getattr(retriever, "size", 0)}, "索引已重建")
