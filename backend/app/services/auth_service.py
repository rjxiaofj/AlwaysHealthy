import asyncio
import secrets
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import BadCredentials, Forbidden, InvalidHealthData, Unauthorized, UserExists
from app.core.security import (
    create_access_token,
    create_refresh_token,
    digest_token,
    hash_password,
    verify_password,
)
from app.core.timeutil import as_utc
from app.db.models import RefreshToken, User
from app.repositories import chat as chat_repo
from app.repositories import health as repo
from app.schemas.health import LoginIn, NicknamePatchIn, RegisterIn, TokenOut, UserOut
from app.services import captcha_service, security_service


async def _issue(session: AsyncSession, user: User) -> TokenOut:
    access, expires_in = create_access_token(str(user.id), user.role)
    raw_refresh, token_hash, expires_at = create_refresh_token()
    session.add(RefreshToken(user_id=user.id, token_hash=token_hash, expires_at=expires_at))
    await session.commit()
    return TokenOut(
        access_token=access,
        refresh_token=raw_refresh,
        expires_in=expires_in,
        user_id=user.id,
        username=user.username,
        role=user.role,
    )


def user_out(user: User) -> UserOut:
    data = UserOut.model_validate(user)
    return data.model_copy(
        update={"avatar_url": "/api/v1/users/me/avatar" if user.avatar_path else None}
    )


async def update_nickname(session: AsyncSession, user: User, payload: NicknamePatchIn) -> User:
    # 空串按「清空」处理，落库为 NULL，前端回落到 username 显示
    user.nickname = payload.nickname or None
    await session.commit()
    await session.refresh(user)
    return user


async def register(session: AsyncSession, payload: RegisterIn) -> TokenOut:
    if not secrets.compare_digest(payload.password, payload.confirm_password):
        raise InvalidHealthData("两次输入的密码不一致")
    if not captcha_service.consume(payload.captcha_id, payload.captcha_answer):
        raise InvalidHealthData("验证码不正确或已过期，请刷新后重试")
    if await repo.get_user_by_username(session, payload.username):
        raise UserExists("用户名已被占用")
    if payload.role == "admin":
        expected = get_settings().admin_registration_code
        reject_reason = None
        if not expected:
            reject_reason = "管理员注册未开放，请联系系统维护者"
        # 常量时间比较，别让邀请码按字符逐位试出来
        elif not payload.admin_code or not secrets.compare_digest(payload.admin_code, expected):
            reject_reason = "管理员邀请码不正确"
        if reject_reason:
            # 失败分支要先提交审计，审计里只记清洗后的用户名，绝不写邀请码原文
            chat_repo.audit(
                session,
                actor_user_id=None,
                action="register_admin",
                resource_type="user",
                resource_id=security_service.sanitize_account(payload.username),
                result="fail",
                request_id=None,
            )
            await session.commit()
            raise Forbidden(reject_reason)
    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=await asyncio.to_thread(hash_password, payload.password),
        role=payload.role,
    )
    session.add(user)
    await session.flush()
    if payload.role == "admin":
        # 谁能建管理员必须可追溯，这条随 _issue 的 commit 一起落库
        chat_repo.audit(
            session,
            actor_user_id=user.id,
            action="register_admin",
            resource_type="user",
            resource_id=str(user.id),
            result="success",
            request_id=None,
        )
    return await _issue(session, user)


async def login(session: AsyncSession, payload: LoginIn, request_id: str | None = None) -> TokenOut:
    account = security_service.sanitize_account(payload.username)
    # 连续失败达到阈值后直接拒绝，不再进入 Argon2 校验消耗 CPU
    failures = await security_service.recent_login_failure_count(session, account)
    if failures >= security_service.LOGIN_LOCKOUT_THRESHOLD:
        chat_repo.audit(
            session,
            actor_user_id=None,
            action="login",
            resource_type="user",
            resource_id=account,
            result="fail",
            request_id=request_id,
        )
        await session.commit()
        raise Unauthorized("登录失败次数过多，请 15 分钟后再试")
    user = await repo.get_user_by_username(session, payload.username)
    # 用户不存在与密码错误返回同一错误，避免枚举账号
    password_ok = (
        await asyncio.to_thread(verify_password, payload.password, user.password_hash)
        if user is not None
        else False
    )
    if user is None or not password_ok:
        chat_repo.audit(
            session,
            actor_user_id=None,
            action="login",
            resource_type="user",
            resource_id=account,
            result="fail",
            request_id=request_id,
        )
        await security_service.note_login_failure(session, account)
        # 失败分支要单独提交，异常抛出后事务会被丢弃
        await session.commit()
        raise BadCredentials("用户名或密码不正确")
    if user.status != "active":
        chat_repo.audit(
            session,
            actor_user_id=user.id,
            action="login",
            resource_type="user",
            resource_id=str(user.id),
            result="fail",
            request_id=request_id,
        )
        await session.commit()
        raise Unauthorized("账号已停用")
    if payload.expected_role == "admin" and user.role != "admin":
        # 选项卡不是装饰：普通账号从「管理员登录」进来必须被挡住，否则前端
        # 只是换了个按钮文案，用户却会以为自己进了管理通道。
        # 密码是对的，不算登录失败，不触发 note_login_failure 的封禁计数，只留审计。
        chat_repo.audit(
            session,
            actor_user_id=user.id,
            action="login",
            resource_type="user",
            resource_id=str(user.id),
            result="fail",
            request_id=request_id,
        )
        # 失败分支要单独提交，异常抛出后事务会被丢弃
        await session.commit()
        raise Forbidden("该账号不是管理员，请切换为「用户登录」")
    chat_repo.audit(
        session,
        actor_user_id=user.id,
        action="login",
        resource_type="user",
        resource_id=str(user.id),
        result="success",
        request_id=request_id,
    )
    user.last_login_at = datetime.now(UTC)
    return await _issue(session, user)


async def refresh(session: AsyncSession, raw_token: str, request_id: str | None = None) -> TokenOut:
    record = await repo.find_refresh_token(session, digest_token(raw_token))
    now = datetime.now(UTC)

    async def reject(reason: str, *, token_record: RefreshToken | None = record) -> TokenOut:
        # 已轮换的令牌被再次使用通常意味着凭证泄露，留痕
        chat_repo.audit(
            session,
            actor_user_id=token_record.user_id if token_record else None,
            action="token_refresh",
            resource_type="refresh_token",
            resource_id=str(token_record.id) if token_record else None,
            result="fail",
            request_id=request_id,
        )
        await session.commit()
        raise Unauthorized(reason)

    if record is None or record.revoked_at is not None or as_utc(record.expires_at) <= now:
        await reject("刷新令牌无效")
    # 原子抢占：同一刷新令牌的并发请求只有一个能把 revoked_at 从 NULL 改掉，
    # 落败的按重放/失效处理，不能先查后改，否则两边都能看到未撤销状态
    result = await session.execute(
        update(RefreshToken)
        .where(RefreshToken.id == record.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        await reject("刷新令牌无效")
    user = await repo.get_user(session, record.user_id)
    if user is None or user.status != "active":
        # 停用账号的刷新同样留审计；此时刷新令牌已被上面的原子更新撤销
        chat_repo.audit(
            session,
            actor_user_id=record.user_id,
            action="token_refresh",
            resource_type="refresh_token",
            resource_id=str(record.id),
            result="fail",
            request_id=request_id,
        )
        await session.commit()
        raise Unauthorized("账号不可用")
    return await _issue(session, user)


async def logout(session: AsyncSession, raw_token: str, request_id: str | None = None) -> None:
    record = await repo.find_refresh_token(session, digest_token(raw_token))
    if record and record.revoked_at is None:
        record.revoked_at = datetime.now(UTC)
    chat_repo.audit(
        session,
        actor_user_id=record.user_id if record else None,
        action="logout",
        resource_type="refresh_token",
        resource_id=str(record.id) if record else None,
        result="success" if record else "ignored",
        request_id=request_id,
    )
    await session.commit()


async def current_user(session: AsyncSession, user_id: UUID) -> User:
    user = await repo.get_user(session, user_id)
    if user is None or user.status != "active":
        raise Unauthorized("用户不存在")
    return user
