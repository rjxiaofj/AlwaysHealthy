from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.chat import FileOut


class ReportRecordIn(BaseModel):
    """用户新建报告记录。标题必填，检查日期与备注可空。"""

    title: str = Field(min_length=1, max_length=128)
    record_date: date | None = None
    note: str | None = Field(default=None, max_length=500)


class ReportRecordPatchIn(BaseModel):
    """改记录：字段不传表示不动。"""

    title: str | None = Field(default=None, min_length=1, max_length=128)
    record_date: date | None = None
    note: str | None = Field(default=None, max_length=500)


class ReportRecordOut(BaseModel):
    """报告记录卡片。parse_summary 给一句人话状态，不必前端自己拼。"""

    id: UUID
    title: str
    record_date: date | None
    note: str | None
    file_count: int
    parse_summary: str
    cover_file_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
    # 分析结果只读快照，结构由 report_analysis_service 拼，这里放开成 dict
    ai_analysis: dict | None = None
    ai_analyzed_at: datetime | None = None


class ReportRecordAnalysisMetricOut(BaseModel):
    metric_code: str
    label: str
    unit: str
    value: float
    raw: str
    source_filename: str


class ReportRecordAnalysisProfileOut(BaseModel):
    field_key: str
    label: str
    value: str
    raw: str
    source_filename: str


class ReportRecordAnalysisOut(BaseModel):
    status: str
    analyzed_at: datetime
    summary: str
    highlights: list[str]
    suggestions: list[str]
    metrics: list[ReportRecordAnalysisMetricOut]
    profile_fields: list[ReportRecordAnalysisProfileOut]
    file_count: int
    parsed_count: int
    failed_count: int


class ReportRecordDetailOut(ReportRecordOut):
    files: list[FileOut]
    analysis: ReportRecordAnalysisOut | None = None
