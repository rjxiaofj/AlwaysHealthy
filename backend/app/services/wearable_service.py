"""华为手表绑定与步数同步。

绑定状态只表达授权是否可用，不表达“设备在线”。没有授权就没有数据，
所有设备读数以 pending 写入，是否进入评估由质量状态列决定，不由这里决定。
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.exceptions import Conflict
from app.core.logging import get_logger
from app.core.timeutil import as_utc
from app.db.models import HealthMetricRecord, User, WearableBinding, WearableOAuthState
from app.integrations.huawei_health import HuaweiHealthClient, HuaweiHealthError, day_end_utc
from app.integrations.wearable import QUALITY_PENDING, SOURCE_WEARABLE
from app.repositories import wearable as wearable_repo
from app.schemas.wearable import WearableStatusOut, WearableSyncOut

log = get_logger(__name__)

PROVIDER = "huawei"
STATE_TTL_SECONDS = 600
SYNC_METRIC = "steps"


def _client() -> HuaweiHealthClient:
    return HuaweiHealthClient()


def _state_hash(raw: str) -> str:
    return sha256(raw.encode()).hexdigest()


async def status_for_session(session: AsyncSession, user_id: UUID) -> WearableStatusOut:
    settings = get_settings()
    binding = await wearable_repo.binding_of(session, user_id, PROVIDER)
    return WearableStatusOut(
        provider=PROVIDER,
        configured=settings.huawei_configured,
        bound=binding is not None and binding.status == "connected",
        status=binding.status if binding else "unbound",
        scope=binding.scope if binding else (settings.huawei_scope or None),
        access_expires_at=binding.access_expires_at if binding else None,
        last_sync_at=binding.last_sync_at if binding else None,
        last_error=binding.last_error if binding else None,
        sync_metric=SYNC_METRIC,
    )


async def issue_state(session: AsyncSession, user_id: UUID) -> str:
    """生成一次性随机 state，库里只留哈希。URL 里不携带任何用户身份。"""
    now = datetime.now(UTC)
    await wearable_repo.purge_expired_states(session, user_id, PROVIDER, now)
    raw = token_urlsafe(32)
    await wearable_repo.add_state(
        session,
        WearableOAuthState(
            user_id=user_id,
            provider=PROVIDER,
            state_hash=_state_hash(raw),
            expires_at=now + timedelta(seconds=STATE_TTL_SECONDS),
            created_at=now,
        ),
    )
    await session.commit()
    return raw


async def authorize_url(session: AsyncSession, user_id: UUID) -> str:
    client = _client()
    if not client.configured:
        raise Conflict("华为健康服务未配置，请先在部署环境填写 HUAWEI_CLIENT_ID 与 HUAWEI_CLIENT_SECRET")
    return client.authorization_url(await issue_state(session, user_id))


async def handle_callback(session: AsyncSession, code: str, state: str) -> WearableBinding:
    if not code or not state:
        raise Conflict("华为回调缺少授权码")
    client = _client()
    if not client.configured:
        raise Conflict("华为健康服务未配置")

    state_row = await wearable_repo.state_of(session, _state_hash(state), PROVIDER)
    if state_row is None or as_utc(state_row.expires_at) <= datetime.now(UTC):
        raise Conflict("绑定状态已过期或无效，请重新发起绑定")
    user_id = state_row.user_id
    # 一次性消费：无论后面换 token 成功与否，同一个 state 都不能再用
    await wearable_repo.delete_state(session, state_row)
    await session.commit()

    user = await session.get(User, user_id)
    if user is None:
        raise Conflict("绑定账号不存在")

    try:
        token = await client.exchange_code(code)
    except HuaweiHealthError as exc:
        log.warning("huawei token exchange failed: %s", exc.message)
        raise Conflict(exc.message) from exc

    now = datetime.now(UTC)
    binding = await wearable_repo.binding_of(session, user_id, PROVIDER)
    if binding is None:
        binding = WearableBinding(user_id=user_id, provider=PROVIDER)
        session.add(binding)
    binding.status = "connected"
    binding.access_token_enc = encrypt_secret(token.access_token)
    binding.refresh_token_enc = encrypt_secret(token.refresh_token) if token.refresh_token else None
    binding.access_expires_at = now + timedelta(seconds=token.expires_in)
    binding.refresh_expires_at = (
        now + timedelta(seconds=token.refresh_expires_in) if token.refresh_expires_in else None
    )
    binding.scope = token.scope or client.scope
    binding.external_user_id = token.open_id
    binding.last_error = None
    await session.commit()
    await session.refresh(binding)
    return binding


async def unbind(session: AsyncSession, user_id: UUID) -> bool:
    removed = await wearable_repo.delete_binding(session, user_id, PROVIDER)
    if removed:
        await session.commit()
    return removed


async def _usable_access_token(session: AsyncSession, binding: WearableBinding, client: HuaweiHealthClient) -> str:
    access_token = decrypt_secret(binding.access_token_enc)
    if access_token is None:
        binding.status = "reauth_required"
        binding.last_error = "授权令牌无法解密，请重新绑定"
        await session.commit()
        raise Conflict("华为授权已失效，请重新绑定")

    expires_at = as_utc(binding.access_expires_at) if binding.access_expires_at else None
    if expires_at is None or expires_at <= datetime.now(UTC) + timedelta(seconds=60):
        refresh_raw = decrypt_secret(binding.refresh_token_enc) if binding.refresh_token_enc else None
        if refresh_raw is None:
            binding.status = "reauth_required"
            binding.last_error = "授权已过期，请重新绑定"
            await session.commit()
            raise Conflict("华为授权已过期，请重新绑定")
        try:
            token = await client.refresh(refresh_raw)
        except HuaweiHealthError as exc:
            binding.status = "reauth_required"
            binding.last_error = exc.message[:255]
            await session.commit()
            raise Conflict(exc.message) from exc
        now = datetime.now(UTC)
        binding.access_token_enc = encrypt_secret(token.access_token)
        if token.refresh_token:
            binding.refresh_token_enc = encrypt_secret(token.refresh_token)
        binding.access_expires_at = now + timedelta(seconds=token.expires_in)
        if token.refresh_expires_in:
            binding.refresh_expires_at = now + timedelta(seconds=token.refresh_expires_in)
        binding.scope = token.scope or binding.scope
        binding.status = "connected"
        binding.last_error = None
        await session.commit()
        access_token = token.access_token
    return access_token


async def sync_steps(session: AsyncSession, user_id: UUID) -> WearableSyncOut:
    settings = get_settings()
    binding = await wearable_repo.binding_of(session, user_id, PROVIDER)
    if binding is None or binding.status != "connected":
        raise Conflict("尚未绑定华为手表")
    client = _client()
    if not client.configured:
        raise Conflict("华为健康服务未配置")

    access_token = await _usable_access_token(session, binding, client)
    try:
        days = await client.fetch_step_days(access_token, user_id, settings.huawei_sync_days)
    except HuaweiHealthError as exc:
        binding.last_error = exc.message[:255]
        if exc.code == 401:
            binding.status = "reauth_required"
        await session.commit()
        raise Conflict(exc.message) from exc

    written = 0
    updated = 0
    for day, total in days:
        measured_at = day_end_utc(day)
        existing = await session.scalar(
            select(HealthMetricRecord).where(
                HealthMetricRecord.user_id == user_id,
                HealthMetricRecord.metric_code == SYNC_METRIC,
                HealthMetricRecord.source_type == SOURCE_WEARABLE,
                HealthMetricRecord.measured_at == measured_at,
            )
        )
        if existing is None:
            session.add(
                HealthMetricRecord(
                    user_id=user_id,
                    metric_code=SYNC_METRIC,
                    value=total,
                    unit="步",
                    measured_at=measured_at,
                    quality_status=QUALITY_PENDING,
                    measurement_context={"provider": PROVIDER, "device_type": "huawei-watch"},
                    source_type=SOURCE_WEARABLE,
                )
            )
            written += 1
        else:
            existing.value = total
            existing.quality_status = QUALITY_PENDING
            updated += 1

    synced_at = datetime.now(UTC)
    binding.last_sync_at = synced_at
    binding.last_error = None
    await session.commit()
    return WearableSyncOut(
        provider=PROVIDER,
        written=written,
        updated=updated,
        days=len(days),
        last_sync_at=synced_at,
    )