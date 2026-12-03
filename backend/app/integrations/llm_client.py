import asyncio
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core import runtime_config

log = get_logger(__name__)


class LLMUnavailable(RuntimeError):
    pass


class LLMClient:
    def __init__(self) -> None:
        settings = get_settings()
        # base_url / timeout 的「全局默认」来自只读配置；单个 Agent 可在后台单独覆盖，
        # 覆盖走 runtime_config.agent_override()，见 `_resolve()`。
        self.base_url = settings.llm_base_url.rstrip("/")
        self.timeout = settings.llm_timeout_seconds

    @property
    def model(self) -> str:
        return runtime_config.get("llm_model", get_settings().llm_model)

    @property
    def api_key(self) -> str:
        return runtime_config.get("llm_api_key", get_settings().llm_api_key)

    @property
    def ready(self) -> bool:
        return bool(self.api_key)

    def _resolve(self, agent: str | None) -> tuple[str, str, str, float]:
        """按 Agent 覆盖解析本次调用要用的 (base_url, model, api_key, timeout)。

        每个字段独立回退：某 Agent 只配了 model，就只覆盖 model，其余仍走全局，
        不会因为「配了一半」导致 base_url 或 key 变空。
        """
        base_url = self.base_url
        model = self.model
        api_key = self.api_key
        timeout = self.timeout
        if agent:
            override = runtime_config.agent_override(agent)
            base_url = override.get("base_url", base_url).rstrip("/")
            model = override.get("model", model)
            api_key = override.get("api_key", api_key)
            if "timeout" in override:
                try:
                    timeout = float(override["timeout"])
                except ValueError:
                    pass
        return base_url, model, api_key, timeout

    async def complete(
        self,
        system: str,
        user: str,
        temperature: float = 0.3,
        agent: str | None = None,
    ) -> str:
        base_url, model, api_key, timeout = self._resolve(agent)
        temp = temperature
        if agent:
            override = runtime_config.agent_override(agent)
            if "temperature" in override:
                try:
                    temp = float(override["temperature"])
                except ValueError:
                    pass
        if not api_key:
            raise LLMUnavailable("未配置模型密钥")
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temp,
            "stream": False,
        }
        headers = {"Authorization": f"Bearer {api_key}"}

        last_error: Exception | None = None
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
                if resp.status_code >= 500:
                    raise LLMUnavailable(f"模型服务返回 {resp.status_code}")
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"].strip()
            except (httpx.HTTPError, KeyError, IndexError, LLMUnavailable) as exc:
                last_error = exc
                if attempt == 0:
                    await asyncio.sleep(0.8)
        log.warning("llm call failed: %s", last_error)
        raise LLMUnavailable(str(last_error))

    async def try_complete(
        self,
        system: str,
        user: str,
        temperature: float = 0.3,
        agent: str | None = None,
    ) -> str | None:
        # 模型不可用时返回 None，由调用方回落到确定性文案，安全流程不依赖模型
        try:
            return await self.complete(system, user, temperature, agent=agent)
        except LLMUnavailable:
            return None


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client
    if _client is None:
        _client = LLMClient()
    return _client
