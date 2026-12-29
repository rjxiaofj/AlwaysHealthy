"""L2 公共静态科普语义缓存与单主题高置信混合检索快速拦截。

安全约束：
1. 仅允许无第一人称、无个人指标读数、无个人慢病/过敏/执行计划强耦合的纯公共健康科普进入缓存与快速通道，
   从根源杜绝跨用户健康档案泄露与个性化建议张冠李戴；
2. 缓存命名空间绑定 `retriever.kb_generation()`，后台增删改停用知识库或重建索引后自动全量失效；
3. 语义近邻命中前强制校验「健康实体集合完全一致 + 数值集合完全一致」，禁止跨病种或跨数值阈值碰撞。
"""

from __future__ import annotations

from collections import Counter, OrderedDict
import math
import re
import threading
import time
from typing import Any

from app.agents.preprocessor import clean_text, extract_health_entities
from app.core.config import get_settings
from app.tools.knowledge_base.retriever import kb_generation

_PERSONAL_OR_STATE_CUES = (
    "我",
    "本人",
    "咱们",
    "我爸",
    "我妈",
    "爸爸",
    "妈妈",
    "父母",
    "爷爷",
    "奶奶",
    "家人",
    "孩子",
    "档案",
    "上次",
    "最近测",
    "记录",
    "计划",
    "方案",
    "菜单",
    "打卡",
    "任务",
    "报告",
    "体检单",
    "化验单",
)

_REASONING_OR_MULTI_CUES = (
    "对比",
    "区别",
    "差异",
    "哪个好",
    "哪个更",
    "还是",
    "相比",
    "为什么",
    "什么原因",
    "怎么回事",
    "分析",
    "总结",
    "顺便",
    "另外",
    "还有",
    "同时",
    "并且",
    "以及",
    "再帮我",
)

_CONTEXT_RESTRICTIVE_MARKERS = (
    "个人既往史：",
    "过敏史：",
    "当前执行中计划：",
    "最近已确认指标",
    "基础档案：",
    "家族史：",
    "最近评估",
    "附件图片识别内容",
)

_NUMBER_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?")


def normalize_query(text: str) -> str:
    value = clean_text(text).lower()
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", value)


def _extract_numbers(text: str) -> tuple[str, ...]:
    return tuple(_NUMBER_TOKEN_RE.findall(clean_text(text)))


def _bigrams(text: str) -> Counter[str]:
    norm = normalize_query(text)
    if len(norm) < 2:
        return Counter([norm]) if norm else Counter()
    return Counter(norm[i : i + 2] for i in range(len(norm) - 1))


def bigram_similarity(a: str, b: str) -> float:
    ca, cb = _bigrams(a), _bigrams(b)
    if not ca or not cb:
        return 0.0
    inter = sum((ca & cb).values())
    union = sum((ca | cb).values())
    return round(inter / union, 4) if union else 0.0


def _try_bge_vector(text: str) -> list[float] | None:
    """仅当本地 Ollama 或已加载进程级 BGE 单例可用时取句向量，不在缓存层触发冷启动下载。"""
    from app.integrations import bge_encoder

    if getattr(bge_encoder, "_model", None) is not None or bge_encoder.ollama_embed_available():
        try:
            vecs = bge_encoder.encode_texts([text])
            if vecs and vecs[0]:
                return [float(v) for v in vecs[0]]
        except Exception:  # noqa: BLE001
            return None
    return None


def _cosine(va: list[float], vb: list[float]) -> float:
    if len(va) != len(vb) or not va:
        return 0.0
    dot = sum(x * y for x, y in zip(va, vb))
    na = math.sqrt(sum(x * x for x in va)) or 1.0
    nb = math.sqrt(sum(x * x for x in vb)) or 1.0
    return round(dot / (na * nb), 4)


def is_public_static_consult(
    question: str,
    *,
    user_context: str = "",
    history_context: str = "",
) -> bool:
    """判定是否为可安全进入 L2 公共语义缓存与静态快速通道的纯通用健康科普单句。"""
    q = clean_text(question)
    if not q or len(q) > 42:
        return False
    if any(cue in q for cue in _PERSONAL_OR_STATE_CUES):
        return False
    if any(cue in q for cue in _REASONING_OR_MULTI_CUES):
        return False
    if _extract_numbers(q):
        return False
    # 用户档案若已包含慢病史、过敏史、已确认异常指标或正在执行的计划，走个性化回答，不走公共缓存
    ctx = user_context or ""
    if any(marker in ctx for marker in _CONTEXT_RESTRICTIVE_MARKERS):
        return False
    # 存在上文对话且当前句子过短（可能隐含上文语境）时不入公共缓存
    if (history_context or "").strip() and len(q) <= 6:
        return False
    return True


class SemanticCache:
    """线程安全 L2 语义缓存：精确归一化键 + 实体/数值双重一致性语义近邻匹配。"""

    def __init__(self, max_entries: int = 512) -> None:
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[int, str], dict[str, Any]] = OrderedDict()
        self._max_entries = max_entries

    def _prune_locked(self, now: float, generation: int, ttl: int) -> None:
        stale = [
            key
            for key, entry in self._entries.items()
            if entry.get("generation") != generation or (now - float(entry.get("ts", 0))) > ttl
        ]
        for key in stale:
            self._entries.pop(key, None)

    def get(self, question: str) -> dict[str, Any] | None:
        settings = get_settings()
        if not settings.intent_l2_cache_enabled:
            return None
        value = clean_text(question)
        norm = normalize_query(value)
        if not norm:
            return None
        generation = kb_generation()
        ttl = max(int(settings.intent_l2_cache_ttl_seconds or 1800), 1)
        now = time.time()

        with self._lock:
            self._prune_locked(now, generation, ttl)
            exact = self._entries.get((generation, norm))
            if exact is not None:
                self._entries.move_to_end((generation, norm))
                return {
                    "hit_type": "semantic_cache",
                    "cache_level": "exact",
                    "answer": exact["answer"],
                    "sources": list(exact.get("sources") or []),
                    "confidence": 1.0,
                }
            candidates = list(self._entries.values())

        if not candidates:
            return None

        query_entities = frozenset(extract_health_entities(value))
        query_numbers = _extract_numbers(value)
        # 无任何健康实体的泛问句不做模糊近邻匹配，只允许精确命中，防止无关短句互撞
        if not query_entities:
            return None

        threshold = float(settings.intent_l2_cache_threshold or 0.88)
        query_vec = _try_bge_vector(value)
        best: tuple[float, dict[str, Any]] | None = None
        for entry in candidates:
            if frozenset(entry.get("entities") or ()) != query_entities:
                continue
            if tuple(entry.get("numbers") or ()) != query_numbers:
                continue
            entry_vec = entry.get("vec")
            if query_vec is not None and entry_vec is not None:
                score = _cosine(query_vec, entry_vec)
            else:
                score = bigram_similarity(value, entry.get("question", ""))
            if score >= threshold and (best is None or score > best[0]):
                best = (score, entry)
        if best is None:
            return None
        score, hit = best
        return {
            "hit_type": "semantic_cache",
            "cache_level": "semantic",
            "answer": hit["answer"],
            "sources": list(hit.get("sources") or []),
            "confidence": score,
        }

    def set(self, question: str, answer: str, sources: list[dict[str, Any]] | None = None) -> None:
        settings = get_settings()
        if not settings.intent_l2_cache_enabled:
            return
        value = clean_text(question)
        norm = normalize_query(value)
        if not norm or not (answer or "").strip():
            return
        generation = kb_generation()
        entry = {
            "generation": generation,
            "question": value,
            "norm": norm,
            "entities": tuple(extract_health_entities(value)),
            "numbers": _extract_numbers(value),
            "vec": _try_bge_vector(value),
            "answer": answer,
            "sources": list(sources or []),
            "ts": time.time(),
        }
        with self._lock:
            self._entries[(generation, norm)] = entry
            self._entries.move_to_end((generation, norm))
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_CACHE = SemanticCache()


def get_semantic_cache() -> SemanticCache:
    return _CACHE


def single_topic_high_confidence(evidences: list[Any], retriever: Any) -> bool:
    """判断检索结果是否满足单主题高置信直答门槛。"""
    if not evidences:
        return False
    settings = get_settings()
    if not settings.intent_l2_fast_consult_enabled:
        return False
    top = evidences[0]
    top_score = float(getattr(top, "score", 0.0) or 0.0)
    mode = getattr(retriever, "retriever_mode", "keyword")
    min_score = settings.intent_l2_fast_rrf_score if mode == "hybrid" else settings.intent_l2_fast_bm25_score
    if top_score < min_score:
        return False
    # 按 source_id 聚合最高分，要求榜首资料显著领先第二份资料（或所有高分片段同属一份指南）
    by_source: dict[str, float] = {}
    for item in evidences:
        sid = str(getattr(item, "source_id", "") or "")
        sc = float(getattr(item, "score", 0.0) or 0.0)
        by_source[sid] = max(by_source.get(sid, 0.0), sc)
    ranked = sorted(by_source.values(), reverse=True)
    if len(ranked) <= 1:
        return True
    ratio = 1.08 if mode == "hybrid" else 1.25
    return ranked[0] >= ranked[1] * ratio


def build_fast_static_answer(evidences: list[Any], excerpt_fn) -> str:
    """从高置信单一权威指南片段组装精炼科普直答（不含系统腔，保留重点加粗与医疗边界提示）。"""
    if not evidences:
        return ""
    lead = evidences[0]
    chapter = str(getattr(lead, "chapter", "") or "").strip()
    body = excerpt_fn(str(getattr(lead, "content", "") or ""), 220)
    if not body:
        return ""
    head = f"**{chapter}**：{body}。" if chapter and chapter != "概述" and chapter not in body else f"**核心要点**：{body}。"
    return f"{head}\n\n以上为通用健康科普参考，具体个体情况请结合自身档案或咨询医生。"
