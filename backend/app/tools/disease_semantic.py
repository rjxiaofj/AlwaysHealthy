"""L2 病名概念语义召回：用 BGE-M3 把口语表达（如「肾里有石头」「腰子长结石」）
与 disease_catalog.yaml 中的标准病名/别名/口语库做向量近邻匹配。

双门槛约束：
1. 最高相似度 >= min_similarity（默认 0.72），防止症状描述（如「腰疼」）误召回成疾病。
2. 第一名与第二名不同病种的分差 >= min_margin（默认 0.05），模糊或歧义时主动弃权下沉 L3。
"""

from __future__ import annotations

import asyncio
import math
import threading
from typing import Any

from app.core.logging import get_logger
from app.tools.histories import DISEASE_CATALOG, HISTORY_CODES

log = get_logger(__name__)

_lock = threading.Lock()
_ready = False
_failed = False
_entries: list[tuple[str, str, list[float]]] = []  # (code, phrase, norm_vec)


def _normalize(vec: list[float]) -> list[float]:
    n = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / n for v in vec]


def _ensure_index() -> bool:
    global _ready, _failed, _entries
    if _ready:
        return True
    if _failed:
        return False
    with _lock:
        if _ready:
            return True
        if _failed:
            return False
        try:
            from app.integrations.bge_encoder import encode_texts, ollama_embed_available
            from app.core import runtime_config

            if not ollama_embed_available() and not runtime_config.vector_deps_available():
                _failed = True
                return False

            pairs: list[tuple[str, str]] = []
            for item in DISEASE_CATALOG:
                code = str(item.get("code") or "")
                label = str(item.get("label") or "")
                if not code or not label:
                    continue
                phrases = [label, *(item.get("aliases") or []), *(item.get("colloquial") or [])]
                for p in phrases:
                    ps = str(p).strip()
                    if ps:
                        pairs.append((code, ps))

            vecs = encode_texts([p for _, p in pairs])
            _entries = [(code, phrase, _normalize(vec)) for (code, phrase), vec in zip(pairs, vecs)]
            _ready = True
            log.info("disease semantic index built entries=%s", len(_entries))
            return True
        except Exception as exc:  # noqa: BLE001
            _failed = True
            log.warning("disease semantic index unavailable: %s", exc)
            return False


def recall_sync(
    text: str,
    *,
    min_similarity: float = 0.72,
    min_margin: float = 0.05,
) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw or len(raw) > 80 or not _ensure_index():
        return None
    try:
        from app.integrations.bge_encoder import encode_texts

        q = _normalize(encode_texts([raw])[0])
    except Exception as exc:  # noqa: BLE001
        log.warning("disease semantic encode failed: %s", exc)
        return None

    best_per_code: dict[str, float] = {}
    for code, _, vec in _entries:
        sim = sum(a * b for a, b in zip(q, vec))
        if sim > best_per_code.get(code, -1.0):
            best_per_code[code] = sim

    ranked = sorted(best_per_code.items(), key=lambda kv: kv[1], reverse=True)
    if not ranked:
        return None
    top_code, top_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    if top_score < min_similarity or (top_score - second_score) < min_margin:
        return None
    return {
        "code": top_code,
        "label": HISTORY_CODES.get(top_code, top_code),
        "score": round(top_score, 4),
        "margin": round(top_score - second_score, 4),
    }


async def recall_disease_concept(
    text: str,
    *,
    min_similarity: float = 0.72,
    min_margin: float = 0.05,
) -> dict[str, Any] | None:
    return await asyncio.to_thread(
        recall_sync,
        text,
        min_similarity=min_similarity,
        min_margin=min_margin,
    )
