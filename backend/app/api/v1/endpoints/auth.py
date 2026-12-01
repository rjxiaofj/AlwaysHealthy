from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, db_session, request_id
from app.core.response import ok
from app.db.models import User
from app.schemas.health import LoginIn, NicknamePatchIn, RefreshIn, RegisterIn
from app.services import auth_service, captcha_service, file_service

router = APIRouter(tags=["auth"])


@router.get("/auth/captcha")
async def captcha(request: Request):
    return ok(request, captcha_service.issue())


@router.post("/auth/register")
async def register(request: Request, payload: RegisterIn, session: AsyncSession = Depends(db_session)):
    tokens = await auth_service.register(session, payload)
    return ok(request, tokens.model_dump())


@router.post("/auth/login")
async def login(request: Request, payload: LoginIn, session: AsyncSession = Depends(db_session)):
    tokens = await auth_service.login(session, payload, request_id(request))
    return ok(request, tokens.model_dump())


@router.post("/auth/refresh")
async def refresh(request: Request, payload: RefreshIn, session: AsyncSession = Depends(db_session)):
    tokens = await auth_service.refresh(session, payload.refresh_token, request_id(request))
    return ok(request, tokens.model_dump())


@router.post("/auth/logout")
async def logout(request: Request, payload: RefreshIn, session: AsyncSession = Depends(db_session)):
    await auth_service.logout(session, payload.refresh_token, request_id(request))
    return ok(request, None, "已退出")


@router.get("/users/me")
async def me(request: Request, user: User = Depends(current_user)):
    return ok(request, auth_service.user_out(user).model_dump(mode="json"))


@router.patch("/users/me")
async def patch_me(
    request: Request,
    payload: NicknamePatchIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    updated = await auth_service.update_nickname(session, user, payload)
    return ok(request, auth_service.user_out(updated).model_dump(mode="json"), "昵称已更新")


@router.put("/users/me/avatar")
async def upload_avatar(
    request: Request,
    upload: UploadFile = File(...),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    updated = await file_service.save_avatar(session, user, upload)
    return ok(request, auth_service.user_out(updated).model_dump(mode="json"), "头像已更新")


@router.get("/users/me/avatar")
async def avatar(user: User = Depends(current_user)):
    path, mime = file_service.resolve_avatar(user)
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, no-cache"})
