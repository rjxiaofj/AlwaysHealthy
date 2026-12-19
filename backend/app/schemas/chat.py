from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ConversationIn(BaseModel):
    title: str | None = Field(default=None, max_length=64)


class ConversationOut(BaseModel):
    id: UUID
    title: str
    status: str
    created_at: datetime
    updated_at: datetime
    last_message: str | None = None


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class MessageOut(BaseModel):
    id: UUID
    role: str
    content: str
    message_type: str
    meta: dict[str, Any]
    created_at: datetime


class RunOut(BaseModel):
    id: UUID
    status: str
    run_type: str
    started_at: datetime
    completed_at: datetime | None
    error_code: str | None
    meta: dict[str, Any]


class HistoryChoiceIn(BaseModel):
    """既往史确认卡上的一项选择。

    id 由确认卡原样带回，对应 collect 节点产出的候选条目；后端按 id 认条目，
    不用下标，避免前端漏项或重排后对错行。
    choice 三选：
    - normalized：按 AI 建议的规范名记（只在有 suggested_code 时可用）
    - verbatim：按用户原话记（不受规范建议影响，是「被拒绝」时的落点）
    - drop：不记
    """

    id: str = Field(min_length=1, max_length=32)
    choice: Literal["normalized", "verbatim", "drop"]
    # 允许用户在确认卡上直接纠正「本人病史 / 家族病史」归类
    history_type: Literal["personal", "family"] | None = None


class ResumeIn(BaseModel):
    approval_type: Literal["profile", "plan", "plan_draft", "history"]
    decision: Literal["approve", "modify", "reject"]
    business_id: UUID | None = None
    version_id: UUID | None = None
    feedback: str | None = Field(default=None, max_length=500)
    # approval_type=plan_draft 时用户可选计划开始日期（YYYY-MM-DD），缺省按业务当天
    start_date: date | None = None
    # approval_type=history 时按条目逐个回传。缺项按 verbatim 处理：宁可原话留一条，
    # 也不能因为前端漏传就悄悄丢掉用户说的病史
    history_choices: list[HistoryChoiceIn] = Field(default_factory=list, max_length=50)


class ReportOut(BaseModel):
    id: UUID
    report_type: str
    title: str
    content: dict[str, Any]
    created_at: datetime


class ReminderOut(BaseModel):
    id: UUID
    notification_type: str
    title: str
    content: str
    related_object_id: UUID | None
    read_at: datetime | None
    created_at: datetime


class FileOut(BaseModel):
    id: UUID
    original_filename: str
    mime_type: str
    file_size: int
    parse_status: str
    created_at: datetime
    # 已归档到哪条报告记录；为空表示还没归档，可以挂进任意一条记录
    report_record_id: UUID | None = None


class ConsentIn(BaseModel):
    consent_type: Literal["health_data", "ai_analysis"]
    policy_version: str = Field(default="v1", max_length=16)
    granted: bool
