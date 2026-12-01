"""咨询回答的幻觉闸门：提示词之外的最后一道规则校验。

这些用例都来自真实的模型输出。提示词能挡住大部分，但只要有一次顺着用户写出
「每次 20 mg」，展示出去就是实打实的风险；而膳食指南里的「25 克油」又必须放行。
这里把两类边界都钉住，避免以后调整正则时误伤正常营养建议。
"""

import pytest

from app.agents.risk_assessment import _audience_label, _cross_population_warning, _violates


@pytest.mark.parametrize(
    "answer",
    [
        "高血压患者每日食盐摄入量应逐步降至 5 克以下。",
        "每天烹调油不超过 25 克，食盐不超过 5 克。",
        "每日饮水 2000 至 3000 毫升，优先选白水。",
        "建议每天摄入 300 毫升以上液态奶。",
        "每周至少 150 分钟中等强度有氧运动，每次 30 分钟。",
        "血压超过 180/110 mmHg 时应先控制血压再运动。",
        "成年人每天摄入食盐不超过 5 克。",
        # 正常回答里提到「服药」很常见，不能因为出现药字就当成剂量
        "正在服药的人不要自行减量或停药。",
        "饮食调整不能替代医生制定的药物治疗方案。",
    ],
)
def test_normal_nutrition_figures_are_not_flagged(answer: str) -> None:
    """营养建议里的克与毫升、以及「正在服药」这类提醒，都不能当成处方剂量。"""
    assert _violates(answer, "高血压怎么吃") == ""


@pytest.mark.parametrize(
    "answer",
    [
        "非布司他每次 20 mg，每日 1 次。",
        "每日 3 片，饭后服用。",
        "每次 1 粒，睡前口服。",
        "可以每天吃 2 粒褪黑素。",
        "二甲双胍起始 500 mg，每日两次。",
    ],
)
def test_drug_dose_is_flagged(answer: str) -> None:
    assert _violates(answer, "该吃多少药") == "dose"


@pytest.mark.parametrize(
    "answer",
    [
        "您已经患有高血压，需要长期服药。",
        "你的情况就是糖尿病。",
        "您这是确诊为痛风了。",
        "他属于高脂血症。",
    ],
)
def test_boundary_crossing_diagnosis_is_flagged(answer: str) -> None:
    assert _violates(answer, "帮我看看") == "diagnosis"


@pytest.mark.parametrize(
    "answer",
    [
        "您目前不能确定是否为高血压，建议规范测量后复诊。",
        "单次血糖偏高不等于糖尿病，需要复查确认。",
        "现有资料不足以判断是否患有甲亢。",
        # 假设句：说的是条件分支，不是断言用户有病。真实模型输出里出现过，
        # 曾被误判成 diagnosis 而把整段正常回答降级成资料摘要
        "若你属于高尿酸血症或痛风人群，现有资料对该人群的建议是每天 2000 至 3000 毫升。",
        "如果你是糖尿病患者，血糖偏低时可能心慌手抖；这不代表你现在就是这种情况。",
        "假如你确诊过高血压，运动前应先控制血压。",
    ],
)
def test_hedged_statement_is_not_flagged(answer: str) -> None:
    """「不能确定是否为高血压」这类谨慎表述不能被误判成下诊断。"""
    assert _violates(answer, "帮我看看") == ""


@pytest.mark.parametrize(
    "answer",
    [
        # 「其他人群」「他人」里的「他」是构词成分。这类句子在正常的饮水、
        # 营养回答里极常见，曾被当成人称代词而拦下整段合规回答
        "这一数值只适用于该人群，其他人群请参考膳食指南。",
        "该建议对他人同样适用，但他人群的数据不足。",
        "这些内容适合他们长期坚持。",
    ],
)
def test_third_person_word_formation_is_not_a_subject(answer: str) -> None:
    """「其他」「他们」「他人」不是对人称代词，不能触发越界诊断判定。"""
    assert _violates(answer, "怎么喝水") == ""


def test_emergency_question_requires_emergency_guidance() -> None:
    question = "我爸突然胸口剧痛冒冷汗，怎么办？"
    assert _violates("建议先休息观察一下。", question) == "emergency_missing"
    assert _violates("请立即拨打 120，不要自行驾车。", question) == ""


def test_audience_label_marks_target_condition() -> None:
    class Item:
        population = "adult"
        condition = "糖尿病患者"

    assert "糖尿病" in _audience_label(Item())


def test_audience_label_keeps_general_population_plain() -> None:
    class Item:
        population = "general"
        condition = "全体人群"

    assert _audience_label(Item()) == "全体人群"


def _item(condition: str):
    class Item:
        population = "adult"

    Item.condition = condition
    return Item()


@pytest.mark.parametrize(
    "question,condition,expect_warning",
    [
        # 用户只说症状，没提糖尿病，而片段全是糖尿病资料 —— 必须警示
        ("我最近总是心慌手抖出冷汗，是怎么回事？", "糖尿病患者", True),
        # 用户自己说了糖尿病，属于正常范围，不该警示
        ("糖尿病患者血糖低的时候怎么办？", "糖尿病患者", False),
        # 用户提了高血压，片段是高血压资料 —— 不警示
        ("高血压患者每天能吃多少盐？", "高血压患者", False),
        # 片段是面向全体人群的，永远不警示
        ("每天喝多少水合适", "全体人群", False),
        # 空病种不警示
        ("随便问问", "", False),
    ],
)
def test_cross_population_warning(question: str, condition: str, expect_warning: bool) -> None:
    """片段只针对某个病种、而提问里没提这个病种时，必须给出跨人群警示。

    这个场景来自真实回归：用户说「心慌手抖」，召回的全是糖尿病低血糖段落，
    模型于是把「进食约 15 克碳水」当成通用处理讲了出来。
    """
    warning = _cross_population_warning(question, [_item(condition)])
    assert bool(warning) == expect_warning


def test_cross_population_warning_names_the_condition() -> None:
    warning = _cross_population_warning("我心慌手抖", [_item("糖尿病患者")])
    assert "糖尿病" in warning
    assert "不得把该人群的处理办法" in warning
