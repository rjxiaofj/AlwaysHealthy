import re
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, db_session
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.response import ok
from app.core.timeutil import as_utc
from app.db.models import User
from app.schemas.wearable import PendingMetricOut, WearableReadingIn
from app.services import wearable_service
from app.tools.metrics import metric_label

router = APIRouter(tags=["wearable"])
log = get_logger(__name__)

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _safe_error_text(raw: str | None) -> str | None:
    """外部回传的错误描述不能带换行与控制字符进日志或回跳参数。"""
    if raw is None:
        return None
    cleaned = _CONTROL_CHARS.sub("", raw).strip()
    return cleaned[:200] if cleaned else None


def _frontend_redirect(**params: str) -> RedirectResponse:
    # 绑定入口已从个人中心迁到指标趋势页，回跳也跟上，不要弹到旧页面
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
        detail = _safe_error_text(error_description) or _safe_error_text(error) or "华为授权被取消"
        log.warning("huawei authorize denied: %s", detail)
        return _frontend_redirect(wearable="error", message=detail)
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


# ---------- 小米：通道骨架 ----------


@router.get("/wearables/xiaomi")
async def xiaomi_status(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    status = await wearable_service.xiaomi_status(session, user.id)
    return ok(request, status.model_dump(mode="json"))


@router.get("/wearables/xiaomi/authorize")
async def xiaomi_authorize(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    url = await wearable_service.xiaomi_authorize_url(session, user.id)
    return ok(request, {"url": url})


# ---------- 蓝牙：浏览器直连回传 ----------


@router.post("/wearables/bluetooth/ingest")
async def bluetooth_ingest(
    request: Request,
    payload: WearableReadingIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """浏览器通过 Web Bluetooth 读到读数后回传。

    配对不经后端，后端只做去重落库；写入质量状态一律 pending，
    用户在趋势页确认后才进评估快照。
    """
    result = await wearable_service.ingest_bluetooth(session, user.id, payload)
    return ok(request, result, "设备读数已记录，待确认")


# ---------- 设备台账 ----------


@router.get("/wearables/devices")
async def list_devices(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    devices = await wearable_service.list_devices(session, user.id)
    return ok(request, [item.model_dump(mode="json") for item in devices])


@router.delete("/wearables/devices/{device_id}")
async def delete_device(
    device_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    await wearable_service.delete_device(session, user.id, device_id)
    return ok(request, None, "设备已移除")


# ---------- 读数确认 ----------


@router.get("/wearables/pending")
async def pending_readings(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """待确认的设备读数清单。趋势页据此渲染逐日确认入口。"""
    rows = await wearable_service.pending_metrics(session, user.id, days)
    return ok(
        request,
        [
            PendingMetricOut(
                id=row.id,
                metric_code=row.metric_code,
                label=metric_label(row.metric_code),
                value=float(row.value),
                unit=row.unit,
                measured_at=row.measured_at,
                provider=(row.measurement_context or {}).get("provider"),
                device_type=(row.measurement_context or {}).get("device_type"),
            ).model_dump(mode="json")
            for row in rows
        ],
    )


@router.post("/wearables/pending/{metric_id}/confirm")
async def confirm_reading(
    metric_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """逐日确认一条设备读数。一次性消费，不提供批量默认确认。"""
    row = await wearable_service.confirm_metric(session, user.id, metric_id)
    # 刚写入时 verified_at 是带时区的 UTC，重复确认从 sqlite 取回的是 naive 时间，
    # 同一端点两次返回格式不一样。统一按 UTC 序列化，前端解析才不会时有时无
    verified_at = as_utc(row.verified_at) if row.verified_at else None
    return ok(
        request,
        {
            "id": str(row.id),
            "quality_status": row.quality_status,
            "verified_at": verified_at.isoformat() if verified_at else None,
        },
        "读数已确认，可用于评估",
    )