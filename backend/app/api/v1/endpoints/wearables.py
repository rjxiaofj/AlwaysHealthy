from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, db_session
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.response import ok
from app.db.models import User
from app.services import wearable_service

router = APIRouter(tags=["wearable"])
log = get_logger(__name__)


def _frontend_redirect(**params: str) -> RedirectResponse:
    target = get_settings().huawei_frontend_redirect
    separator = "&" if "?" in target else "?"
    return RedirectResponse(f"{target}{separator}{urlencode(params)}")


@router.get("/wearables/huawei")
async def huawei_status(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    status = await wearable_service.status_for_session(session, user.id)
    return ok(request, status.model_dump(mode="json"))


@router.get("/wearables/huawei/authorize")
async def huawei_authorize(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    url = await wearable_service.authorize_url(session, user.id)
    return ok(request, {"url": url})


@router.get("/wearables/huawei/callback")
async def huawei_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    error_description: str | None = Query(default=None),
    session: AsyncSession = Depends(db_session),
):
    """华为授权页回跳。浏览器不会带 Authorization，身份只从签名 state 里取。"""
    if error:
        log.warning("huawei authorize denied: %s", error_description or error)
        return _frontend_redirect(wearable="error", message=error_description or "华为授权被取消")
    if not get_settings().huawei_configured:
        return _frontend_redirect(wearable="error", message="华为健康服务未配置")
    try:
        await wearable_service.handle_callback(session, code or "", state or "")
    except AppError as exc:
        log.warning("huawei callback failed: %s", exc.message)
        return _frontend_redirect(wearable="error", message=exc.message)
    return _frontend_redirect(wearable="connected")


@router.post("/wearables/huawei/sync")
async def huawei_sync(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    result = await wearable_service.sync_steps(session, user.id)
    return ok(request, result.model_dump(mode="json"), "步数已同步")


@router.delete("/wearables/huawei")
async def huawei_unbind(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    await wearable_service.unbind(session, user.id)
    return ok(request, None, "已解除华为手表绑定")