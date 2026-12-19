from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AdminUserOut(BaseModel):
    """管理列表的字段白名单，别把 User 整个 model_dump 出去。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    email: str | None
    role: str
    status: str
    created_at: datetime
    last_login_at: datetime | None


class RolePatchIn(BaseModel):
    role: Literal["user", "admin"]


class StatusPatchIn(BaseModel):
    status: Literal["active", "disabled"]


class RuntimePatchIn(BaseModel):
    llm_model: str | None = None
    llm_api_key: str | None = None
    embedding_backend: Literal["keyword", "bge"] | None = None


class ModelIn(BaseModel):
    """一张模型卡片。id 由后端生成或前端传入；密钥只进不出。"""

    id: str | None = Field(default=None, max_length=64)
    label: str | None = None
    model: str
    base_url: str | None = None
    api_key: str | None = None
    embedding_backend: Literal["keyword", "bge", "vector"] | None = None
    temperature: str | None = None
    timeout: str | None = None


class ModelPatchIn(BaseModel):
    """模型卡片的部分更新。字段不出现表示不改，空串表示清空。"""

    label: str | None = None
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    embedding_backend: Literal["keyword", "bge", "vector"] | None = None
    temperature: str | None = None
    timeout: str | None = None


class AgentConfigPatchIn(BaseModel):
    """单个 Agent 的独立模型端点覆盖。

    提交的是该 Agent 的完整端点配置：填了的字段覆盖全局，留空（或不传）的字段一律回退全局。
    temperature / timeout 用字符串收，交给 runtime_config 做数值校验，错误统一转 409。
    """

    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    temperature: str | None = None
    timeout: str | None = None


class KnowledgeSourceIn(BaseModel):
    """后台新建资料。source_id 同时是文件名与台账主键，建完不允许改。"""

    source_id: str = Field(min_length=3, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    issuing_org: str | None = Field(default=None, max_length=128)
    document_type: Literal["guideline", "technical_guideline", "consensus", "standard", "review"] = "guideline"
    version: str | None = Field(default=None, max_length=32)
    publish_date: date | None = None
    effective_status: Literal["active", "archived"] = "active"
    applicable_population: str | None = Field(default="adult", max_length=64)
    dimensions: list[str] = Field(default_factory=lambda: ["common"])
    original_url: str | None = Field(default=None, max_length=512)
    license_note: str | None = Field(default=None, max_length=255)
    body: str = Field(min_length=40)


class KnowledgeSourcePatchIn(BaseModel):
    """后台改资料。字段不传表示不动，正文不传表示保留原正文。"""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    issuing_org: str | None = Field(default=None, max_length=128)
    document_type: Literal["guideline", "technical_guideline", "consensus", "standard", "review"] | None = None
    version: str | None = Field(default=None, max_length=32)
    publish_date: date | None = None
    effective_status: Literal["active", "archived"] | None = None
    applicable_population: str | None = Field(default=None, max_length=64)
    dimensions: list[str] | None = None
    original_url: str | None = Field(default=None, max_length=512)
    license_note: str | None = Field(default=None, max_length=255)
    body: str | None = Field(default=None, min_length=40)
