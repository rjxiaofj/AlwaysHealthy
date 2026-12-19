"""周期解析：用户说几天就得是几天。

真实缺陷：用户说「帮我生成一个7天的计划」，系统生成 14 天。三层都断了：
1. `detect` 只认「生成计划」这种连续短语，中间插了周期就判成咨询；
2. `plan_duration_from` 只认阿拉伯数字，说「七天」「一周」全部落默认 14；
3. 确认卡上补一句「7天」，节点不重新解析，duration 还是 14。
"""

import pytest

from app.agents import supervisor


@pytest.mark.parametrize(
    "text,expected",
    [
        # 用户原话就是这一类
        ("帮我生成一个7天的计划", 7),
        ("帮我生成一个7天的健康计划", 7),
        ("生成7天计划", 7),
        ("做一个7天的计划", 7),
        ("我想做一个7天计划", 7),
        ("来一份7天的减脂计划", 7),
        # 中文数字，口语里比阿拉伯数字还常见
        ("生成一个七天计划", 7),
        ("帮我制定七天计划", 7),
        # 非 7 天倍数（如 5天、10天）自动向上对齐到 7 天倍数
        ("给我定制一个5天的计划", 7),
        ("做一个十天的计划", 14),
        ("生成一个21天的计划", 21),
        # 周的表达，一周按 7 天折算
        ("给我来一个一周的计划", 7),
        ("想要两周的计划", 14),
        ("生成三个星期的计划", 21),
        ("做个8周的计划", 56),
        # 明确写了 30 天 / 月 / 半年 / 年
        ("生成一个30天的计划", 30),
        ("帮我定制一个月的计划", 30),
        ("制定一个3个月的减脂计划", 90),
        ("给我做半年的健康计划", 180),
        ("定制一个1年的控压计划", 365),
        ("制定两年的运动计划", 730),
        ("做一个三年的计划", 1095),
        # 没写周期就用默认值
        ("帮我生成计划", 14),
    ],
)
def test_duration_follows_user_words(text: str, expected: int) -> None:
    assert supervisor.plan_duration_from(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "帮我生成一个7天的计划",
        "生成7天计划",
        "生成一个七天计划",
        "给我来一个一周的计划",
        "来一份7天的减脂计划",
        "帮我做个7天计划",
        "请你帮我出一个7天增肌的计划",
        "请你帮我出一个7天的计划，我需要增肌",
    ],
)
def test_plan_request_with_duration_is_plan_create(text: str) -> None:
    """说了周期就是在要计划，不能被判成咨询丢给检索口径。"""
    assert supervisor.detect(text) == "plan_create"


def test_duration_ignores_non_period_numbers() -> None:
    """年龄、体重、血压里的数字不是周期。"""
    assert supervisor.plan_duration_from("我今年39岁，男，身高175，体重88公斤") == 14
    assert supervisor.plan_duration_from("血压150/95") == 14
    assert supervisor.plan_duration_from("") == 14


def test_duration_with_zero_default_means_unset() -> None:
    """确认卡补答用 default=0 区分「这句话里没写周期」，没写就沿用原值。"""
    assert supervisor.plan_duration_from("7天", default=0) == 7
    assert supervisor.plan_duration_from("想减重", default=0) == 0
    assert supervisor.plan_duration_from("改成两周吧", default=0) == 14


def test_consult_question_is_not_plan_create() -> None:
    """光提到「计划」但在问问题，仍按咨询走。"""
    assert supervisor.detect("这个计划对心脏有没有影响") == "consult"
    assert supervisor.detect("每天喝多少水合适") == "consult"


async def test_detect_with_llm_prefers_model_classification() -> None:
    class FakeLLM:
        ready = True

        async def complete(self, system: str, user: str, temperature: float = 0, agent: str = "") -> str:
            return '{"intent":"plan_create","duration_days":7,"goal":"增肌"}'

    intent, duration, goal = await supervisor.detect_with_llm("帮我安排一下下周增肌怎么练怎么吃", llm=FakeLLM())
    assert intent == "plan_create"
    assert duration == 7
    assert goal == "增肌"


async def test_detect_with_llm_falls_back_when_llm_unavailable() -> None:
    intent, duration, goal = await supervisor.detect_with_llm("请你帮我出一个7天增肌的计划", llm=None)
    assert intent == "plan_create"
    assert duration is None
    assert goal == ""
