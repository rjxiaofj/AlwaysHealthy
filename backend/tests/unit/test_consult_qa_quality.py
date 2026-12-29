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
    assert len(card["options"]) == 5
    assert card["placeholder"]

    answer = result["answer"]
    assert "**常见可能方向**" not in answer and "常见可能方向" not in answer
    assert "暂未查到" in answer and "记录" in answer
    assert "**先确认 2 个关键问题**" in answer
    question_block = answer.split("**先确认 2 个关键问题**", 1)[1].split("**就医边界**", 1)[0]
    question_lines = [line for line in question_block.splitlines() if line.strip().startswith("- ")]
    assert len(question_lines) == 2
    assert "**就医边界**" in answer and ("就医" in answer or "就诊" in answer)
    assert "**安全提醒**" in answer
    assert "120" in answer or "急诊" in answer
    assert not risk_assessment.check_output_guard(answer, question)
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
# 2b. 第 1 轮个人档案核对（有档案 vs 无档案/无关档案）与旧标记兼容
# ---------------------------------------------------------------------------

FULL_PROFILE_CTX = "\n".join([
    "基础档案：性别:女，年龄:42岁，体重:62kg（记录于 2026-12-20），BMI:22.8",
    "最近已确认指标（来源：个人档案与指标记录）：血压:148/94mmHg（记录于 2026-12-28），空腹血糖:6.8mmol/L（记录于 2026-12-28），心率:88bpm，睡眠时长:5.2小时",
    "个人既往史：高血压、过敏性鼻炎",
    "最近评估（总体高）：心血管(高)、代谢(低)、睡眠与疲劳(低)",
])


@pytest.mark.parametrize("mode", ["online", "offline"])
async def test_vague_symptom_round1_checks_personal_profile(keyword_retriever, mode: str) -> None:
    llm = SpyOnlineLLM() if mode == "online" else OfflineLLM()
    result = await risk_assessment.consult(
        "我最近有点头晕", keyword_retriever, llm, user_context=FULL_PROFILE_CTX
    )
    assert llm.calls == [], "第 1 轮核对档案必须零 LLM 调用"
    answer = result["answer"]
    assert "148/94" in answer and "2026-12-28" in answer
    assert "高血压" in answer and "心血管(高)" in answer
    # 不相关的鼻炎病史与低风险维度不强行关联
    assert "过敏性鼻炎" not in answer and "睡眠与疲劳(低)" not in answer
    assert "常见可能方向" not in answer
    assert "**先确认 2 个关键问题**" in answer and "**就医边界**" in answer
    assert not risk_assessment.check_output_guard(answer, "我最近有点头晕")


async def test_vague_symptom_round1_supports_short_metric_line_and_only_highlights_mid_high_dims(keyword_retriever) -> None:
    ctx = "\n".join([
        "最近已确认指标：血压:128/82mmHg（记录于 2026-12-28）",
        "个人既往史：高血压",
        "最近评估（总体低）：心血管(低)、代谢(中)",
    ])
    result = await risk_assessment.consult(
        "我最近有点头晕", keyword_retriever, OfflineLLM(), user_context=ctx
    )
    answer = result["answer"]
    assert "128/82" in answer and "2026-12-28" in answer
    assert "高血压" in answer and "代谢(中)" in answer
    assert "心血管(低)" not in answer


@pytest.mark.parametrize(
    "user_context",
    [
        "",
        "个人既往史：过敏性鼻炎\n过敏史：青霉素",
        "个人既往史：季节性过敏",
        "基础档案：性别:男，年龄:30岁\n最近已确认指标（来源：个人档案与指标记录）：甘油三酯:2.1mmol/L",
    ],
)
async def test_vague_symptom_round1_irrelevant_or_empty_profile_says_no_record(keyword_retriever, user_context: str) -> None:
    result = await risk_assessment.consult(
        "我最近有点头晕", keyword_retriever, SpyOnlineLLM(), user_context=user_context
    )
    answer = result["answer"]
    assert "暂未查到" in answer and "记录" in answer
    assert "过敏性鼻炎" not in answer and "青霉素" not in answer
    assert "mmHg" not in answer and "甘油三酯" not in answer
    assert not risk_assessment.check_output_guard(answer, "我最近有点头晕")


def test_history_already_clarified_recognizes_legacy_and_new_markers() -> None:
    item = clarifier._TOPIC_BY_NAME["头晕"]
    for marker in ("先确认 2 个关键问题", "先确认几个", "补充说明", "就医边界"):
        history = f"用户：头晕\n助手：关于头晕的情况，{marker}一下"
        assert clarifier._history_already_clarified(item, history)


# ---------------------------------------------------------------------------
# 2c. 第 2 轮迅速切割就医（卡片提交与自由文本双路径、在线与离线、缓存隔离）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["online", "offline"])
@pytest.mark.parametrize("path_kind", ["card", "free_text"])
async def test_triage_handoff_round2_cuts_to_care_without_followup_questions(
    keyword_retriever, mode: str, path_kind: str
) -> None:
    first = await risk_assessment.consult("我最近有点头晕", keyword_retriever, OfflineLLM())
    history = f"用户：我最近有点头晕\n助手：{first['answer'][:180]}"
    if path_kind == "card":
        question = "关于我前面说的头晕：天旋地转的感觉；眼前发黑发虚"
    else:
        question = "好像每隔一会儿就犯一次，这两天还是这样"

    cache = get_semantic_cache()
    cache.clear()
    if mode == "online":
        llm = SpyOnlineLLM(
            "**档案与补充归纳**：结合你近期血压偏高记录和刚补充的发作特点，线上无法确定具体原因，不做诊断。\n\n"
            "- **建议及时就医**：建议尽快到全科/普通内科面诊检查。\n"
            "- **就诊前注意**：发作时先坐下或躺下防跌倒。\n\n"
            "**安全提醒**：若出现胸痛、剧烈头痛、言语不清、单侧肢体无力、意识模糊或晕厥，请立即拨打 120 或前往急诊。\n\n"
            "你最近有没有熬夜或者喝咖啡？还想继续补充其他不舒服吗？"
        )
    else:
        llm = OfflineLLM()

    result = await risk_assessment.consult(
        question, keyword_retriever, llm, user_context=FULL_PROFILE_CTX, history_context=history
    )
    assert "clarify_card" not in result
    answer = result["answer"]
    assert "？" not in answer and "?" not in answer
    _assert_clean_sources(result["sources"])
    assert len(result["sources"]) <= 2

    if mode == "online":
        assert len(llm.calls) == 1, "在线二轮应调用一次 LLM 做收口归纳"
        _, prompt = llm.calls[0]
        # prompt_directive 放在 prompt 最前面
        assert prompt.startswith("【二轮迅速切割就医指令】") or "迅速切割" in prompt.split("用户问题：")[0][:200]
        assert "迅速切割" in prompt and "严禁" in prompt and "追问" in prompt
        assert "不做疾病诊断" in prompt and "不给" in prompt
        assert "**建议及时就医**" in answer or "建议及时就医" in answer
        assert "你最近有没有熬夜" not in answer and "还想继续补充" not in answer
        assert "120" in answer or "急诊" in answer
    else:
        assert llm.calls == []
        assert "148/94" in answer, "有档案时离线收口应带出真实档案线索"
        assert "**建议及时就医**" in answer and "全科/普通内科" in answer
        assert "**就诊前注意**" in answer
        assert "**安全提醒**" in answer and ("120" in answer or "急诊" in answer)
        assert "不做疾病诊断" in answer or "不做诊断" in answer
        assert answer == clarifier.detect_triage_handoff(
            question, history_context=history, user_context=FULL_PROFILE_CTX
        ).fallback_answer

    # 命中二轮收口不写入公共 SemanticCache
    assert cache.get(question) is None
    entries = getattr(cache, "_entries", {})
    assert len(entries) == 0, f"二轮收口不应写入公共语义缓存: {len(entries)}"


@pytest.mark.parametrize("mode", ["online", "offline"])
async def test_triage_handoff_round2_without_profile_offline_and_online_fallback(
    keyword_retriever, mode: str
) -> None:
    question = "关于我前面说的心慌：突然一阵心跳快"
    if mode == "online":
        # 模型越界给剂量与诊断，必须被安全闸门拦回确定性收口模板
        llm = SpyOnlineLLM("你肯定是心律失常，建议服用美托洛尔 25 mg，一天两次。还需要继续问我吗？")
    else:
        llm = OfflineLLM()
    result = await risk_assessment.consult(question, keyword_retriever, llm)
    assert "clarify_card" not in result
    answer = result["answer"]
    assert "mg" not in answer and "美托洛尔" not in answer
    assert "**建议及时就医**" in answer and "心血管内科" in answer
    assert "**就诊前注意**" in answer
    assert "120" in answer or "急诊" in answer
    assert "？" not in answer and "?" not in answer


@pytest.mark.parametrize(
    "question,history",
    [
        ("我现在头晕伴胸痛，大汗淋漓", ""),
        ("我吃氨氯地平期间头晕，氨氯地平吃几毫克？", ""),
        ("头晕时降压药能减半吗", "用户：头晕\n助手：头晕先确认 2 个关键问题"),
        ("老年人头晕怎么预防？", "用户：头晕\n助手：头晕先确认 2 个关键问题"),
        ("今天天气怎么样", ""),
        ("今天天气怎么样", "用户：我上次血压是多少\n助手：最近血压 128/82mmHg"),
    ],
)
def test_triage_handoff_respects_emergency_dose_science_and_context_guards(question: str, history: str) -> None:
    assert clarifier.detect_triage_handoff(question, history_context=history) is None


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
    llm = SpyOnlineLLM("**核心结论**：结合你补充的细节，线上无法确定具体原因，建议及时就医检查。")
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
    monkeypatch.setattr(app.state.graph_deps, "llm", OfflineLLM())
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
    assert "常见可能方向" not in tokens1
    assert "先确认 2 个关键问题" in tokens1
    assert "就医边界" in tokens1
    assert "安全提醒" in tokens1
    assert "从卧位或坐位突然站起" not in tokens1

    messages1 = (await client.get(f"/api/v1/conversations/{conversation_id}/messages", headers=auth)).json()["data"]
    assistant1 = [m for m in messages1 if m["role"] == "assistant"][-1]
    card = assistant1["meta"].get("clarify_card")
    assert card and card["topic"] == "头晕"
    assert len(card["options"]) == 5

    # 路径一：模拟用户点选澄清卡片提交（前缀「关于我前面说的…」）
    events2 = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        auth,
        {"content": "关于我前面说的头晕：头昏沉眼前发黑；伴耳鸣或恶心"},
    )
    names2 = [name for name, _ in events2]
    assert "run_completed" in names2, f"第二轮未正常完成: {names2}"

    messages2 = (await client.get(f"/api/v1/conversations/{conversation_id}/messages", headers=auth)).json()["data"]
    assistant2 = [m for m in messages2 if m["role"] == "assistant"][-1]
    assert assistant2["id"] != assistant1["id"]
    assert not assistant2["meta"].get("clarify_card")
    assert "先确认 2 个关键问题" not in assistant2["content"]
    assert "**建议及时就医**" in assistant2["content"] and "全科/普通内科" in assistant2["content"]
    assert "**就诊前注意**" in assistant2["content"] and "120" in assistant2["content"]
    assert "？" not in assistant2["content"] and "?" not in assistant2["content"]

    # 路径二：另一会话中用户第 2 轮直接自由文本补充，离线收口建议及时就医且不再弹卡、不再追问
    conv_free = await new_conversation(client, auth)
    events_f1 = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_free}/messages/stream",
        auth,
        {"content": "你好，我最近有点头晕，为什么？"},
    )
    assert "run_completed" in [name for name, _ in events_f1]
    events_f2 = await collect_events(
        client,
        "POST",
        f"/api/v1/conversations/{conv_free}/messages/stream",
        auth,
        {"content": "我补充一下头晕的情况，好像每隔一会儿就犯一次"},
    )
    assert "run_completed" in [name for name, _ in events_f2]
    messages_f = (await client.get(f"/api/v1/conversations/{conv_free}/messages", headers=auth)).json()["data"]
    assistant_f1 = [m for m in messages_f if m["role"] == "assistant"][-2]
    assert assistant_f1["meta"].get("clarify_card"), "第二条会话首轮也应下发澄清卡"
    assistant_f2 = [m for m in messages_f if m["role"] == "assistant"][-1]
    assert not assistant_f2["meta"].get("clarify_card")
    assert "**建议及时就医**" in assistant_f2["content"]
    assert "？" not in assistant_f2["content"] and "?" not in assistant_f2["content"]
