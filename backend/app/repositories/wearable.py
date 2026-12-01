from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WearableBinding, WearableOAuthState


async def binding_of(session: AsyncSession, user_id: UUID, provider: str = "huawei") -> WearableBinding | None:
    return await session.scalar(
        select(WearableBinding).where(
            WearableBinding.user_id == user_id,
            WearableBinding.provider == provider,
        )
    )


async def delete_binding(session: AsyncSession, user_id: UUID, provider: str = "huawei") -> bool:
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