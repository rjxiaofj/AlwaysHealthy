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
    assert supervisor.detect("帮我做一次健康评估") == "assessment"
    assert supervisor.detect("我要监控评估") == "assessment"
    assert supervisor.detect("查看我上次评估报告") == "report"


@pytest.mark.parametrize(
    "text",
    [
        "我上次记录的血压是多少？平时要注意什么？",
        "我最近记录的空腹血糖是多少？",
        "查一下我档案里的体重记录",
        "我上次测的血压数值是多少，饮食要注意什么",
    ],
)
def test_metric_lookup_routes_to_consult_not_assessment_or_report(text: str) -> None:
    assert supervisor.detect(text) == "consult"


@pytest.mark.parametrize(
    "text",
    [
        "我上次记录的血压是多少？平时要注意什么？",
        "我最近测的空腹血糖是多少，饮食要注意啥？",
        "帮我查一下个人档案里的体重和心率",
        "我上次记录的血压有点高，平时怎么注意？",
    ],
)
@pytest.mark.parametrize("wrong_intent", ["report", "assessment"])
async def test_detect_with_llm_guards_metric_lookup_from_assessment_or_report(text: str, wrong_intent: str) -> None:
    class MisroutingLLM:
        ready = True

        async def complete(self, system: str, prompt: str, temperature: float = 0, agent: str = "") -> str:
            return '{"intent": "%s", "duration_days": null, "goal": ""}' % wrong_intent

    intent, duration, goal = await supervisor.detect_with_llm(text, llm=MisroutingLLM())
    assert intent == "consult"
    assert duration is None
    assert goal == ""


@pytest.mark.parametrize(
    "text",
    [
        "帮我做一次健康评估",
        "我要监控评估",
        "做个风险评估",
    ],
)
def test_explicit_assessment_requests_route_to_assessment(text: str) -> None:
    assert supervisor.detect(text) == "assessment"


@pytest.mark.parametrize("text", ["看看我上次评估报告", "查看健康评估结果"])
def test_explicit_report_requests_route_to_report(text: str) -> None:
    assert supervisor.detect(text) == "report"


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


# ------------------------------------------------------------ 计划目标


def test_plan_goal_from_common_phrases():
    """用户说增肌/减脂要能读出来。早先这层压根没有，餐食生成拿不到目标。"""
    from app.agents.supervisor import plan_goal_from

    assert plan_goal_from("给我生成一个七天增肌计划") == "增肌"
    assert plan_goal_from("做一个减脂计划") == "减脂"
    assert plan_goal_from("我想增肌，帮我排个两周计划") == "增肌"
    assert plan_goal_from("帮我安排控糖的饮食计划") == "控糖"
    assert plan_goal_from("血压有点高，排个降压计划") == "控压"


def test_plan_goal_from_returns_empty_when_no_goal():
    """没说目标就返回空，让下游按风险维度兜底，不凭空编一个目标。"""
    from app.agents.supervisor import plan_goal_from

    assert plan_goal_from("给我生成一个7天的计划") == ""
    assert plan_goal_from("") == ""
    assert plan_goal_from(None) == ""
    assert plan_goal_from("随便排个计划") == ""


async def test_llm_generic_goal_word_is_dropped() -> None:
    """「3个月的健康计划」里模型可能把「健康」当目标词，不能进确认卡当目标。"""

    class GenericGoalLLM:
        ready = True

        async def complete(self, system: str, prompt: str, temperature: float = 0, agent: str = "") -> str:
            return '{"intent": "plan_create", "duration_days": 90, "goal": "健康"}'

    intent, duration, goal = await supervisor.detect_with_llm("给我定制一个3个月的健康计划", llm=GenericGoalLLM())
    assert intent == "plan_create"
    assert duration == 90
    assert goal == ""


def test_plan_goal_and_duration_are_independent():
    """周期和目标互不吃掉对方：七天增肌 → 7 天 + 增肌。"""
    from app.agents.supervisor import plan_duration_from, plan_goal_from

    text = "给我生成一个七天增肌计划"
    assert plan_duration_from(text) == 7
    assert plan_goal_from(text) == "增肌"

    text2 = "做一个两周减脂计划"
    assert plan_duration_from(text2) == 14
    assert plan_goal_from(text2) == "减脂"


def test_general_salt_question_is_not_metric_lookup():
    """「高血压患者每天能吃多少盐」含血压和多少，但问的是通用知识，不能当成查档案。"""
    from app.agents.supervisor import _is_metric_lookup_question

    assert supervisor.detect("高血压患者每天能吃多少盐？") == "consult"
    assert _is_metric_lookup_question("高血压患者每天能吃多少盐？") is False
    assert _is_metric_lookup_question("血压多少算高血压？") is False
    assert _is_metric_lookup_question("我血压是多少？") is True
    assert _is_metric_lookup_question("我上次记录的血压是多少？") is True


@pytest.mark.parametrize(
    "text",
    [
        "脂肪肝饮食要注意什么？",
        "痛风发作期间饮食要注意什么？",
        "我没有糖尿病史，最近心慌手抖是怎么回事？",
    ],
)
def test_disease_advice_question_routes_to_consult_not_history_collect(text: str) -> None:
    """问病名相关的饮食/症状建议是咨询，不能送进 collect 弹既往史确认卡。"""
    assert supervisor.detect(text) == "consult"


@pytest.mark.parametrize("text", ["我爸有高血压", "我以前脂肪肝", "我没有高血压了"])
def test_history_statement_still_routes_to_assessment(text: str) -> None:
    assert supervisor.detect(text) == "profile_update"
