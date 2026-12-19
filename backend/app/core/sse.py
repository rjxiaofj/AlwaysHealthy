import json
from typing import Any

ALLOWED_EVENTS = {
    "run_started",
    "node_progress",
    "token",
    "confirmation_required",
    "heartbeat",
    "run_completed",
    "run_error",
}


class SSEEventMapper:
    """只允许白名单事件出去，HealthState 与提示词不进入响应。"""

    internal_keys = {"profile_snapshot", "messages", "prompt", "system_prompt", "tool_args"}

    @classmethod
    def _clean(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: cls._clean(item)
                for key, item in value.items()
                if key not in cls.internal_keys
            }
        if isinstance(value, list):
            return [cls._clean(item) for item in value]
        if isinstance(value, tuple):
            return [cls._clean(item) for item in value]
        return value

    @classmethod
    def format(cls, event: str, data: dict[str, Any]) -> str:
        if event not in ALLOWED_EVENTS:
            raise ValueError(f"未登记的 SSE 事件: {event}")
        payload = cls._clean(data)
        body = json.dumps(payload, ensure_ascii=False, default=str)
        return f"event: {event}\ndata: {body}\n\n"

    @classmethod
    def heartbeat(cls) -> str:
        return "event: heartbeat\ndata: {}\n\n"
