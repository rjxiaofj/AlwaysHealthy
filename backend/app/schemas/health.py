import json
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_MAX_JSON_KEYS = 16
_MAX_JSON_BYTES = 8192


class RegisterIn(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    password: str = Field(min_length=8, max_length=64)
    confirm_password: str = Field(min_length=8, max_length=64)
    captcha_id: str = Field(min_length=8, max_length=128)
    captcha_answer: str = Field(min_length=1, max_length=8)
    email: str | None = None
    # 管理员只能凭 ADMIN_REGISTRATION_CODE 自助开通，默认是普通用户
    role: Literal["user", "admin"] = "user"
    admin_code: str | None = None


class CaptchaOut(BaseModel):
    captcha_id: str
    svg: str


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=128)
    # 登录页选的选项卡。只用来挡「拿普通账号冒充管理员」，不参与令牌签发
    expected_role: Literal["user", "admin"] | None = None


class RefreshIn(BaseModel):
    refresh_token: str


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int
    user_id: UUID
    username: str
    role: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    email: str | None
    role: str
    status: str
    created_at: datetime
    last_login_at: datetime | None
    nickname: str | None = None
    avatar_url: str | None = None
    avatar_updated_at: datetime | None


class NicknamePatchIn(BaseModel):
    # 显示昵称。空串表示清空，回落显示 username。只影响展示，不动登录名与权限
    nickname: str = Field(default="", max_length=32)

    @field_validator("nickname")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()


class ProfilePatch(BaseModel):
    birth_date: date | None = None
    sex: Literal["male", "female"] | None = None
    height_cm: float | None = Field(default=None, ge=80, le=250)
    weight_kg: float | None = Field(default=None, ge=25, le=300)
    waist_cm: float | None = Field(default=None, ge=40, le=200)
    occupation: str | None = Field(default=None, max_length=64)
    lifestyle: dict[str, Any] | None = None

    @field_validator("lifestyle")
    @classmethod
    def _bounded_lifestyle(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        if len(value) > _MAX_JSON_KEYS:
            raise ValueError("生活方式字段数量超出上限")
        try:
            raw = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError) as exc:
            raise ValueError("生活方式必须是可序列化的 JSON 对象") from exc
        if len(raw.encode("utf-8")) > _MAX_JSON_BYTES:
            raise ValueError("生活方式内容过大")
        return value


class MedicalHistoryIn(BaseModel):
    history_type: Literal["personal", "family", "allergy"]
    # 预置编码见 profile_service.HISTORY_CODES；用户自己命名的病症落 custom:<名称>。
    # 自定义条目的真实展示名放 condition_label，所以这里只做长度与字符检查
    condition_code: str = Field(min_length=1, max_length=64)
    # 自定义病症的展示名。预置编码留空即可，展示时查编码表
    condition_label: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("condition_code")
    @classmethod
    def _no_blank(cls, value: str) -> str:
        # 纯空格能过 min_length=1，但落库后等于一条没有名字的记录
        value = value.strip()
        if not value:
            raise ValueError("病症编码不能为空")
        return value

    @field_validator("condition_label")
    @classmethod
    def _trim_label(cls, value: str | None) -> str | None:
        # 空串当作没填，避免库里出现「有 label 但 label 是空」的中间态
        if value is None:
            return None
        value = value.strip()
        return value or None


class MedicalHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    history_type: str
    condition_code: str
    # 自定义条目（condition_code 以 custom: 开头）只有这一列有值
    condition_label: str | None = None
    description: str | None
    recorded_at: datetime


class ProfileOut(BaseModel):
    id: UUID
    birth_date: date | None
    age: int | None
    # 只在对话里报到年龄时写这一列，birth_date 仍留空。前端据它提示「补一下生日」
    age_years: int | None = None
    sex: str | None
    height_cm: float | None
    weight_kg: float | None
    bmi: float | None
    waist_cm: float | None
    occupation: str | None
    lifestyle: dict[str, Any]
    profile_version: int
    medical_histories: list[MedicalHistoryOut] = []


class RiskFactorOut(BaseModel):
    rule_id: str
    indicator: str
    label: str
    value: Any = None
    unit: str = ""
    message: str
    risk_level: str


class SourceOut(BaseModel):
    source_id: str | None = None
    title: str | None = None
    version: str | None = None
    page: int | None = None


class DimensionOut(BaseModel):
    dimension: str
    level: str
    risk_factors: list[RiskFactorOut] = []
    missing_data: list[str] = []
    explanation: str = ""
    limitations: list[str] = []
    evidence_sources: list[SourceOut] = []


class AssessmentIn(BaseModel):
    note: str | None = None


class AssessmentOut(BaseModel):
    id: UUID
    overall_level: str
    urgency: str
    rule_engine_version: str
    knowledge_version: str
    created_at: datetime
    profile_version: int
    dimensions: list[DimensionOut] = []
    recommendations: list[dict[str, Any]] = []


class ApplyExtractedIn(BaseModel):
    # 指标与档案字段分开勾选，两者至少选一项即可写入；都为空时没有可写的内容
    metric_codes: list[str] = Field(default_factory=list, max_length=20)
    profile_keys: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("metric_codes", "profile_keys")
    @classmethod
    def _dedupe(cls, value: list[str]) -> list[str]:
        # 重复编码只会让跳过计数变大，这里直接收掉
        seen: list[str] = []
        for code in value:
            if code not in seen:
                seen.append(code)
        return seen

    @model_validator(mode="after")
    def _require_any(self) -> "ApplyExtractedIn":
        if not self.metric_codes and not self.profile_keys:
            raise ValueError("至少要选择一项指标或档案字段")
        return self
