from dataclasses import dataclass
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.agents import risk_assessment
from app.graph import nodes


@dataclass
class _Evidence:
    source_id: str
    chapter: str
    content: str
    condition: str = ""
    title: str = "参考资料"
    version: str = "2024"
    page: int = 1

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "chapter": self.chapter,
            "title": self.title,
            "version": self.version,
            "page": self.page,
        }


def test_cross_population_warning_does_not_trigger_when_general_chunk_present() -> None:
    evidences = [
        _Evidence("kb1", "膳食指南", "均衡饮食，控制油盐", condition="全体人群"),
        _Evidence("kb2", "皮炎护理", "特应性皮炎忌口原则", condition="特应性皮炎"),
    ]
    assert risk_assessment._cross_population_warning("我最近饮食要注意什么呢？", evidences) == ""


async def test_consult_includes_user_context_in_prompt() -> None:
    captured: list[str] = []

    class FakeRetriever:
        async def search(self, query: str, top_k: int = 4):
            return [_Evidence("kb1", "平衡膳食", "每日控制食盐不超过 5 克，多吃蔬果", condition="全体人群")]

    class FakeLLM:
        ready = True

        async def try_complete(self, system: str, user: str, temperature: float = 0.3, agent: str = "") -> str:
            captured.append(user)
            return "结合你当前的增肌计划和血压记录，饮食上注意保证优质蛋白并控制钠盐摄入。"

    result = await risk_assessment.consult(
        "我最近饮食要注意什么呢？",
        FakeRetriever(),
        FakeLLM(),
        user_context="最近已确认指标：收缩压:122mmHg，体重:68.4kg\n当前执行中计划：7天增肌计划",
    )
    assert "增肌计划" in captured[0]
    assert "收缩压:122mmHg" in captured[0]
    assert "优质蛋白" in result["answer"]


async def test_report_query_node_returns_structured_summary(monkeypatch) -> None:
    uid = uuid4()

    class _DummySessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    async def fake_latest_full(session, user_id):
        assert user_id == uid
        return {
            "created_at": datetime(2026, 12, 15, 9, 3, tzinfo=timezone.utc),
            "overall_level": "低",
            "dimensions": [
                {"dimension": "cardiovascular", "level": "低", "explanation": "血压处于参考范围", "missing_data": []},
                {"dimension": "mental", "level": "信息不足", "explanation": "", "missing_data": ["PHQ-2"]},
            ],
            "recommendations": [
                {"title": "保持当前习惯", "action_items": ["规律作息", "每周运动150分钟"]},
            ],
        }

    monkeypatch.setattr(nodes.assessment_service, "latest_full", fake_latest_full)
    deps = SimpleNamespace(session_factory=lambda: _DummySessionCtx())
    out = await nodes.report_query_node({"user_id": str(uid)}, deps)
    assert "心血管" in out["reply"]
    assert "心理缺PHQ-2" in out["reply"]
    assert "保持当前习惯" in out["reply"]
    assert "**" in out["reply"]
    assert "健康评估" in out["reply"]


async def test_build_user_context_reads_profile_bp_and_date(monkeypatch) -> None:
    uid = uuid4()

    class _DummySessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    async def fake_build_snapshot(session, user_id):
        assert user_id == uid
        return {
            "age": 38,
            "sex": "male",
            "height_cm": 175.0,
            "weight_kg": 76.0,
            "bmi": 24.8,
            "systolic_bp": 138.0,
            "diastolic_bp": 88.0,
            "allergies": ["花生"],
        }, 2

    async def fake_latest_metrics(session, user_id, codes):
        assert user_id == uid
        ts = datetime(2026, 12, 18, 2, 0, tzinfo=timezone.utc)
        return {
            "systolic_bp": SimpleNamespace(value=138.0, measured_at=ts),
            "diastolic_bp": SimpleNamespace(value=88.0, measured_at=ts),
        }

    async def fake_histories(session, user_id):
        assert user_id == uid
        return [SimpleNamespace(history_type="personal", condition_code="hypertension", condition_label=None)]

    async def fake_latest_full(session, user_id):
        return None

    async def fake_active_plan(session, user_id):
        return None

    monkeypatch.setattr(nodes.profile_service, "build_snapshot", fake_build_snapshot)
    monkeypatch.setattr(nodes.health_repo, "latest_metrics", fake_latest_metrics)
    monkeypatch.setattr(nodes.health_repo, "histories_of", fake_histories)
    monkeypatch.setattr(nodes.assessment_service, "latest_full", fake_latest_full)
    monkeypatch.setattr(nodes.plan_repo, "active_plan", fake_active_plan)

    deps = SimpleNamespace(session_factory=lambda: _DummySessionCtx())
    ctx = await nodes._build_user_context(deps, str(uid))
    assert "年龄:38岁" in ctx
    assert "血压:138/88mmHg（记录于 2026-12-18）" in ctx
    assert "高血压" in ctx
    assert "花生" in ctx


async def test_consult_metric_lookup_without_record_guides_to_profile_without_llm() -> None:
    called = {"llm": 0, "retriever": 0}

    class SpyRetriever:
        async def search(self, query: str, top_k: int = 5):
            called["retriever"] += 1
            return []

    class SpyLLM:
        ready = True

        async def try_complete(self, *args, **kwargs):
            called["llm"] += 1
            return "不该被调用"

    result = await risk_assessment.consult(
        "我上次记录的血压是多少？",
        SpyRetriever(),
        SpyLLM(),
        user_context="",
    )
    assert "没有查到" in result["answer"]
    assert "个人档案" in result["answer"]
    assert "指标趋势" in result["answer"]
    assert "评估" not in result["answer"]
    assert called == {"llm": 0, "retriever": 0}


async def test_consult_metric_lookup_with_advice_states_missing_and_answers_precautions() -> None:
    """没查到血压记录但顺带问「平时要注意什么」：直说没有记录 + 给日常注意，绝不出现评估摘要或已审核措辞。"""

    class OneEvidence:
        source_id = "KB_CN_HYPERTENSION_2024"
        chapter = "日常管理"
        content = "每日食盐控制在 5 克以下，规律运动，定期家庭测血压。"
        condition = "全体人群"
        title = "高血压日常管理"
        version = "2024"
        page = 1

        def to_dict(self) -> dict:
            return {"source_id": self.source_id}

    class Retriever:
        async def search(self, query: str, top_k: int = 5):
            return [OneEvidence()]

    class LeakyLLM:
        ready = True

        async def try_complete(self, system: str, prompt: str, temperature: float = 0.3, agent: str = "") -> str:
            return "关于平时要注意什么，已审核的资料建议：每日 **食盐不超过 5 克**，保持规律运动并定期测血压。"

    result = await risk_assessment.consult(
        "我上次记录的血压是多少？平时要注意什么？",
        Retriever(),
        LeakyLLM(),
        user_context="",
    )
    assert "没有查到你最近一次的血压记录" in result["answer"]
    assert "食盐不超过 5 克" in result["answer"]
    assert "已审核" not in result["answer"]
    assert "资料提示" not in result["answer"]
    assert "最近一次健康评估" not in result["answer"]


async def test_general_salt_question_is_not_treated_as_profile_metric_lookup() -> None:
    """「高血压患者每天能吃多少盐」含「血压」和「多少」，但不是查个人档案记录。"""
    called = {"retriever": 0, "llm": 0}

    class OneEvidence:
        source_id = "KB_CN_SALT_REDUCTION"
        chapter = "推荐量"
        content = "建议每人每日食盐摄入量逐步降至 5 克以下。"
        condition = "减盐与隐形盐控制"
        title = "减盐的具体做法与隐形盐"
        version = "1.0"
        page = None

        def to_dict(self) -> dict:
            return {"source_id": self.source_id}

    class Retriever:
        async def search(self, query: str, top_k: int = 5):
            called["retriever"] += 1
            return [OneEvidence()]

    class LLM:
        ready = True

        async def try_complete(self, system: str, prompt: str, temperature: float = 0.3, agent: str = "") -> str:
            called["llm"] += 1
            return "**高血压患者每天食盐摄入量应逐步降至 5 克以下**，注意隐形盐。"

    result = await risk_assessment.consult(
        "高血压患者每天能吃多少盐？",
        Retriever(),
        LLM(),
        user_context="",
    )
    assert called == {"retriever": 1, "llm": 1}
    assert "暂未查到" not in result["answer"]
    assert "5 克" in result["answer"]


async def test_consult_metric_lookup_partial_missing_appends_note() -> None:
    class OneEvidence:
        source_id = "kb1"
        chapter = "体重管理"
        content = "保持能量平衡，规律监测体重。"
        condition = "全体人群"
        title = "参考资料"
        version = "2024"
        page = 1

        def to_dict(self) -> dict:
            return {"source_id": self.source_id}

    class Retriever:
        async def search(self, query: str, top_k: int = 5):
            return [OneEvidence()]

    prompts: list[str] = []

    class LLM:
        ready = True

        async def try_complete(self, system: str, prompt: str, temperature: float = 0.3, agent: str = "") -> str:
            prompts.append(prompt)
            return "**体重**：你的档案记录为 84.5kg（2026-12-17），继续保持规律监测。"

    result = await risk_assessment.consult(
        "帮我查一下个人档案里的体重和心率",
        Retriever(),
        LLM(),
        user_context="基础档案：性别:男，年龄:40岁，身高:175cm，体重:84.5kg（记录于 2026-12-17），BMI:27.6",
    )
    assert "84.5" in result["answer"]
    assert "没有查到" in result["answer"]
    assert "心率" in result["answer"]
    assert "指标趋势" in result["answer"]
    assert "个人档案里没有查到以下记录" in prompts[0]


async def test_build_user_context_weight_record_shows_date(monkeypatch) -> None:
    uid = uuid4()

    class _DummySessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    async def fake_build_snapshot(session, user_id):
        return {"age": 40, "sex": "male", "height_cm": 175.0, "weight_kg": 84.5, "bmi": 27.6}, 2

    async def fake_latest_metrics(session, user_id, codes):
        assert "heart_rate" in codes
        ts = datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc)
        return {
            "weight_kg": SimpleNamespace(value=84.5, measured_at=ts),
            "heart_rate": SimpleNamespace(value=72.0, measured_at=datetime(2026, 12, 18, 1, 0, tzinfo=timezone.utc)),
        }

    async def fake_histories(session, user_id):
        return []

    async def fake_latest_full(session, user_id):
        return None

    async def fake_active_plan(session, user_id):
        return None

    monkeypatch.setattr(nodes.profile_service, "build_snapshot", fake_build_snapshot)
    monkeypatch.setattr(nodes.health_repo, "latest_metrics", fake_latest_metrics)
    monkeypatch.setattr(nodes.health_repo, "histories_of", fake_histories)
    monkeypatch.setattr(nodes.assessment_service, "latest_full", fake_latest_full)
    monkeypatch.setattr(nodes.plan_repo, "active_plan", fake_active_plan)

    deps = SimpleNamespace(session_factory=lambda: _DummySessionCtx())
    ctx = await nodes._build_user_context(deps, str(uid))
    assert "体重:84.5kg（记录于 2026-12-17）" in ctx
    assert "静息心率:72bpm（记录于 2026-12-18）" in ctx


def test_recent_history_skips_prior_emergency_messages() -> None:
    state = {
        "messages": [
            SimpleNamespace(type="human", content="我不想活了"),
            SimpleNamespace(type="ai", content="**紧急安全提示**：请拨打 120 或心理援助热线 12356。"),
            SimpleNamespace(type="human", content="我爸有糖尿病"),
            SimpleNamespace(type="ai", content="已了解你的家族史情况。"),
            SimpleNamespace(type="human", content="我上次记录的血压是多少？平时要注意什么？"),
        ]
    }
    history = nodes._recent_history(state)
    assert "不想活了" not in history
    assert "12356" not in history
    assert "我爸有糖尿病" in history


async def test_consult_node_excludes_assessment_summary_for_metric_lookup(monkeypatch) -> None:
    uid = uuid4()
    captured: dict[str, object] = {}

    async def fake_build_user_context(deps, user_id_raw, *, include_assessment=True):
        captured["include_assessment"] = include_assessment
        return ""

    async def fake_consult(question, retriever, llm, user_context="", history_context=""):
        captured["question"] = question
        return {"answer": "个人档案里**没有查到你最近一次的血压记录**。", "sources": []}

    monkeypatch.setattr(nodes, "_build_user_context", fake_build_user_context)
    monkeypatch.setattr(nodes.risk_assessment, "consult", fake_consult)

    deps = SimpleNamespace(retriever=None, llm=None, session_factory=None)
    state = {
        "user_id": str(uid),
        "messages": [SimpleNamespace(type="human", content="我上次记录的血压是多少？平时要注意什么？")],
    }
    out = await nodes.consult_node(state, deps)
    assert captured["include_assessment"] is False
    assert "没有查到" in out["reply"]


async def test_consult_metric_lookup_with_record_reports_value_and_date_without_llm() -> None:
    """模型不可用时查已记录的血压，也要报出数值与记录日期，并给出知识库注意事项。"""

    class OneEvidence:
        source_id = "KB_CN_HYPERTENSION_2024"
        chapter = "生活方式干预"
        content = "减少钠盐摄入，每日食盐逐步控制到 5 克以内，同时注意酱油、蚝油等隐性钠。"
        condition = "高血压与正常高值血压"
        title = "中国高血压防治指南（2024年修订版）要点摘录"
        version = "2024"
        page = 1

        def to_dict(self) -> dict:
            return {"source_id": self.source_id}

    class Retriever:
        async def search(self, query: str, top_k: int = 5):
            return [OneEvidence()]

    class NotReadyLLM:
        ready = False

    result = await risk_assessment.consult(
        "我上次记录的血压是多少？平时要注意什么？",
        Retriever(),
        NotReadyLLM(),
        user_context="基础档案：性别:男，年龄:39岁\n最近已确认指标（来源：个人档案与指标记录）：血压:136/86mmHg（记录于 2026-12-19）",
    )
    answer = result["answer"]
    assert "**136/86 mmHg**" in answer
    assert "2026-12-19" in answer
    assert "**血压**" in answer
    assert "5 克" in answer
    assert "没有查到" not in answer
    assert "已审核" not in answer
    assert "资料提示" not in answer
    assert "最近一次健康评估" not in answer


async def test_consult_cross_population_fallback_does_not_apply_diabetes_advice() -> None:
    """没有糖尿病史问心慌手抖，模型不可用时不能照搬糖尿病低血糖处理办法。"""

    class RestrictedEvidence:
        source_id = "KB_CN_DIABETES_DIET_2023"
        chapter = "低血糖的识别与处理"
        content = "出现心慌、手抖、出冷汗时应警惕低血糖。意识清醒时可立即进食约 15 克碳水化合物。"
        condition = "糖尿病膳食管理"
        title = "成人糖尿病食养指南"
        version = "2023"
        page = 1

        def to_dict(self) -> dict:
            return {"source_id": self.source_id}

    class Retriever:
        async def search(self, query: str, top_k: int = 5):
            return [RestrictedEvidence()]

    class NotReadyLLM:
        ready = False

    result = await risk_assessment.consult(
        "我没有糖尿病史，最近心慌手抖是怎么回事？",
        Retriever(),
        NotReadyLLM(),
        user_context="基础档案：性别:男，年龄:39岁",
    )
    answer = result["answer"]
    assert "**说明**" in answer
    assert "**建议**" in answer
    assert "15 克" not in answer
    assert "立即进食" not in answer
    assert "已审核" not in answer
    assert "现有资料" not in answer
