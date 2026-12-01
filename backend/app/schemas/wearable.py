from datetime import datetime

from pydantic import BaseModel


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


class WearableSyncOut(BaseModel):
    provider: str
    written: int
    updated: int
    days: int
    last_sync_at: datetime