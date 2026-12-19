"""可穿戴设备接入：绑定、同步、设备台账与读数写入。

四类来源各走各的通道，`provider` 分别取 `huawei` / `xiaomi` / `bluetooth` / `file`，
不互相冒充。绑定状态只表达授权是否可用，不表达「设备在线」；没有授权就没有数据。

所有设备读数一律以 `pending` 写入，是否进入评估快照由质量状态列决定，不由这里决定。
用户在趋势页逐日确认后才转 `user_confirmed`，确认动作落 `verified_by_user_id` 与
`verified_at`，一次性消费，不提供批量默认确认。
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.exceptions import Conflict, InvalidHealthData, NotFound
from app.core.logging import get_logger
from app.core.timeutil import as_utc
from app.db.models import HealthMetricRecord, User, WearableBinding, WearableDevice, WearableOAuthState
from app.integrations.huawei_health import HuaweiHealthClient, HuaweiHealthError, day_end_utc
from app.integrations.wearable import (
    QUALITY_PENDING,
    QUALITY_USER_CONFIRMED,
    QUALITY_VERIFIED,
    SOURCE_WEARABLE,
)
from app.repositories import wearable as wearable_repo
from app.schemas.wearable import (
    WearableDeviceOut,
    WearableReadingIn,
    WearableStatusOut,
    WearableSyncOut,
)

log = get_logger(__name__)

PROVIDER_HUAWEI = wearable_repo.PROVIDER_HUAWEI
PROVIDER_XIAOMI = wearable_repo.PROVIDER_XIAOMI
PROVIDER_BLUETOOTH = wearable_repo.PROVIDER_BLUETOOTH
PROVIDER_FILE = wearable_repo.PROVIDER_FILE
# 旧名保留：华为通道的调用方与测试都按这个名字引用
PROVIDER = PROVIDER_HUAWEI

STATE_TTL_SECONDS = 600
SYNC_METRIC = "steps"
# 蓝牙只接三类标准 GATT 服务对应的指标：体重秤、心率带、血压计
BLUETOOTH_METRICS = {"weight_kg", "heart_rate", "systolic_bp", "diastolic_bp"}

# 设备状态：只表达台账里的设备处境，不用来表达医疗结论
DEVICE_PENDING_AUTH = "pending_auth"
DEVICE_CONNECTED = "connected"
DEVICE_PAUSED = "paused"
DEVICE_UNBOUND = "unbound"
DEVICE_STATUSES = (DEVICE_PENDING_AUTH, DEVICE_CONNECTED, DEVICE_PAUSED, DEVICE_UNBOUND)


def _client() -> HuaweiHealthClient:
    return HuaweiHealthClient()


def _state_hash(raw: str) -> str:
    return sha256(raw.encode()).hexdigest()


# ---------- 华为：绑定状态 ----------


async def status_for_session(session: AsyncSession, user_id: UUID) -> WearableStatusOut:
    settings = get_settings()
    binding = await wearable_repo.binding_of(session, user_id, PROVIDER_HUAWEI)
    devices = await wearable_repo.devices_of(session, user_id)
    return WearableStatusOut(
        provider=PROVIDER_HUAWEI,
        configured=settings.huawei_configured,
        bound=binding is not None and binding.status == "connected",
        status=binding.status if binding else "unbound",
        scope=binding.scope if binding else (settings.huawei_scope or None),
        access_expires_at=binding.access_expires_at if binding else None,
        last_sync_at=binding.last_sync_at if binding else None,
        last_error=binding.last_error if binding else None,
        sync_metric=SYNC_METRIC,
        devices=[WearableDeviceOut.model_validate(item) for item in devices],
    )


async def issue_state(session: AsyncSession, user_id: UUID) -> str:
    """生成一次性随机 state，库里只留哈希。URL 里不携带任何用户身份。"""
    now = datetime.now(UTC)
    await wearable_repo.purge_expired_states(session, user_id, PROVIDER_HUAWEI, now)
    raw = token_urlsafe(32)
    await wearable_repo.add_state(
        session,
        WearableOAuthState(
            user_id=user_id,
            provider=PROVIDER_HUAWEI,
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

    state_row = await wearable_repo.state_of(session, _state_hash(state), PROVIDER_HUAWEI)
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
    binding = await wearable_repo.binding_of(session, user_id, PROVIDER_HUAWEI)
    if binding is None:
        binding = WearableBinding(user_id=user_id, provider=PROVIDER_HUAWEI)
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

    # 绑定成功同时补一条设备台账行。绑定了却不在台账里，趋势页的设备卡片就没有来源
    device = await wearable_repo.device_of_external(session, user_id, PROVIDER_HUAWEI, token.open_id or user_id.hex)
    if device is None:
        session.add(
            WearableDevice(
                user_id=user_id,
                provider=PROVIDER_HUAWEI,
                device_name="华为手表",
                device_model="HUAWEI WATCH",
                external_id=token.open_id or user_id.hex,
                status=DEVICE_CONNECTED,
                capibility=["steps"],
            )
        )
    else:
        device.status = DEVICE_CONNECTED
        device.last_error = None

    await session.commit()
    await session.refresh(binding)
    return binding


async def unbind(session: AsyncSession, user_id: UUID, provider: str = PROVIDER_HUAWEI) -> bool:
    """解除绑定时只删绑定行与令牌，设备台账行转 unbound 保留。

    已同步的读数不删：那是用户的历史记录，解绑不等于把历史抹掉。
    """
    removed = await wearable_repo.delete_binding(session, user_id, provider)
    for device in await wearable_repo.devices_of(session, user_id):
        if device.provider == provider:
            device.status = DEVICE_UNBOUND
            device.last_error = None
    if removed:
        await session.commit()
    return removed


async def _usable_access_token(
    session: AsyncSession, binding: WearableBinding, client: HuaweiHealthClient
) -> str:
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


# ---------- 华为：步数同步 ----------


async def _upsert_metric(
    session: AsyncSession,
    user_id: UUID,
    metric_code: str,
    value: float,
    unit: str,
    measured_at: datetime,
    provider: str,
    device_type: str,
) -> bool:
    """按 user + metric + provider + measured_at 幂等写入。返回是否新增。

    重复同步命中同一行并覆盖值，不新增重复记录；不同 provider 同一时间戳各自成行，
    不能互相覆盖。已确认过的行值变了要退回 pending 并清掉确认凭据，要求用户重新确认。
    """
    candidates = await session.scalars(
        select(HealthMetricRecord).where(
            HealthMetricRecord.user_id == user_id,
            HealthMetricRecord.metric_code == metric_code,
            HealthMetricRecord.source_type == SOURCE_WEARABLE,
            HealthMetricRecord.measured_at == measured_at,
        )
    )
    existing = next(
        (row for row in candidates if (row.measurement_context or {}).get("provider") == provider),
        None,
    )
    if existing is None:
        session.add(
            HealthMetricRecord(
                user_id=user_id,
                metric_code=metric_code,
                value=value,
                unit=unit,
                measured_at=measured_at,
                quality_status=QUALITY_PENDING,
                measurement_context={"provider": provider, "device_type": device_type},
                source_type=SOURCE_WEARABLE,
            )
        )
        return True
    changed = float(existing.value) != float(value)
    existing.value = value
    if changed and existing.quality_status in (QUALITY_VERIFIED, QUALITY_USER_CONFIRMED):
        existing.quality_status = QUALITY_PENDING
        existing.verified_by_user_id = None
        existing.verified_at = None
    return False


async def sync_steps(session: AsyncSession, user_id: UUID) -> WearableSyncOut:
    settings = get_settings()
    binding = await wearable_repo.binding_of(session, user_id, PROVIDER_HUAWEI)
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
        if await _upsert_metric(
            session,
            user_id,
            SYNC_METRIC,
            float(total),
            "步",
            measured_at,
            PROVIDER_HUAWEI,
            "huawei-watch",
        ):
            written += 1
        else:
            updated += 1

    synced_at = datetime.now(UTC)
    binding.last_sync_at = synced_at
    binding.last_error = None
    for device in await wearable_repo.devices_of(session, user_id):
        if device.provider == PROVIDER_HUAWEI:
            device.last_sync_at = synced_at
            device.status = DEVICE_CONNECTED
    await session.commit()
    return WearableSyncOut(
        provider=PROVIDER_HUAWEI,
        written=written,
        updated=updated,
        days=len(days),
        last_sync_at=synced_at,
    )


# ---------- 蓝牙：浏览器直连后回传 ----------


async def ingest_bluetooth(session: AsyncSession, user_id: UUID, payload: WearableReadingIn) -> dict:
    """接收浏览器通过 Web Bluetooth 读到的标准 GATT 读数。

    配对不经后端，浏览器直接连设备；这里只做去重落库。蓝牙设备不需要令牌，
    因此不进 wearable_bindings，只进 wearable_devices。
    """
    if payload.metric_code not in BLUETOOTH_METRICS:
        raise InvalidHealthData("蓝牙设备只支持体重、心率与血压读数")
    external_id = (payload.external_id or "").strip()
    if not external_id:
        raise Conflict("蓝牙设备缺少本地标识")

    device = await wearable_repo.device_of_external(session, user_id, PROVIDER_BLUETOOTH, external_id)
    if device is None:
        device = WearableDevice(
            user_id=user_id,
            provider=PROVIDER_BLUETOOTH,
            device_name=payload.device_name or "蓝牙设备",
            device_model=payload.device_model,
            external_id=external_id,
            status=DEVICE_CONNECTED,
            capibility=[payload.metric_code],
        )
        session.add(device)
    else:
        device.status = DEVICE_CONNECTED
        device.last_error = None
        merged = list(device.capibility or [])
        if payload.metric_code not in merged:
            merged.append(payload.metric_code)
        device.capibility = merged

    is_new = await _upsert_metric(
        session,
        user_id,
        payload.metric_code,
        float(payload.value),
        payload.unit,
        payload.measured_at,
        PROVIDER_BLUETOOTH,
        payload.device_model or "bluetooth-device",
    )
    device.last_sync_at = datetime.now(UTC)
    await session.commit()
    return {"written": 1 if is_new else 0, "updated": 0 if is_new else 1, "device_id": str(device.id)}


# ---------- 小米：通道骨架 ----------


async def xiaomi_status(session: AsyncSession, user_id: UUID) -> WearableStatusOut:
    """小米通道的绑定状态。

    接口形状与华为同构，但客户端未落地：配置缺失时 `configured=False`，
    前端隐藏入口，不出现可点的按钮，也不生成演示绑定。
    """
    settings = get_settings()
    binding = await wearable_repo.binding_of(session, user_id, PROVIDER_XIAOMI)
    return WearableStatusOut(
        provider=PROVIDER_XIAOMI,
        configured=settings.xiaomi_configured,
        bound=binding is not None and binding.status == "connected",
        status=binding.status if binding else "unbound",
        scope=binding.scope if binding else (settings.xiaomi_scope or None),
        access_expires_at=binding.access_expires_at if binding else None,
        last_sync_at=binding.last_sync_at if binding else None,
        last_error=binding.last_error if binding else None,
        sync_metric=SYNC_METRIC,
        devices=[
            WearableDeviceOut.model_validate(item)
            for item in await wearable_repo.devices_of(session, user_id)
            if item.provider == PROVIDER_XIAOMI
        ],
    )


async def xiaomi_authorize_url(session: AsyncSession, user_id: UUID) -> str:
    raise Conflict("小米运动健康通道尚未接入，配置 XIAOMI_CLIENT_ID 后仍需实现客户端")


# ---------- 设备台账 ----------


async def list_devices(session: AsyncSession, user_id: UUID) -> list[WearableDeviceOut]:
    rows = await wearable_repo.devices_of(session, user_id)
    return [WearableDeviceOut.model_validate(item) for item in rows]


async def delete_device(session: AsyncSession, user_id: UUID, device_id: UUID) -> bool:
    if not await wearable_repo.delete_device(session, user_id, device_id):
        raise NotFound("设备不存在")
    await session.commit()
    return True


# ---------- 读数确认流转 ----------


async def pending_metrics(session: AsyncSession, user_id: UUID, days: int = 30) -> list[HealthMetricRecord]:
    """待确认的设备读数。只列 pending，已确认的不再重复出现。"""
    since = datetime.now(UTC) - timedelta(days=days)
    rows = await session.scalars(
        select(HealthMetricRecord)
        .where(
            HealthMetricRecord.user_id == user_id,
            HealthMetricRecord.source_type == SOURCE_WEARABLE,
            HealthMetricRecord.quality_status == QUALITY_PENDING,
            HealthMetricRecord.measured_at >= since,
        )
        .order_by(HealthMetricRecord.measured_at.desc())
        .limit(days * 6)
    )
    return list(rows)


async def confirm_metric(session: AsyncSession, user_id: UUID, metric_id: UUID) -> HealthMetricRecord:
    """用户逐日确认一条设备读数。

    确认动作绑定 user_id + 指标记录 ID + 业务日期 + 操作类型，一次性消费。
    重复确认同一条不报错但不再改动，避免用户连点把确认时刻刷掉。
    """
    row = await session.scalar(
        select(HealthMetricRecord).where(
            HealthMetricRecord.id == metric_id,
            HealthMetricRecord.user_id == user_id,
        )
    )
    if row is None:
        raise NotFound("指标记录不存在")
    if row.source_type != SOURCE_WEARABLE:
        raise Conflict("只有设备读数需要确认")

    if row.quality_status == QUALITY_PENDING:
        row.quality_status = QUALITY_USER_CONFIRMED
        row.verified_by_user_id = user_id
        row.verified_at = datetime.now(UTC)
        await session.commit()
    return row