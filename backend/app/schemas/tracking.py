import json
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.tools.metrics import METRIC_DEFS

_MAX_CONTEXT_KEYS = 16
_MAX_CONTEXT_BYTES = 8192


def _bounded_context(value: dict[str, Any]) -> dict[str, Any]:
    if len(value) > _MAX_CONTEXT_KEYS:
        raise ValueError("context 字段数量超出上限")
    try:
        raw = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError) as exc:
        raise ValueError("context 必须是可序列化的 JSON 对象") from exc
    if len(raw.encode("utf-8")) > _MAX_CONTEXT_BYTES:
        raise ValueError("context 大小超出上限")
    return value


class MetricIn(BaseModel):
    metric_code: str
    value: float
    measured_at: datetime
    context: dict[str, Any] = Field(default_factory=dict)

    @field_validator("context")
    @classmethod
    def bounded_context(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_context(value)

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

    @field_validator("measured_at")
    @classmethod
    def not_future(cls, value: datetime) -> datetime:
        # 未来时间会污染趋势判断，放宽五分钟容忍客户端时钟偏差
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        if value > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("测量时间不能晚于当前时间")
        return value


class MetricBatchItem(BaseModel):
    metric_code: str
    value: float
    context: dict[str, Any] = Field(default_factory=dict)

    @field_validator("context")
    @classmethod
    def bounded_context(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_context(value)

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


class MetricBatchIn(BaseModel):
    """批量录入：一次提交同一测量时间下的多条指标。

    时间只解析一次并统一校验，避免每个指标各带一个时间框。空数组、超上限直接拒绝，
    免得有人拿它当批量造数入口。
    """

    measured_at: datetime
    items: list[MetricBatchItem] = Field(min_length=1, max_length=20)

    @field_validator("measured_at")
    @classmethod
    def not_future(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        if value > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("测量时间不能晚于当前时间")
        return value


class MetricOut(BaseModel):
    id: UUID
    metric_code: str
    label: str
    value: float
    unit: str
    measured_at: datetime
    source_type: str
    context: dict[str, Any]


class FeedbackIn(BaseModel):
    plan_id: UUID | None = None
    mood_status: Literal["good", "fair", "low"] | None = None
    fatigue_level: Literal["low", "medium", "high"] | None = None
    physical_feeling: str | None = Field(default=None, max_length=500)
    execution_difficulty: str | None = Field(default=None, max_length=200)
    additional_feedback: str | None = Field(default=None, max_length=500)


class TrendPoint(BaseModel):
    measured_at: datetime
    value: float


class TrendOut(BaseModel):
    metric_code: str
    label: str
    unit: str
    points: list[TrendPoint]
    latest: float | None
    average: float | None
    minimum: float | None
    maximum: float | None
    change: float | None


class SummaryOut(BaseModel):
    period_start: date
    period_end: date
    completion_rate: float
    task_total: int
    task_completed: int
    metrics: list[TrendOut]
    notes: list[str]


class ReassessmentIn(BaseModel):
    reason: str = Field(min_length=2, max_length=200)
