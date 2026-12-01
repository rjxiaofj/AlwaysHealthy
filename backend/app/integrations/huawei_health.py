"""华为 Health Kit 云侧客户端。

只实现已确认的授权与步数采样读取：
- OAuth2 授权码换 token、refresh_token 续期；
- `/healthkit/v2/dataCollectors` 查找或创建步数采集器；
- `/dataCollectors/{id}/sampleSets/history` 读取 `com.huawei.continuous.steps.delta` 采样集。

心率与睡眠是高阶数据，需要企业资质，当前不请求对应 scope，也不调用它们的接口。
接口返回时间戳是纳秒，这里统一转成 UTC datetime；步数按业务时区归日。
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.timeutil import BUSINESS_TZ, to_business_date

log = get_logger(__name__)

STEPS_DATA_TYPE = "com.huawei.continuous.steps.delta"


class HuaweiHealthError(RuntimeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(slots=True)
class HuaweiToken:
    access_token: str
    refresh_token: str | None
    expires_in: int
    refresh_expires_in: int | None
    scope: str | None
    open_id: str | None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _ns_to_datetime(value: Any) -> datetime | None:
    nanos = _as_int(value)
    if nanos is None or nanos <= 0:
        return None
    # 华为时间戳是 Unix epoch 纳秒；除 1e9 得秒，保留小数以避免同秒内多次采样互相覆盖
    return datetime.fromtimestamp(nanos / 1_000_000_000, UTC)


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
    except ValueError:
        pass
    return f"华为接口返回 {response.status_code}"


class HuaweiHealthClient:
    def __init__(self) -> None:
        settings = get_settings()
        self.client_id = settings.huawei_client_id
        self.client_secret = settings.huawei_client_secret
        self.redirect_uri = settings.huawei_redirect_uri
        self.authorize_url = settings.huawei_oauth_authorize_url
        self.token_url = settings.huawei_oauth_token_url
        self.api_base = settings.huawei_api_base.rstrip("/")
        self.scope = settings.huawei_scope
        self.waf_cookie = settings.huawei_waf_cookie
        self.timeout = settings.huawei_timeout_seconds

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_uri)

    def authorization_url(self, state: str) -> str:
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            # offline 才会发 refresh_token，否则 access_token 过期后只能重新授权
            "access_type": "offline",
            "scope": self.scope,
            "state": state,
        }
        return f"{self.authorize_url}?{urlencode(params)}"

    async def _token_request(self, payload: dict[str, str]) -> HuaweiToken:
        data = {
            **payload,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.token_url,
                    data=data,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
        except httpx.HTTPError as exc:
            raise HuaweiHealthError("连接华为授权服务失败，请稍后重试") from exc
        if response.status_code != 200:
            raise HuaweiHealthError(_error_message(response), response.status_code)
        try:
            body = response.json()
        except ValueError as exc:
            raise HuaweiHealthError("华为授权服务返回了无法解析的内容") from exc
        access_token = body.get("access_token")
        if not access_token:
            raise HuaweiHealthError("华为授权服务没有返回 access_token")
        return HuaweiToken(
            access_token=str(access_token),
            refresh_token=str(body["refresh_token"]) if body.get("refresh_token") else None,
            expires_in=_as_int(body.get("expires_in")) or 3600,
            refresh_expires_in=_as_int(body.get("refresh_token_expires_in")),
            scope=body.get("scope"),
            open_id=body.get("open_id") or body.get("union_id"),
        )

    async def exchange_code(self, code: str) -> HuaweiToken:
        return await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
            }
        )

    async def refresh(self, refresh_token: str) -> HuaweiToken:
        return await self._token_request({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def _headers(self, access_token: str) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }
        if self.waf_cookie:
            headers["Cookie"] = self.waf_cookie
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        access_token: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.request(
                    method,
                    f"{self.api_base}{path}",
                    headers=self._headers(access_token),
                    params={k: v for k, v in (params or {}).items() if v is not None},
                    json=json,
                )
        except httpx.HTTPError as exc:
            raise HuaweiHealthError("连接华为健康服务失败，请稍后重试") from exc
        if response.status_code == 401:
            raise HuaweiHealthError("华为授权已失效，请重新绑定", 401)
        if response.status_code == 403:
            raise HuaweiHealthError("华为健康服务权限不足，请确认应用已审批 step.read", 403)
        if response.status_code >= 400:
            raise HuaweiHealthError(_error_message(response), response.status_code)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise HuaweiHealthError("华为健康服务返回了无法解析的内容") from exc

    async def list_collectors(self, access_token: str) -> list[dict[str, Any]]:
        body = await self._request("GET", "/healthkit/v2/dataCollectors", access_token)
        if isinstance(body, list):
            return [item for item in body if isinstance(item, dict)]
        if isinstance(body, dict):
            items = body.get("dataCollector") or body.get("dataCollectors") or []
            if isinstance(items, dict):
                items = [items]
            return [item for item in items if isinstance(item, dict)]
        return []

    async def create_steps_collector(self, access_token: str, user_id: UUID) -> str:
        """步数采集器是 Health Kit 读取采样集的前置条件，没有就建一个再读。"""
        payload = {
            "collectorName": f"alwayshealthy-steps-{user_id.hex[:8]}",
            "collectorType": "raw",
            "collectorDataType": {"name": STEPS_DATA_TYPE},
            "appInfo": {
                "appName": "AlwaysHealthy",
                "desc": "健康评估与管理平台",
                "appVersion": "1.0.0",
                "clientId": self.client_id,
            },
            "deviceInfo": {
                "manufacturer": "HUAWEI",
                "modelNum": "HUAWEI WATCH",
                "devType": "watch",
                "uniqueId": f"alwayshealthy-{user_id.hex[:8]}",
                "version": "1.0",
            },
        }
        body = await self._request(
            "POST", "/healthkit/v2/dataCollectors", access_token, json=payload
        )
        if isinstance(body, dict) and isinstance(body.get("dataCollector"), dict):
            body = body["dataCollector"]
        collector_id = body.get("collectorId") if isinstance(body, dict) else None
        if not collector_id:
            raise HuaweiHealthError("华为没有返回步数采集器编号")
        return str(collector_id)

    async def ensure_steps_collector(self, access_token: str, user_id: UUID) -> str:
        for item in await self.list_collectors(access_token):
            data_type = item.get("collectorDataType")
            name = data_type.get("name") if isinstance(data_type, dict) else None
            if name == STEPS_DATA_TYPE and item.get("collectorId"):
                return str(item["collectorId"])
        return await self.create_steps_collector(access_token, user_id)

    async def fetch_step_days(self, access_token: str, user_id: UUID, days: int) -> list[tuple[date, int]]:
        """读取步数增量采样，按业务日期求和。返回 [(日期, 步数)]，只保留窗口内的天。"""
        collector_id = await self.ensure_steps_collector(access_token, user_id)
        totals: dict[date, int] = {}
        cursor: str | None = None
        for _ in range(10):
            body = await self._request(
                "GET",
                f"/healthkit/v2/dataCollectors/{collector_id}/sampleSets/history",
                access_token,
                params={"cursor": cursor},
            )
            if not isinstance(body, dict):
                break
            for point in body.get("insertedSamplePoint") or []:
                if not isinstance(point, dict):
                    continue
                when = _ns_to_datetime(point.get("startTime")) or _ns_to_datetime(point.get("endTime"))
                if when is None:
                    continue
                value = self._step_value(point.get("value"))
                if value is None:
                    continue
                day = to_business_date(when)
                totals[day] = totals.get(day, 0) + value
            cursor = body.get("cursor")
            if not body.get("hasMoreData") or not cursor:
                break

        cutoff = to_business_date(datetime.now(UTC)) - timedelta(days=max(days, 1) - 1)
        return sorted(
            ((day, min(total, 100000)) for day, total in totals.items() if day >= cutoff),
            key=lambda item: item[0],
        )

    @staticmethod
    def _step_value(values: Any) -> int | None:
        if not isinstance(values, list):
            return None
        for item in values:
            if not isinstance(item, dict):
                continue
            field = str(item.get("fieldName") or "").lower()
            if "step" not in field:
                continue
            for key in ("integerValue", "longValue", "floatValue"):
                number = item.get(key)
                if isinstance(number, (int, float)) and not isinstance(number, bool):
                    return max(int(number), 0)
        return None


def day_end_utc(day: date) -> datetime:
    """每日步数记录的测量时间固定在业务日结束，重复同步才能命中同一条。"""
    return datetime.combine(day, time(23, 59, 59), tzinfo=BUSINESS_TZ).astimezone(UTC)