"""意图识别边界：寒暄不能被当成健康咨询打回「检索不到资料」。

用户发「你好」收到「知识库里没有检索到足够相关的资料」，是这套系统最伤人的一处体验。
这里把「什么叫闲聊」这条线钉住：纯招呼才算，招呼后面跟了身体数据或业务问题就要走原来的链路。
"""

import pytest

from app.agents import supervisor


@pytest.mark.parametrize(
    "text",
    [
        "你好",
        "您好",
        "在吗",
        "早上好",
        "谢谢",
        "你是谁",
        "你能做什么",
        "你好！",
        "hi",
        "hello，你在吗",
    ],
)
def test_pure_greeting_is_small_talk(text: str) -> None:
    assert supervisor.detect(text) == "small_talk"


@pytest.mark.parametrize(
    "text",
    [
        "你好，我血压 150/95",
        "谢谢，那我还想问睡眠问题",
        "早上好，帮我看看这个报告",
        "你好，我最近总是头晕",
    ],
)
def test_greeting_with_substance_is_not_small_talk(text: str) -> None:
    """招呼词后面带了实质内容，不能被一句寒暄打发掉。"""
    assert supervisor.detect(text) != "small_talk"


def test_numeric_intake_goes_to_assessment() -> None:
    # 报了一串数字，data_collector 能抽出两条以上就按评估走
    assert supervisor.detect("39 岁，男，身高 175，体重 88") == "assessment"


def test_health_question_goes_to_consult() -> None:
    assert supervisor.detect("每天喝多少水合适") == "consult"


def test_explicit_keywords_win() -> None:
    assert supervisor.detect("帮我调整计划") == "plan_adjust"
    assert supervisor.detect("我今天的打卡") == "tracking"
    assert supervisor.detect("帮我做一次评估") == "assessment"


# ---------------------------- 档案维护意图 ----------------------------

@pytest.mark.parametrize(
    "text",
    [
        "我对花生过敏",
        "我现在对花生不过敏了",
        "更新一下我的档案",
        "牛奶和鸡蛋都过敏",
        "帮我改档案里的过敏源",
    ],
)
def test_profile_maintenance_intent(text: str) -> None:
    assert supervisor.detect(text) == "profile_update"


def test_allergy_question_is_consult_not_maintenance() -> None:
    # 「过敏了怎么办」是求建议，不能只悄悄改档案而不回答
    assert supervisor.detect("我对花生过敏怎么办") == "consult"


def test_assessment_data_with_allergy_stays_assessment() -> None:
    # 一句话里既有成串指标又提到过敏，仍按评估走，不能降级成只改档案
    text = "我39岁，男，身高175，体重88公斤，血压150/95，我对花生过敏"
    assert supervisor.detect(text) == "assessment"
