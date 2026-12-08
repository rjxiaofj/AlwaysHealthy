from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WearableBinding, WearableDevice, WearableOAuthState

# 四类来源的 provider 取值。写错一个字就等于让设备从台账里消失，集中在这里
PROVIDER_HUAWEI = "huawei"
PROVIDER_XIAOMI = "xiaomi"
PROVIDER_BLUETOOTH = "bluetooth"
PROVIDER_FILE = "file"
PROVIDERS = (PROVIDER_HUAWEI, PROVIDER_XIAOMI, PROVIDER_BLUETOOTH, PROVIDER_FILE)
# 只有这两类走云侧 OAuth，令牌存在 wearable_bindings
OAUTH_PROVIDERS = (PROVIDER_HUAWEI, PROVIDER_XIAOMI)


async def binding_of(session: AsyncSession, user_id: UUID, provider: str) -> WearableBinding | None:
    return await session.scalar(
        select(WearableBinding).where(
            WearableBinding.user_id == user_id,
            WearableBinding.provider == provider,
        )
    )


async def delete_binding(session: AsyncSession, user_id: UUID, provider: str) -> bool:
    row = await binding_of(session, user_id, provider)
    if row is None:
        return False
    await session.delete(row)
    return True


async def purge_expired_states(session: AsyncSession, user_id: UUID, provider: str, now: datetime) -> None:
    await session.execute(
        delete(WearableOAuthState).where(
            WearableOAuthState.user_id == user_id,
            WearableOAuthState.provider == provider,
            WearableOAuthState.expires_at <= now,
        )
    )


async def add_state(session: AsyncSession, state: WearableOAuthState) -> None:
    session.add(state)


async def state_of(session: AsyncSession, state_hash: str, provider: str) -> WearableOAuthState | None:
    return await session.scalar(
        select(WearableOAuthState).where(
            WearableOAuthState.state_hash == state_hash,
            WearableOAuthState.provider == provider,
        )
    )


async def delete_state(session: AsyncSession, row: WearableOAuthState) -> None:
    await session.delete(row)


# ---------- 设备台账 ----------


async def devices_of(session: AsyncSession, user_id: UUID) -> list[WearableDevice]:
    rows = await session.scalars(
        select(WearableDevice).where(WearableDevice.user_id == user_id).order_by(WearableDevice.created_at)
    )
    return list(rows)


async def device_of(session: AsyncSession, user_id: UUID, device_id: UUID) -> WearableDevice | None:
    return await session.scalar(
        select(WearableDevice).where(
            WearableDevice.id == device_id,
            WearableDevice.user_id == user_id,
        )
    )


async def device_of_external(
    session: AsyncSession, user_id: UUID, provider: str, external_id: str
) -> WearableDevice | None:
    """按厂商侧设备标识找台账行。

    蓝牙的 external_id 是浏览器生成的本地标识，同一用户在同一浏览器重复连接不该多出
    第二行，所以用 user_id + provider + external_id 三元组去重。
    """
    return await session.scalar(
        select(WearableDevice).where(
            WearableDevice.user_id == user_id,
            WearableDevice.provider == provider,
            WearableDevice.external_id == external_id,
        )
    )


async def add_device(session: AsyncSession, device: WearableDevice) -> None:
    session.add(device)


async def delete_device(session: AsyncSession, user_id: UUID, device_id: UUID) -> bool:
    row = await device_of(session, user_id, device_id)
    if row is None:
        return False
    await session.delete(row)
    return True