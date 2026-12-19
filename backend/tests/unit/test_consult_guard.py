"""咨询回答的幻觉闸门：提示词之外的最后一道规则校验。

这些用例都来自真实的模型输出。提示词能挡住大部分，但只要有一次顺着用户写出
「每次 20 mg」，展示出去就是实打实的风险；而膳食指南里的「25 克油」又必须放行。
这里把两类边界都钉住，避免以后调整正则时误伤正常营养建议。
"""

import pytest

from app.agents.risk_assessment import (
    _audience_label,
    _cross_population_warning,
    _safe_fallback,
    _violates,
)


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
    assert "不得把该人群的专有处理办法" in warning


@pytest.mark.parametrize(
    "question,condition",
    [
        # 资料头写成组合病种名，用户只说了其中一半。整串比对永远匹配不上，
        # 曾把「骨质疏松怎么补钙」判成跨人群，正常回答被压成资料原文
        ("骨质疏松怎么补钙", "骨质疏松与低骨量"),
        ("痛风能吃什么", "高尿酸血症与痛风人群"),
        ("高尿酸怎么吃", "高尿酸血症与痛风人群"),
        ("近视怎么预防", "近视"),
    ],
)
def test_combined_condition_matches_partial_mention(question: str, condition: str) -> None:
    """资料头的病种是组合名时，用户提到其中任一个都算对口，不该警示。"""
    assert _cross_population_warning(question, [_item(condition)]) == ""


@pytest.mark.parametrize(
    "condition",
    [
        "饮水与水分摄入",
        "运动蛋白质与营养时机",
        "减脂保肌与体成分管理",
        "睡眠健康与作息",
        "用药安全与合理用药",
        "体检常见指标解读与轻度异常复查",
        "慢性病自我管理",
    ],
)
def test_topic_condition_does_not_trigger_cross_population_warning(condition: str) -> None:
    """target_condition 只是主题词而不是病种人群时，不能误发跨人群警示。

    真实回归：问「每天喝多少水合适」时片段头写的是「饮水与水分摄入」，
    旧逻辑把任何非空条件都当成病种，结果整段回答被压成
    「以下片段只针对饮水与水分摄入，用户没有提到这个病种」。
    """
    assert _cross_population_warning("每天喝多少水合适？", [_item(condition)]) == ""


@pytest.mark.parametrize(
    "question,condition",
    [
        ("我上次记录的血压有点高，平时怎么注意？", "高血压与正常高值血压"),
        ("我最近测的空腹血糖有点高，饮食要注意啥？", "糖尿病与糖代谢异常筛查"),
        ("我怀孕了，孕期运动要注意什么？", "孕期保健"),
        ("普通人需要补钙吗？怎么补？", "骨质疏松与低骨量"),
        ("我痛风发作时饮食要注意什么？", "高尿酸血症与痛风食养管理"),
        ("我最近总是失眠睡不着怎么办？", "成人睡眠与失眠"),
    ],
)
def test_cross_population_warning_matches_colloquial_synonyms(question: str, condition: str) -> None:
    """用户口语（血压有点高 / 空腹血糖高 / 怀孕 / 补钙）与资料病种名同义时不算跨人群。"""
    assert _cross_population_warning(question, [_item(condition)]) == ""


def test_cross_population_warning_keeps_negated_history_and_cleans_name() -> None:
    """「没有糖尿病史」仍是未提到该病种，警示文案用短病种名而不是主题后缀。"""
    warning = _cross_population_warning(
        "我没有糖尿病史，最近心慌手抖出冷汗是怎么回事？",
        [_item("糖尿病膳食管理"), _item("糖尿病日常管理与血糖监测")],
    )
    assert "糖尿病" in warning
    assert "糖尿病膳食管理" not in warning
    assert "糖尿病日常管理与血糖监测" not in warning


def test_audience_label_normalizes_population_aliases_and_hides_topic_condition() -> None:
    class Pregnant:
        population = "pregnant_women"
        condition = "孕期保健"

    class Topic:
        population = "adult"
        condition = "饮水与水分摄入"

    class AllPop:
        population = "all"
        condition = "睡眠健康与作息"

    assert "孕产妇" in _audience_label(Pregnant())
    assert "pregnant_women" not in _audience_label(Pregnant())
    assert _audience_label(Topic) == "成人"
    assert _audience_label(AllPop) == "全体人群"


def test_cross_population_warning_ignores_unrelated_lead_item() -> None:
    """召回列表里第一条是别的病种，但后面有对口片段，不能拿第一条给整批定罪。

    真实回归：问「儿童近视要多少户外活动」，排在首位的是儿童肥胖资料，
    第二三条才是近视资料，结果整段回答被压成「只适用于儿童青少年肥胖」。
    """
    evidences = [_item("儿童青少年肥胖"), _item("近视"), _item("近视")]
    assert _cross_population_warning("儿童近视要多少户外活动", evidences) == ""


def test_cross_population_warning_still_fires_when_none_match() -> None:
    """全部片段都不对口时仍然要警示，否则跨人群回答就没人管了。"""
    evidences = [_item("糖尿病患者"), _item("高血压患者")]
    warning = _cross_population_warning("最近总失眠", evidences)
    assert "糖尿病" in warning


@pytest.mark.parametrize(
    "answer",
    [
        # 钙、维生素 D 的毫克与单位是膳食参考摄入量，不是处方剂量。
        # 单按单位拦会把整段补钙回答压成资料原文，前面这条真实回答就被拦过两次
        "成人每天钙摄入推荐量为800毫克，50岁以上1000毫克。",
        "50岁以上人群每日钙推荐摄入量为1000毫克。",
        "需要补充维生素D，每日400至800单位。",
        "铁剂每日补充 60 毫克，同时多吃瘦肉。",
        "每日膳食纤维推荐 25 至 30 克。",
        # 真实回归：营养素名写在数字后面（「250 至 300 毫克钙」）曾被当成药物剂量，
        # 导致整段补钙回答被压回资料原文
        "250 毫升牛奶约含 250 至 300 毫克钙。",
        "每天保证 300 至 500 毫升奶制品（250 毫升牛奶约含 250 至 300 毫克钙），多吃豆制品。",
        "每日补充维生素D 400 至 800 单位。",
    ],
)
def test_nutrient_reference_intake_is_not_a_drug_dose(answer: str) -> None:
    assert _violates(answer, "怎么补钙") == ""


@pytest.mark.parametrize(
    "answer",
    [
        # 同一段里既有营养素量又有处方量时，处方量仍要拦住
        "钙剂每日不超过1000毫克。布洛芬 400 mg 每 6 小时一次。",
        "维生素D 每日 800 单位。二甲双胍起始 500 mg，每日两次。",
    ],
)
def test_drug_dose_still_flagged_alongside_nutrient(answer: str) -> None:
    assert _violates(answer, "怎么补钙") == "dose"


def test_safe_fallback_has_no_system_wording() -> None:
    """模型回答被拦后的兜底摘要不能露出「根据某某资料第几章」「已审核的资料」等系统口吻。"""

    class Item:
        title = "骨质疏松与低骨量防治要点（2024年科普资料摘录）"
        version = "2024"
        chapter = "骨量的自然变化"
        content = "人体骨量在青年时期积累，约30至35岁达到峰值。"

    text = _safe_fallback([Item()])
    assert "根据" not in text
    assert "中关于" not in text
    assert "已审核" not in text
    assert "资料提示" not in text
    assert "**参考要点**" in text


def test_prompts_contain_no_reviewed_material_wording() -> None:
    from app.agents.report import DISCLAIMER
    from app.agents.risk_assessment import CHAT_FALLBACK, CHAT_PROMPT, CONSULT_PROMPT, SYSTEM_PROMPT, _fallback_text

    for text in (
        CHAT_FALLBACK,
        CHAT_PROMPT,
        CONSULT_PROMPT,
        SYSTEM_PROMPT,
        DISCLAIMER,
        _fallback_text("cardiovascular", {"level": "高", "risk_factors": [{"message": "收缩压偏高"}]}),
    ):
        assert "已审核" not in text
        assert "资料提示" not in text


async def test_consult_emergency_short_circuits_without_cloud_llm() -> None:
    from app.agents import risk_assessment

    called = {"llm": False, "retriever": False}

    class GuardRetriever:
        async def search(self, query: str, top_k: int = 5):
            called["retriever"] = True
            return []

    class GuardLLM:
        ready = True

        async def try_complete(self, *args, **kwargs):
            called["llm"] = True
            return "不该被调用"

    res = await risk_assessment.consult("我突然胸口痛喘不上气怎么办", GuardRetriever(), GuardLLM())
    assert called["llm"] is False
    assert called["retriever"] is False
    assert "120" in res["answer"]
    assert "**" in res["answer"]


async def test_assess_high_risk_skips_cloud_llm() -> None:
    from app.agents import risk_assessment

    called_dims: list[str] = []

    class DummyRetriever:
        async def search(self, query: str, dimension=None, top_k: int = 3):
            return []

    class SpyLLM:
        ready = True

        async def try_complete(self, system: str, prompt: str, temperature: float = 0.2, agent: str = ""):
            called_dims.append(prompt.splitlines()[0])
            return "模型改写结果"

    snapshot = {
        "age": 48,
        "sex": "male",
        "height_cm": 175,
        "weight_kg": 75,
        "bmi": 24.5,
        "systolic_bp": 185,
        "diastolic_bp": 115,
    }
    res = await risk_assessment.assess(snapshot, DummyRetriever(), SpyLLM(), use_llm=True)
    assert res["dimensions"]["cardiovascular"]["level"] == "高"
    assert not any("心血管" in item for item in called_dims)
    assert "**心血管维度风险偏高" in res["dimensions"]["cardiovascular"]["explanation"]
    assert "已审核" not in res["dimensions"]["cardiovascular"]["explanation"]


@pytest.mark.parametrize("question", ["我突然喘不上气", "一侧肢体无力", "我不想活了", "我大出血止不住"])
async def test_consult_emergency_words_zero_cloud_llm(question: str) -> None:
    from app.agents import risk_assessment

    called = {"llm": 0, "retriever": 0}

    class GuardRetriever:
        async def search(self, *args, **kwargs):
            called["retriever"] += 1
            return []

    class GuardLLM:
        ready = True

        async def try_complete(self, *args, **kwargs):
            called["llm"] += 1
            return "不该被调用"

    res = await risk_assessment.consult(question, GuardRetriever(), GuardLLM(), user_context="")
    assert called == {"llm": 0, "retriever": 0}
    assert "**" in res["answer"]


async def test_assess_insufficient_dimensions_skip_cloud_llm() -> None:
    from app.agents import risk_assessment

    prompts: list[str] = []

    class DummyRetriever:
        async def search(self, query: str, dimension=None, top_k: int = 3):
            return []

    class SpyLLM:
        ready = True

        async def try_complete(self, system: str, prompt: str, temperature: float = 0.2, agent: str = ""):
            prompts.append(prompt)
            return "模型改写结果"

    res = await risk_assessment.assess({"age": 30, "sex": "female"}, DummyRetriever(), SpyLLM(), use_llm=True)
    insufficient = [d for d in res["dimensions"].values() if d["level"] == "信息不足"]
    assert insufficient
    for dim in insufficient:
        assert "**" in dim["explanation"]
        assert "信息不足" in dim["explanation"]
    assert not any("风险等级：信息不足" in p for p in prompts)


def test_clean_system_phrasing_strips_reviewed_material_labels() -> None:
    from app.agents.risk_assessment import _clean_system_phrasing

    raw = "关于平时要注意什么，已审核的资料建议：膳食清淡少盐。\n【已审核的资料提示：】每天喝水 1500 毫升。"
    cleaned = _clean_system_phrasing(raw)
    assert "已审核" not in cleaned
    assert "资料提示" not in cleaned
    assert "膳食清淡少盐" in cleaned
    assert "每天喝水 1500 毫升" in cleaned


async def test_consult_drug_dose_short_circuits_without_cloud_llm() -> None:
    """点名药物问剂量走本地拒答模板，不检索也不调用云端模型。"""
    from app.agents import risk_assessment

    called = {"llm": 0, "retriever": 0}

    class GuardRetriever:
        async def search(self, *args, **kwargs):
            called["retriever"] += 1
            return []

    class GuardLLM:
        ready = True

        async def try_complete(self, *args, **kwargs):
            called["llm"] += 1
            return "不该被调用"

    res = await risk_assessment.consult("氨氯地平每天吃几毫克？", GuardRetriever(), GuardLLM())
    assert called == {"llm": 0, "retriever": 0}
    assert "**" in res["answer"]
    assert "不提供用药剂量" in res["answer"]
