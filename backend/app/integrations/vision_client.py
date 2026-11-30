import base64

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)


class VisionUnavailable(RuntimeError):
    pass


class VisionClient:
    """多模态云模型客户端。DeepSeek 文本模型读不了图，图片与扫描件识别单独走这条通道。

    base_url 需是 OpenAI 兼容的多模态端点（如通义 qwen-vl 的 compatible-mode）。
    未配置 api_key 或 base_url 时 ready 为 False，调用方据此降级为「只保存不识别」。
    """

    def __init__(self) -> None:
        settings = get_settings()
        self.base_url = settings.vision_base_url.rstrip("/")
        self.api_key = settings.vision_api_key
        self.model = settings.vision_model
        self.timeout = settings.vision_timeout_seconds

    @property
    def ready(self) -> bool:
        return bool(self.api_key and self.base_url)

    async def read_image(self, image_bytes: bytes, mime_type: str, prompt: str) -> str:
        if not self.ready:
            raise VisionUnavailable("未配置多模态模型")
        encoded = base64.b64encode(image_bytes).decode()
        data_url = f"data:{mime_type};base64,{encoded}"
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ],
            "temperature": 0,
            "stream": False,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"].strip()

    async def try_read_image(self, image_bytes: bytes, mime_type: str, prompt: str) -> str | None:
        try:
            return await self.read_image(image_bytes, mime_type, prompt)
        except (VisionUnavailable, httpx.HTTPError, KeyError, IndexError) as exc:
            log.warning("vision call failed: %s", exc)
            return None


_client: VisionClient | None = None


def get_vision() -> VisionClient:
    global _client
    if _client is None:
        _client = VisionClient()
    return _client
