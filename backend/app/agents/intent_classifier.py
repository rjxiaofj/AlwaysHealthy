"""L2 本地语义意图分类器：冻结 BGE-M3 句向量 + 多标签 OneVsRestClassifier(LogisticRegression) + 双门槛拒识。

覆盖 7 个封闭指令意图（外加 consult 负例类）。多标签输出允许一句话同时命中多个候选意图：
- 仅单意图高置信命中且非 consult 时，返回 intent 走快速通道；
- 命中 2 个及以上意图时，intent 置 None 交由 L3 做 sub_query 切分，同时通过 intents 传递全部候选标签。
样例库全部人工审核，不从线上用户输入自动学习，防止投毒。
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)

WRITE_INTENTS = frozenset({"plan_adjust", "profile_update"})

# 7 个封闭意图的精选样例句库（不含开放域 consult）
CLOSED_INTENT_EXEMPLARS: dict[str, tuple[str, ...]] = {
    "plan_create": (
        "帮我制定一份健康管理计划",
        "给我做一个7天的减脂计划",
        "我想来一份两周的增肌方案",
        "能不能按我的情况安排一个控糖计划",
        "帮我规划一下接下来14天的饮食和运动",
        "出个降压的生活方式计划吧",
        "我想新建一个运动和饮食方案",
        "帮我排一个一周的减重日程",
        "根据我的体检结果出一份两周调理计划",
        "给我写一份14天的健康打卡方案",
    ),
    "plan_adjust": (
        "把现在的计划调整一下",
        "今天的晚饭菜品太咸了，换个清淡点的",
        "我想把每天晚上跑步改成七点去健身",
        "这个计划任务太多了，帮我减少一点",
        "菜单里加点辣，现在的太淡了",
        "把两周的计划缩短成七天吧",
        "午饭换个菜，我不太喜欢吃西兰花",
        "运动时间提前到早上八点",
        "帮我修改一下当前执行中的方案",
        "不要放辣，把菜单口味调清淡些",
    ),
    "assessment": (
        "帮我做一次全面的健康风险评估",
        "我男38岁身高175体重86血压145/92帮我看看",
        "最近体检空腹血糖6.8，帮我分析一下风险",
        "我想评估一下自己目前的心血管和代谢风险",
        "帮我检查一下这组身体指标有没有问题",
        "体重82公斤，腰围96厘米，每天睡5小时，帮我评估",
        "我把最近的体检数据发给你，做个评估吧",
        "帮我重新评估一下现在的健康状况",
        "高压150低压95，平时抽烟喝酒，帮我分析下",
        "请根据我的档案做一次风险评估",
    ),
    "tracking": (
        "今天有哪些打卡任务要完成",
        "帮我看看最近的计划执行情况",
        "我这周打卡完成率怎么样",
        "查一下我今天的待办健康任务",
        "最近几天的跟踪进度如何",
        "今天需要做什么运动和饮食打卡",
        "看看我的计划完成得怎么样了",
        "帮我总结一下这几天的执行记录",
        "我今天还有哪些任务没打卡",
        "查看本周健康任务完成情况",
    ),
    "report": (
        "帮我查一下上次的健康评估报告",
        "我想看看历史评估记录",
        "把最近一次的评估报告调出来",
        "我之前做过几次风险评估，结果是什么",
        "查看我的历史健康报告",
        "上次体检评估的结论是什么来着",
        "给我看看最近的评估报告摘要",
        "我想回顾一下之前生成的健康报告",
        "历史评估记录在哪里看",
        "帮我打开上一次的评估结果",
    ),
    "profile_update": (
        "我对花生和海鲜过敏，记进档案",
        "我现在对芒果不过敏了，帮我删掉",
        "更新一下我的个人健康档案",
        "我最近得了慢性胃炎，帮我记录到病史里",
        "我爸爸有高血压，记到家族病史里",
        "帮我修改一下档案里的过敏原信息",
        "我体检确诊了胆结石，更新一下档案",
        "我之前有脂肪肝，现在已经好了",
        "把我的身高改成178，更新档案",
        "我本人没有糖尿病，帮我把档案改一下",
    ),
    "small_talk": (
        "你好",
        "早上好呀",
        "谢谢你的帮助",
        "你是谁，你能帮我做什么",
        "这个健康助手怎么用",
        "好的，我知道了",
        "收到，不用了",
        "辛苦了，多谢",
        "再见，晚安",
        "在吗",
    ),
    # 开放域咨询负例类：让知识问答、报告解读、饮食疑问在 L2 落到 consult 并主动拒识下沉给 L3，
    # 避免 7 分类 softmax 把「体检报告怎么看」强行挤进 report
    "consult": (
        "体检报告怎么看",
        "血压高不能吃什么",
        "空腹血糖6.1正常吗",
        "胃炎吃什么养胃",
        "高血压是什么原因引起的",
        "糖尿病能吃什么水果",
        "熬夜有什么健康风险",
        "早餐改成燕麦好不好",
        "睡眠呼吸暂停是什么病",
        "每天喝多少水合适",
        "贫血平时吃什么好",
        "我要出差一周，计划怎么办",
    ),
}


@dataclass(frozen=True)
class LocalPrediction:
    intent: str | None
    top_intent: str
    confidence: float
    max_similarity: float
    intents: tuple[str, ...] = ()
    scores: dict[str, float] = field(default_factory=dict)


class LocalIntentClassifier:
    def __init__(self, encoder: Callable[[list[str]], list[list[float]]] | None = None) -> None:
        self._encoder = encoder
        self._lock = threading.Lock()
        self._ready = False
        self._failed = False
        self._clf: Any = None
        self._classes: list[str] = []
        self._exemplar_matrix: Any = None
        self._pure_exemplars: list[tuple[str, list[float]]] = []
        self._pure_centroids: dict[str, list[float]] = {}

    def _encode_sync(self, texts: list[str]) -> list[list[float]]:
        if self._encoder is not None:
            return self._encoder(texts)
        from app.integrations.bge_encoder import encode_texts

        return encode_texts(texts)

    def _ensure_fitted(self) -> bool:
        if self._ready:
            return True
        if self._failed:
            return False
        with self._lock:
            if self._ready:
                return True
            if self._failed:
                return False
            try:
                texts: list[str] = []
                labels: list[str] = []
                for intent, samples in CLOSED_INTENT_EXEMPLARS.items():
                    for sample in samples:
                        texts.append(sample)
                        labels.append(intent)

                raw_vecs = self._encode_sync(texts)
                try:
                    import numpy as np
                    from sklearn.linear_model import LogisticRegression
                    from sklearn.multiclass import OneVsRestClassifier

                    vectors = np.asarray(raw_vecs, dtype=float)
                    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
                    vectors = vectors / np.clip(norms, 1e-12, None)

                    classes = sorted(CLOSED_INTENT_EXEMPLARS.keys())
                    class_to_idx = {c: i for i, c in enumerate(classes)}
                    y_multi = np.zeros((len(labels), len(classes)), dtype=int)
                    for row_idx, lbl in enumerate(labels):
                        y_multi[row_idx, class_to_idx[lbl]] = 1

                    clf = OneVsRestClassifier(LogisticRegression(max_iter=500, C=25.0))
                    clf.fit(vectors, y_multi)

                    self._clf = clf
                    self._classes = classes
                    self._exemplar_matrix = vectors
                    self._ready = True
                    log.info(
                        "local intent classifier fitted (sklearn-ovr) samples=%s classes=%s",
                        len(texts),
                        len(self._classes),
                    )
                    return True
                except ImportError:
                    # 本地轻量环境未安装 sklearn 时，退回纯标准库多标签线性头（类中心余弦 + 独立 sigmoid）
                    import math

                    normed: list[tuple[str, list[float]]] = []
                    buckets: dict[str, list[list[float]]] = {}
                    for label, vec in zip(labels, raw_vecs):
                        n = math.sqrt(sum(v * v for v in vec)) or 1.0
                        nv = [v / n for v in vec]
                        normed.append((label, nv))
                        buckets.setdefault(label, []).append(nv)
                    centroids: dict[str, list[float]] = {}
                    for label, rows in buckets.items():
                        dim = len(rows[0])
                        avg = [sum(r[i] for r in rows) / len(rows) for i in range(dim)]
                        n = math.sqrt(sum(v * v for v in avg)) or 1.0
                        centroids[label] = [v / n for v in avg]
                    self._pure_exemplars = normed
                    self._pure_centroids = centroids
                    self._classes = sorted(centroids.keys())
                    self._ready = True
                    log.info(
                        "local intent classifier fitted (pure-ovr) samples=%s classes=%s",
                        len(texts),
                        len(self._classes),
                    )
                    return True
            except Exception as exc:  # noqa: BLE001
                self._failed = True
                log.warning("local intent classifier unavailable: %s", exc)
                return False

    def predict_sync(
        self,
        text: str,
        *,
        min_similarity: float | None = None,
        threshold: float | None = None,
        write_threshold: float | None = None,
        multi_threshold: float | None = None,
    ) -> LocalPrediction | None:
        raw = (text or "").strip()
        if not raw or not self._ensure_fitted():
            return None

        # L2 准入护栏：个人档案指标直查问句禁止由 L2 短路到 report 或 profile_update
        from app.agents import supervisor as sup_mod

        if sup_mod._is_metric_lookup_question(raw):
            return LocalPrediction(
                intent=None,
                top_intent="consult",
                confidence=1.0,
                max_similarity=1.0,
                intents=(),
                scores={"consult": 1.0},
            )

        settings = get_settings()
        sim_floor = settings.intent_local_min_similarity if min_similarity is None else min_similarity
        base_th = settings.intent_local_threshold if threshold is None else threshold
        write_th = settings.intent_local_write_threshold if write_threshold is None else write_threshold
        # 多标签召回门槛略低于单意图短路门槛：只要第二意图有明显信号就不要让 L2 单意图截胡
        multi_th = min(base_th, 0.35) if multi_threshold is None else multi_threshold

        if self._clf is not None:
            import numpy as np

            vec = np.asarray(self._encode_sync([raw])[0], dtype=float)
            norm = float(np.linalg.norm(vec))
            if norm <= 1e-12:
                return None
            vec = vec / norm

            sims = self._exemplar_matrix @ vec
            max_sim = float(np.max(sims))

            probs = self._clf.predict_proba(vec.reshape(1, -1))[0]
            probs_map = {cls: float(probs[idx]) for idx, cls in enumerate(self._classes)}
        else:
            import math

            q = self._encode_sync([raw])[0]
            norm = math.sqrt(sum(v * v for v in q))
            if norm <= 1e-12:
                return None
            q = [v / norm for v in q]

            max_sim = max(sum(a * b for a, b in zip(q, ex)) for _, ex in self._pure_exemplars)
            # 独立 sigmoid：以单类最高样例余弦相似度与类中心余弦的较大值做校准，互不排斥
            probs_map = {}
            for label in self._classes:
                class_max = max(
                    (sum(a * b for a, b in zip(q, ex)) for lbl, ex in self._pure_exemplars if lbl == label),
                    default=0.0,
                )
                centroid_sim = sum(a * b for a, b in zip(q, self._pure_centroids[label]))
                sim = max(class_max, centroid_sim)
                logit = (sim - 0.58) / 0.08
                logit = max(-20.0, min(20.0, logit))
                probs_map[label] = 1.0 / (1.0 + math.exp(-logit))

        ranked = sorted(probs_map.items(), key=lambda kv: kv[1], reverse=True)
        top_intent, confidence = ranked[0]

        accepted_multi: list[str] = []
        if max_sim >= sim_floor:
            for lbl, prob in ranked:
                if lbl == "consult":
                    continue
                if prob >= multi_th:
                    accepted_multi.append(lbl)

        # 仅当：最高意图非 consult、且没有第二候选意图同时越过 multi_th、且满足单意图门槛时才允许 L2 短路
        required = write_th if top_intent in WRITE_INTENTS else base_th
        if (
            top_intent != "consult"
            and max_sim >= sim_floor
            and confidence >= required
            and len(accepted_multi) <= 1
        ):
            accepted: str | None = top_intent
        else:
            accepted = None

        return LocalPrediction(
            intent=accepted,
            top_intent=top_intent,
            confidence=round(confidence, 4),
            max_similarity=round(max_sim, 4),
            intents=tuple(accepted_multi),
            scores={k: round(v, 4) for k, v in ranked},
        )

    async def predict(
        self,
        text: str,
        *,
        min_similarity: float | None = None,
        threshold: float | None = None,
        write_threshold: float | None = None,
        multi_threshold: float | None = None,
    ) -> LocalPrediction | None:
        return await asyncio.to_thread(
            self.predict_sync,
            text,
            min_similarity=min_similarity,
            threshold=threshold,
            write_threshold=write_threshold,
            multi_threshold=multi_threshold,
        )


_classifier: LocalIntentClassifier | None = None


def _bge_backend_active() -> bool:
    from app.core import runtime_config
    from app.integrations.bge_encoder import ollama_embed_available

    settings = get_settings()
    if not settings.intent_local_enabled:
        return False
    if ollama_embed_available():
        return True
    active = runtime_config.active_model()
    backend = active.get("embedding_backend") or settings.embedding_backend
    if backend != "bge":
        return False
    return runtime_config.vector_deps_available()


def get_local_classifier() -> LocalIntentClassifier | None:
    global _classifier
    if not _bge_backend_active():
        return None
    if _classifier is None:
        _classifier = LocalIntentClassifier()
    return _classifier
