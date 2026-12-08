from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.metrics import METRIC_DEFS


class WearableDeviceOut(BaseModel):
    """设备台账行。只描述「这台设备是什么、能不能同步」，不描述健康结论。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider: str
    device_name: str
    device_model: str | None
    external_id: str | None
    status: str
    # 能力标签，例如 ["steps", "heart_rate"]。字段名沿用模型里的既有拼法
    capibility: list[Any] = Field(default_factory=list)
    last_sync_at: datetime | None
    last_error: str | None


class WearableStatusOut(BaseModel):
    provider: str
    configured: bool
    bound: bool
    status: str
    scope: str | None
    access_expires_at: datetime | None
    last_sync_at: datetime | None
    last_error: str | None
    sync_metric: str
    devices: list[WearableDeviceOut] = Field(default_factory=list)


class WearableSyncOut(BaseModel):
    provider: str
    written: int
    updated: int
    days: int
    last_sync_at: datetime


class WearableReadingIn(BaseModel):
    """浏览器通过 Web Bluetooth 读到的一条标准 GATT 读数。

    `external_id` 是浏览器生成的本地设备标识，用于同一台设备重复连接时复用台账行。
    只接标准 GATT 服务，不接任意手环的私有服务，所以指标编码仍要过 METRIC_DEFS 白名单。
    """

    external_id: str = Field(min_length=1, max_length=128)
    device_name: str = Field(default="蓝牙设备", max_length=64)
    device_model: str | None = Field(default=None, max_length=64)
    metric_code: str
    value: float
    unit: str
    measured_at: datetime

    @field_validator("metric_code")
    @classmethod
    def known_metric(cls, value: str) -> str:
        if value not in METRIC_DEFS:
            raise ValueError("未知的指标编码")
        return value

    @field_validator("value")
    @classmethod
    def sane_value(cls, value: float, info) -> float:
        code = info.data.get("metric_code")
        definition = METRIC_DEFS.get(code)
        if definition and not (definition.low <= value <= definition.high):
            raise ValueError(f"{definition.label} 数值超出可接受范围")
        return value

    @field_validator("unit")
    @classmethod
    def unit_matches(cls, value: str, info) -> str:
        code = info.data.get("metric_code")
        definition = METRIC_DEFS.get(code)
        if definition and value != definition.unit:
            raise ValueError(f"单位应为 {definition.unit}")
        return value

    @field_validator("measured_at")
    @classmethod
    def not_future(cls, value: datetime) -> datetime:
        # 浏览器时钟可能偏差，放宽五分钟；未来时间会污染趋势判断
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        if value > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("测量时间不能晚于当前时间")
        return value


class PendingMetricOut(BaseModel):
    """待确认的设备读数。趋势页按业务日期逐条列出，用户点确认才转 user_confirmed。"""

    id: UUID
    metric_code: str
    label: str
    value: float
    unit: str
    measured_at: datetime
    provider: str | None = None
    device_type: str | None = None