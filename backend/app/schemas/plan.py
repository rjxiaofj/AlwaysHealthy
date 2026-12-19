from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.tools import plan_validator


class PlanGenerateIn(BaseModel):
    duration_days: int = Field(default=14, ge=7, le=1095)
    start_date: date | None = None
    assessment_id: UUID | None = None
    goal: str | None = Field(default=None, max_length=200)

    @field_validator("duration_days")
    @classmethod
    def check_duration(cls, value: int) -> int:
        if not plan_validator.is_valid_duration(value):
            raise ValueError(plan_validator.DURATION_RULE_MSG)
        return value


class TaskOut(BaseModel):
    id: UUID
    title: str
    category: str
    description: str | None
    scheduled_date: date
    scheduled_time: str | None
    frequency: str | None
    duration_minutes: int | None
    completion_criteria: str
    checkin_type: str
    reminder_enabled: bool = False
    status: str
    checkin_status: str | None = None
    # 口味标签与纯菜名。契约测试会比对前端 interface，漏了这里
    # 前端拿到的是 undefined，tsc 与 pytest 都不会报错
    taste: str | None = None
    dish_name: str | None = None


class VersionOut(BaseModel):
    id: UUID
    version_no: int
    status: str
    change_reason: str | None
    created_at: datetime
    content: dict[str, Any] = {}


class AdjustmentOut(BaseModel):
    version_id: UUID | None
    reason: str | None
    status: str
    created_at: datetime
    feedback: str | None


class PendingTaskOut(BaseModel):
    id: UUID
    title: str
    # 聊天页的计划确认卡就地展示任务，需要分类、做法与完成标准；
    # 少这几项时用户只能看到标题，提不出具体修改意见
    category: str
    description: str | None
    completion_criteria: str
    scheduled_date: date
    scheduled_time: str | None
    duration_minutes: int | None
    # 口味标签与纯菜名。聊天卡上也要显示辣度，缺了这两项前端拿到 undefined
    taste: str | None = None
    dish_name: str | None = None


class PendingVersionOut(BaseModel):
    id: UUID
    version_no: int
    change_reason: str | None
    tasks: list[PendingTaskOut] = []


class PlanOut(BaseModel):
    id: UUID
    title: str
    duration_days: int
    start_date: date
    end_date: date
    status: str
    current_version_id: UUID | None
    assessment_id: UUID | None
    created_at: datetime
    # 当前生效版本的内容概览：计划页总览卡直接用，不必翻 versions[].content
    goal: str = ""
    cautions: list[str] = []
    basis: list[dict[str, Any]] = []
    dimensions: list[str] = []
    adjustment: AdjustmentOut | None = None
    pending_version: PendingVersionOut | None = None
    tasks: list[TaskOut] = []
    versions: list[VersionOut] = []


class PlanApproveIn(BaseModel):
    version_id: UUID


class PlanRenameIn(BaseModel):
    """改计划名称。只改展示标题，不触发新版本，也不影响任务与打卡。"""

    title: str = Field(min_length=1, max_length=128)


class PlanAdjustIn(BaseModel):
    reason: str = Field(min_length=2, max_length=200)


class PlanShiftIn(BaseModel):
    start_date: date
    reason: str | None = Field(default=None, max_length=200)


class AdjustmentFeedbackIn(BaseModel):
    version_id: UUID
    feedback: str = Field(min_length=2, max_length=200)


class CheckinIn(BaseModel):
    status: Literal["completed", "partial", "missed", "skipped"]
    feedback: str | None = Field(default=None, max_length=500)
    checkin_date: date | None = None
    idempotency_key: str | None = None
    # 口味反馈，可选。打完卡顺手点一下，不填也能正常打卡。
    # 只有三餐任务有意义，非三餐任务传了会被忽略
    taste_verdict: Literal["good", "salty", "bland", "greasy", "never_again"] | None = None


class TasteFeedbackIn(BaseModel):
    """单独的口味反馈。打卡已完成的顿数再评价时用这个，不动打卡状态。"""

    verdict: Literal["good", "salty", "bland", "greasy", "never_again"]
    note: str | None = Field(default=None, max_length=200)


class CheckinOut(BaseModel):
    id: UUID
    task_id: UUID
    status: str
    feedback: str | None
    checkin_date: date
    checkin_at: datetime


class DayMealsIn(BaseModel):
    """单日饮食修改的输入。note 只是给模型的额外说明，不参与校验。"""

    note: str | None = Field(default=None, max_length=200)


class TaskPatchIn(BaseModel):
    scheduled_date: date | None = None
    scheduled_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    reminder_enabled: bool | None = None
