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
    assert "血压处于参考范围" in out["reply"]
    assert "缺少PHQ-2" in out["reply"]
    assert "保持当前习惯" in out["reply"]
