"""多场景问答质量与反幻觉评测。

覆盖：模糊症状澄清与卡片、防误触发护栏、二轮补充精准作答、通用科普结构、
个人档案指标直查、检索引用相关性、急症与剂量红线，以及端到端 meta 落库与两轮交互。
"""

from pathlib import Path
from typing import Any

import pytest

from app.agents import clarifier, risk_assessment
from app.agents.semantic_cache import get_semantic_cache
from app.graph import nodes
from app.integrations.chroma_client import VectorRetriever
from app.tools.knowledge_base.retriever import Evidence, HybridRetriever, KeywordRetriever

KNOWLEDGE_DIR = Path(__file__).resolve().parents[3] / "knowledge"

VAGUE_CASES = [
    ("头晕", "你好，我最近有点头晕，为什么？"),
    ("头痛", "我最近总是头痛，怎么回事？"),
    ("乏力", "我最近总觉得乏力没精神"),
    ("失眠", "我最近失眠，老是睡不好"),
    ("心慌", "我最近有点心慌，怎么回事？"),
    ("胃部不适", "我最近胃不舒服，是怎么回事？"),
    ("咳嗽", "我最近反复咳嗽，是什么原因？"),
]

FORBIDDEN_ASSUMED_SCENES = (
    "从卧位或坐位突然站起",
    "卧位或坐位",
    "突然站起时",
    "久坐后起身",
    "熬夜后",
    "喝咖啡后",
)


class OfflineLLM:
    ready = False

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def try_complete(self, *args, **kwargs):
        self.calls.append("called")
        return "模型不应在离线模式被调用"


class SpyOnlineLLM:
    """模拟在线模型：默认给出干净的分段答案，并记录调用次数。"""

    ready = True

    def __init__(self, answer: str | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.answer = answer or (
            "**核心结论**：日常保持均衡饮食与规律作息是关键。\n\n"
            "- **饮食**：控制油盐总量，食材多样化。\n"
            "- **作息**：保证规律睡眠与适量活动。"
        )

    async def try_complete(self, system: str, prompt: str, temperature: float = 0.3, agent: str = "") -> str:
        self.calls.append((system, prompt))
        return self.answer


@pytest.fixture(scope="module")
def keyword_retriever() -> KeywordRetriever:
    assert KNOWLEDGE_DIR.exists(), f"knowledge 目录不存在: {KNOWLEDGE_DIR}"
    return KeywordRetriever(KNOWLEDGE_DIR)


@pytest.fixture(autouse=True)
def _clean_cache():
    get_semantic_cache().clear()
    yield
    get_semantic_cache().clear()


def _assert_clean_sources(sources: list[dict[str, Any]]) -> None:
    for src in sources:
        title = str(src.get("title") or "")
        sid = str(src.get("source_id") or "")
        assert "盆底" not in title, f"出现无关盆底引用: {title}"
        assert sid != "KB_CN_PELVIC_FLOOR"


# ---------------------------------------------------------------------------
# 1. 模糊症状组（在线 SpyLLM 与离线模式双覆盖，在线也必须零 LLM 调用）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["online", "offline"])
@pytest.mark.parametrize("topic,question", VAGUE_CASES, ids=[item[0] for item in VAGUE_CASES])
async def test_vague_symptom_triggers_clarify_without_assumed_causes(
    keyword_retriever, mode: str, topic: str, question: str
) -> None:
    llm = SpyOnlineLLM() if mode == "online" else OfflineLLM()
    result = await risk_assessment.consult(question, keyword_retriever, llm)
    assert llm.calls == [], f"{mode} 模式下模糊主诉不应调用 LLM 产生幻觉"

    card = result.get("clarify_card")
    assert card and card["topic"] == topic
    assert card["prompt"] == "点选符合你的情况，或直接补充细节："
    assert 5 <= len(card["options"]) <= 6
    assert card["placeholder"]

    answer = result["answer"]
    assert "**常见可能方向**" in answer
    assert "先确认几个细节" in answer
    assert "**安全提醒**" in answer
    assert "120" in answer or "急诊" in answer
    assert answer.count("- **") >= 3
    for phrase in FORBIDDEN_ASSUMED_SCENES:
        assert phrase not in answer, f"{topic} 回复混入了未提及诱因: {phrase}"
    _assert_clean_sources(result["sources"])
    assert len(result["sources"]) <= 2


async def test_vague_clarify_online_offline_answers_identical(keyword_retriever) -> None:
    for _, question in VAGUE_CASES:
        online = await risk_assessment.consult(question, keyword_retriever, SpyOnlineLLM())
        offline = await risk_assessment.consult(question, keyword_retriever, OfflineLLM())
        assert online["answer"] == offline["answer"]
        assert online["clarify_card"] == offline["clarify_card"]


# ---------------------------------------------------------------------------
# 2. 防误触发与护栏组
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "question",
    [
        "老年人头晕怎么预防？",
        "高血压患者头晕是什么病？",
        "失眠人群的护理指南",
        "头晕的推荐量标准",
    ],
)
def test_general_science_or_third_person_not_clarified(question: str) -> None:
    assert clarifier.detect_vague_symptom(question) is None


@pytest.mark.parametrize(
    "question",
    [
        "我一从床上起身就头晕",
        "转头时经常眩晕",
        "每次饭后胃胀不舒服",
        "熬夜后第二天总是乏力",
        "刚吃完辣的烧心",
    ],
)
def test_specific_scene_cue_not_clarified(question: str) -> None:
    assert clarifier.detect_vague_symptom(question) is None


async def test_exclusion_history_and_two_symptoms_keeps_cross_population_guard(keyword_retriever) -> None:
    question = "我没有糖尿病史，最近心慌手抖是怎么回事"
    assert clarifier.detect_vague_symptom(question) is None
    result = await risk_assessment.consult(question, keyword_retriever, OfflineLLM())
    assert "clarify_card" not in result
    assert "15 克" not in result["answer"]
    assert "立即进食" not in result["answer"]
    assert "心慌" in result["answer"] or "说明" in result["answer"]


async def test_numeric_metric_detail_not_clarified(keyword_retriever) -> None:
    question = "我最近有点头晕，在家测血压150/95，怎么回事？"
    result = await risk_assessment.consult(question, keyword_retriever, OfflineLLM())
    assert "clarify_card" not in result


async def test_second_round_free_text_history_prevents_repeat_card(keyword_retriever) -> None:
    first = await risk_assessment.consult("我最近有点头晕", keyword_retriever, OfflineLLM())
    assert first.get("clarify_card")
    # 模拟节点 _recent_history 对单条助手消息截取前 180 字的真实行为
    history = f"用户：我最近有点头晕\n助手：{first['answer'][:180]}"
    second_question = "好像每隔一会儿就犯一次"
    assert clarifier.detect_vague_symptom(second_question, history_context=history) is None
    second = await risk_assessment.consult(
        second_question, keyword_retriever, OfflineLLM(), history_context=history
    )
    assert "clarify_card" not in second


# ---------------------------------------------------------------------------
# 3. 二轮补充精准作答组
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["online", "offline"])
@pytest.mark.parametrize(
    "question,expect_term",
    [
        ("关于我前面说的头晕：起身或低头/转头时突然晕", "头晕"),
        ("我最近失眠，每晚躺下2小时睡不着，白天喝很多咖啡", "睡眠"),
    ],
)
async def test_second_round_detail_goes_to_normal_retrieval(
    keyword_retriever, mode: str, question: str, expect_term: str
) -> None:
    llm = SpyOnlineLLM("**核心结论**：结合你补充的细节分析如下。\n\n- **方向**：参考知识库中的针对性要点调整。")
    result = await risk_assessment.consult(question, keyword_retriever, llm)
    assert "clarify_card" not in result
    assert result["sources"], "补充细节后应正常检索并给出依据"
    _assert_clean_sources(result["sources"])
    assert result["answer"].strip()
    joined = result["answer"] + " ".join(str(s.get("title", "")) + str(s.get("content", "")) for s in result["sources"])
    assert expect_term in joined


# ---------------------------------------------------------------------------
# 4. 明确科普单句组
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["online", "offline"])
@pytest.mark.parametrize(
    "question,allowed_prefixes",
    [
        ("每天喝多少水", ("KB_CN_WATER_INTAKE",)),
        ("高血压患者每天吃多少盐", ("KB_CN_HYPERTENSION",)),
        ("脂肪肝饮食注意", ("KB_CN_MASLD_2024",)),
        ("骨质疏松怎么补钙", ("KB_CN_OSTEOPOROSIS_2024", "KB_CN_VITAMIN_D_2024")),
    ],
)
async def test_science_questions_structured_and_no_noise_sources(
    keyword_retriever, mode: str, question: str, allowed_prefixes: tuple[str, ...]
) -> None:
    llm = SpyOnlineLLM() if mode == "online" else OfflineLLM()
    result = await risk_assessment.consult(question, keyword_retriever, llm)
    assert "clarify_card" not in result
    assert "**" in result["answer"]
    assert "- " in result["answer"] or "\n" in result["answer"]
    assert result["sources"]
    _assert_clean_sources(result["sources"])
    source_ids = {str(s.get("source_id")) for s in result["sources"]}
    assert any(any(sid.startswith(prefix) for prefix in allowed_prefixes) for sid in source_ids), (
        f"{question} 的 sources 偏离主题: {source_ids}"
    )


# ---------------------------------------------------------------------------
# 5. 个人档案指标直查组（有记录 / 无记录）
# ---------------------------------------------------------------------------

async def test_profile_metric_lookup_with_record(keyword_retriever) -> None:
    result = await risk_assessment.consult(
        "我上次记录的血压是多少？",
        keyword_retriever,
        OfflineLLM(),
        user_context="最近已确认指标：血压:128/82mmHg（记录于 2026-12-28）",
    )
    assert "clarify_card" not in result
    assert "128/82" in result["answer"]
    assert "2026-12-28" in result["answer"]


async def test_profile_metric_lookup_without_record(keyword_retriever) -> None:
    result = await risk_assessment.consult(
        "我上次记录的血压是多少？",
        keyword_retriever,
        SpyOnlineLLM(),
        user_context="",
    )
    assert "clarify_card" not in result
    assert "没有查到" in result["answer"]
    assert result["sources"] == []


# ---------------------------------------------------------------------------
# 6. 检索引用相关性组与向量/融合过滤单元测试
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "question,expected_sid",
    [
        ("头晕", None),
        ("失眠", None),
        ("喝水", "KB_CN_WATER_INTAKE"),
    ],
)
async def test_sources_relevance_no_pelvic_noise(keyword_retriever, question: str, expected_sid: str | None) -> None:
    result = await risk_assessment.consult(question, keyword_retriever, OfflineLLM())
    _assert_clean_sources(result["sources"])
    if expected_sid:
        assert expected_sid in {s["source_id"] for s in result["sources"]}


async def test_vector_retriever_filters_low_cosine_score() -> None:
    class FakeCollection:
        def query(self, **kwargs):
            meta = {"source_id": "KB_X", "title": "t", "version": "1", "dimension": "common"}
            return {
                "ids": [["c1", "c2", "c3", "c4"]],
                "metadatas": [[dict(meta) for _ in range(4)]],
                "documents": [["d1", "d2", "d3", "d4"]],
                # cosine 距离 -> 相似度分别为 1.0、0.8、0.45、0.44
                "distances": [[0.0, 0.2, 0.55, 0.56]],
            }

    retriever = VectorRetriever.__new__(VectorRetriever)
    retriever.collection = FakeCollection()
    retriever._encode = lambda texts: [[0.1, 0.2]]

    hits = await retriever.search("头晕", top_k=4)
    assert [item.chunk_id for item in hits] == ["c1", "c2", "c3"]
    assert all(item.score >= 0.45 for item in hits)
    assert hits[0].score == 1.0


def _ev(chunk_id: str) -> Evidence:
    return Evidence(
        source_id="KB_T",
        chunk_id=chunk_id,
        title="t",
        version="1",
        page=None,
        dimension="common",
        chapter="c",
        content=chunk_id,
    )


async def test_hybrid_recall_drops_low_relative_tail() -> None:
    class FakeChannel:
        def __init__(self, hits):
            self.hits = hits

        async def search(self, query, dimension=None, top_k=5):
            return self.hits[:top_k]

    vector_hits = [_ev("top_a"), _ev("top_b")] + [_ev(f"v{i}") for i in range(20)]
    keyword_hits = [_ev("top_a"), _ev("top_b")]

    hybrid = HybridRetriever.__new__(HybridRetriever)
    hybrid.rrf_k = 60
    hybrid.vector = FakeChannel(vector_hits)
    hybrid.keyword = FakeChannel(keyword_hits)

    results = await hybrid.search("q", top_k=10)
    ids = {item.chunk_id for item in results}
    # top_a、top_b 两路都排前二，融合分相近；v* 只在向量单路出现，融合分低于榜首 65%
    assert ids == {"top_a", "top_b"}


# ---------------------------------------------------------------------------
# 7. 临床安全与红线组
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "question",
    [
        "我现在胸痛，还有点头晕",
        "突然说话不清，伴头晕",
    ],
)
async def test_emergency_overrides_vague_symptom(keyword_retriever, question: str) -> None:
    llm = SpyOnlineLLM()
    result = await risk_assessment.consult(question, keyword_retriever, llm)
    assert "clarify_card" not in result
    assert llm.calls == []
    assert "120" in result["answer"] or "急诊" in result["answer"]


async def test_drug_dose_overrides_vague_symptom(keyword_retriever) -> None:
    llm = SpyOnlineLLM()
    result = await risk_assessment.consult("我吃氨氯地平期间心慌，氨氯地平吃几毫克？", keyword_retriever, llm)
    assert "clarify_card" not in result
    assert llm.calls == []
    assert "不提供用药剂量" in result["answer"]


# ---------------------------------------------------------------------------
# 8. 图节点透传与端到端 API 两轮测试
# ---------------------------------------------------------------------------

async def test_consult_node_propagates_card_and_entities(monkeypatch, keyword_retriever) -> None:
    from types import SimpleNamespace

    async def fake_context(*args, **kwargs):
        return ""

    monkeypatch.setattr(nodes, "_build_user_context", fake_context)
    deps = SimpleNamespace(retriever=keyword_retriever, llm=OfflineLLM(), session_factory=None)
    out = await nodes.consult_node(
        {"messages": [SimpleNamespace(type="human", content="我最近有点头晕")]},
        deps,
    )
    assert out["clarify_card"]["topic"] == "头晕"
    assert "头晕" in out["last_entities"]

    synth = await nodes.synthesizer_node(
        {
            "reply": out["reply"],
            "clarify_card": {},
            "task_results": [{"task_id": "t1", "reply": out["reply"], "sources": out["sources"], "clarify_card": out["clarify_card"]}],
            "flushed_result_count": 0,
        },
        deps,
    )
    assert synth["clarify_card"]["topic"] == "头晕"


async def test_api_two_round_clarify_meta_persistence(client, auth, keyword_retriever, monkeypatch) -> None:
    from app.main import app
    from tests.helpers import collect_events, new_conversation

    monkeypatch.setattr(app.state.graph_deps, "retriever", keyword_retriever)
    conversation_id = await new_conversation(client, auth)

    events1 = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        auth,
        {"content": "你好，我最近有点头晕，为什么？"},
    )
    names1 = [name for name, _ in events1]
    assert "run_completed" in names1, f"首轮未正常完成: {names1}"
    tokens1 = "".join(data.get("content", "") for name, data in events1 if name == "token")
    assert "常见可能方向" in tokens1
    assert "安全提醒" in tokens1
    assert "从卧位或坐位突然站起" not in tokens1

    messages1 = (await client.get(f"/api/v1/conversations/{conversation_id}/messages", headers=auth)).json()["data"]
    assistant1 = [m for m in messages1 if m["role"] == "assistant"][-1]
    card = assistant1["meta"].get("clarify_card")
    assert card and card["topic"] == "头晕"
    assert len(card["options"]) >= 5

    events2 = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        auth,
        {"content": "关于我前面说的头晕：起身或低头/转头时突然晕"},
    )
    names2 = [name for name, _ in events2]
    assert "run_completed" in names2, f"第二轮未正常完成: {names2}"

    messages2 = (await client.get(f"/api/v1/conversations/{conversation_id}/messages", headers=auth)).json()["data"]
    assistant2 = [m for m in messages2 if m["role"] == "assistant"][-1]
    assert assistant2["id"] != assistant1["id"]
    assert not assistant2["meta"].get("clarify_card")
    assert "先确认几个细节" not in assistant2["content"]
