import asyncio
import math
import threading
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)

_lock = threading.Lock()
_model: Any = None
_model_path: str | None = None
_infer_semaphore = asyncio.Semaphore(2)


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-12:
        return vec
    return [v / norm for v in vec]


def _encode_via_ollama(texts: list[str]) -> list[list[float]] | None:
    settings = get_settings()
    base_url = (settings.ollama_embed_base_url or "").strip().rstrip("/")
    model = (settings.ollama_embed_model or "").strip()
    if not base_url or not model:
        return None
    try:
        with httpx.Client(timeout=settings.ollama_embed_timeout_seconds) as client:
            resp = client.post(
                f"{base_url}/api/embed",
                json={"model": model, "input": texts},
            )
            resp.raise_for_status()
            data = resp.json()
        embeddings = data.get("embeddings")
        if isinstance(embeddings, list) and len(embeddings) == len(texts):
            return [_l2_normalize([float(x) for x in row]) for row in embeddings]
    except Exception as exc:  # noqa: BLE001
        log.warning("ollama embed failed, falling back if local model available: %s", exc)
    return None


def ollama_embed_available() -> bool:
    settings = get_settings()
    base_url = (settings.ollama_embed_base_url or "").strip().rstrip("/")
    model = (settings.ollama_embed_model or "").strip()
    if not base_url or not model:
        return False
    try:
        with httpx.Client(timeout=2.0) as client:
            resp = client.get(f"{base_url}/api/tags")
            resp.raise_for_status()
            names = [m.get("name", "") for m in (resp.json().get("models") or [])]
        return any(name == model or name.startswith(model.split(":")[0]) for name in names)
    except Exception:  # noqa: BLE001
        return False


def get_bge_model() -> Any:
    """进程级 BGE-M3 单例（未走 Ollama 时回退到 sentence-transformers，只加载一次）。"""
    global _model, _model_path
    path = get_settings().bge_model_path
    if _model is not None and _model_path == path:
        return _model
    with _lock:
        if _model is not None and _model_path == path:
            return _model
        from sentence_transformers import SentenceTransformer

        log.info("loading BGE-M3 model path=%s", path)
        _model = SentenceTransformer(path)
        _model_path = path
        return _model


def encode_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    ollama_vecs = _encode_via_ollama(texts)
    if ollama_vecs is not None:
        return ollama_vecs
    model = get_bge_model()
    return model.encode(texts, normalize_embeddings=True).tolist()


async def encode_texts_async(texts: list[str]) -> list[list[float]]:
    """放到线程池执行编码并限制并发度，避免阻塞 FastAPI 事件循环与 SSE 流。"""
    async with _infer_semaphore:
        return await asyncio.to_thread(encode_texts, texts)
