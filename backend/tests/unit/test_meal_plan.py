from datetime import date, timedelta
import json

import pytest

from app.agents import meal_plan


class FakeLLM:
    def __init__(self, payload: str | None = None, ready: bool = True):
        self.payload = payload
        self.ready = ready
        self.calls = 0

    async def try_complete(self, system, user, temperature=0.3, agent=None):
        self.calls += 1
        return self.payload


def _all_meal_days(tasks):
    days = {}
    for task in tasks:
        days.setdefault(task["scheduled_date"], []).append(task)
    return days


@pytest.mark.asyncio
async def test_fallback_generates_three_meals_per_day():
    start = date(2026, 12, 1)
    tasks = await meal_plan.generate_meals(3, start, allergies=[], llm=None)
    per_day = _all_meal_days(tasks)
    assert len(per_day) == 3
    for day_tasks in per_day.values():
        # 早/中/晚
        assert len(day_tasks) == 3
        assert {t["scheduled_time"] for t in day_tasks} == {"07:30", "12:00", "18:30"}
        assert all(t["category"] == "meal" for t in day_tasks)


@pytest.mark.asyncio
async def test_fallback_excludes_allergen():
    start = date(2026, 12, 1)
    # 牛奶/豆浆/鸡蛋 都过敏时，仍然要排出三餐且不含这些词
    tasks = await meal_plan.generate_meals(4, start, allergies=["牛奶", "鸡蛋", "豆浆"], llm=None)
    joined = " ".join(f"{t['title']}{t['description']}" for t in tasks)
    assert "牛奶" not in joined
    assert "鸡蛋" not in joined
    assert "豆浆" not in joined
    # 依然每天三餐
    assert len(_all_meal_days(tasks)) == 4


@pytest.mark.asyncio
async def test_llm_output_used_when_valid():
    start = date(2026, 12, 1)
    payload = (
        '{"days":[{"breakfast":{"name":"小米粥","detail":"一碗"},"lunch":{"name":"杂粮饭","detail":"配青菜"},'
        '"dinner":{"name":"蔬菜汤","detail":"清淡"}}]}'
    )
    llm = FakeLLM(payload)
    tasks = await meal_plan.generate_meals(1, start, allergies=[], llm=llm)
    assert llm.calls == 1
    titles = [t["title"] for t in tasks]
    assert "早餐 · 小米粥" in titles
    assert "午餐 · 杂粮饭" in titles


@pytest.mark.asyncio
async def test_llm_allergy_violation_falls_back():
    start = date(2026, 12, 1)
    # 模型给了含过敏源的菜，必须整体回落，不能放行
    payload = (
        '{"days":[{"breakfast":{"name":"牛奶麦片","detail":"加牛奶"},"lunch":{"name":"饭","detail":"菜"},'
        '"dinner":{"name":"汤","detail":"淡"}}]}'
    )
    llm = FakeLLM(payload)
    tasks = await meal_plan.generate_meals(1, start, allergies=["牛奶"], llm=llm)
    joined = " ".join(f"{t['title']}{t['description']}" for t in tasks)
    assert "牛奶麦片" not in joined
    assert len(tasks) == 3


@pytest.mark.asyncio
async def test_llm_bad_json_falls_back():
    start = date(2026, 12, 1)
    llm = FakeLLM("这不是 JSON")
    tasks = await meal_plan.generate_meals(2, start, allergies=[], llm=llm)
    assert len(_all_meal_days(tasks)) == 2


@pytest.mark.asyncio
async def test_llm_not_ready_skips_call():
    start = date(2026, 12, 1)
    llm = FakeLLM('{"days":[]}', ready=False)
    tasks = await meal_plan.generate_meals(1, start, allergies=[], llm=llm)
    assert llm.calls == 0
    assert len(tasks) == 3


class RecordingLLM(FakeLLM):
    """记下真正发给模型的提示词，用来验证用户的口味要求有没有带进去。"""

    def __init__(self, payload: str | None = None):
        super().__init__(payload)
        self.user_prompts: list[str] = []

    async def try_complete(self, system, user, temperature=0.3, agent=None):
        self.user_prompts.append(user)
        return await super().try_complete(system, user, temperature, agent)


@pytest.mark.asyncio
async def test_day_preference_reaches_prompt():
    """用户在「改这天的饮食」里写的要求必须进提示词。

    早先 generate_meals_for_day 根本没有这个参数，接口收了 note 就丢掉，
    用户说「想吃辣」重新生成出来照样清淡，看起来像点了没反应。
    """
    day = date(2026, 12, 10)
    payload = (
        '{"breakfast":{"name":"辣味鸡蛋饼","detail":"加小米辣"},"lunch":{"name":"辣子鸡","detail":"微辣"},'
        '"dinner":{"name":"番茄汤","detail":"清淡"}}'
    )
    llm = RecordingLLM(payload)
    await meal_plan.generate_meals_for_day(day, allergies=[], dimensions=[], preference="中午和晚上想吃辣", llm=llm)

    assert llm.user_prompts, "应该调用一次模型"
    prompt = llm.user_prompts[0]
    assert "中午和晚上想吃辣" in prompt
    assert "必须照做" in prompt


@pytest.mark.asyncio
async def test_day_without_preference_keeps_generic_prompt():
    day = date(2026, 12, 10)
    payload = (
        '{"breakfast":{"name":"小米粥","detail":"一碗"},"lunch":{"name":"杂粮饭","detail":"配青菜"},'
        '"dinner":{"name":"蔬菜汤","detail":"清淡"}}'
    )
    llm = RecordingLLM(payload)
    await meal_plan.generate_meals_for_day(day, allergies=[], dimensions=[], llm=llm)

    prompt = llm.user_prompts[0]
    assert "必须照做" not in prompt
    assert "请只生成这一天的早餐、午餐、晚餐" in prompt


@pytest.mark.asyncio
async def test_blank_preference_does_not_add_constraint():
    """只敲了空格不算要求，不能往提示词里塞一句空的强制条件。"""
    day = date(2026, 12, 10)
    llm = RecordingLLM(None)
    await meal_plan.generate_meals_for_day(day, allergies=[], dimensions=[], preference="   ", llm=llm)
    # 模型返回空，回落到内置轮换，也要保证 prompt 里没有空要求
    assert "必须照做" not in llm.user_prompts[0]


class RecordingLLM(FakeLLM):
    """记下真正发给模型的提示词，用来验证用户的口味要求有没有带进去。"""

    def __init__(self, payload: str | None = None):
        super().__init__(payload)
        self.user_prompts: list[str] = []

    async def try_complete(self, system, user, temperature=0.3, agent=None):
        self.user_prompts.append(user)
        return await super().try_complete(system, user, temperature, agent)


@pytest.mark.asyncio
async def test_day_preference_reaches_prompt():
    """用户在「改这天的饮食」里写的要求必须进提示词。

    早先 generate_meals_for_day 根本没有这个参数，接口收了 note 就丢掉，
    用户说「想吃辣」重新生成出来照样清淡，看起来像点了没反应。
    """
    day = date(2026, 12, 10)
    payload = (
        '{"breakfast":{"name":"辣味鸡蛋饼","detail":"加小米辣"},"lunch":{"name":"辣子鸡","detail":"微辣"},'
        '"dinner":{"name":"番茄汤","detail":"清淡"}}'
    )
    llm = RecordingLLM(payload)
    await meal_plan.generate_meals_for_day(day, allergies=[], dimensions=[], preference="中午和晚上想吃辣", llm=llm)

    assert llm.user_prompts, "应该调用一次模型"
    prompt = llm.user_prompts[0]
    assert "中午和晚上想吃辣" in prompt
    assert "必须照做" in prompt


@pytest.mark.asyncio
async def test_day_without_preference_keeps_generic_prompt():
    day = date(2026, 12, 10)
    payload = (
        '{"breakfast":{"name":"小米粥","detail":"一碗"},"lunch":{"name":"杂粮饭","detail":"配青菜"},'
        '"dinner":{"name":"蔬菜汤","detail":"清淡"}}'
    )
    llm = RecordingLLM(payload)
    await meal_plan.generate_meals_for_day(day, allergies=[], dimensions=[], llm=llm)

    prompt = llm.user_prompts[0]
    assert "必须照做" not in prompt
    assert "请只生成这一天的早餐、午餐、晚餐" in prompt


@pytest.mark.asyncio
async def test_blank_preference_does_not_add_constraint():
    """只敲了空格不算要求，不能往提示词里塞一句空的强制条件。"""
    day = date(2026, 12, 10)
    llm = RecordingLLM(None)
    await meal_plan.generate_meals_for_day(day, allergies=[], dimensions=[], preference="   ", llm=llm)
    # 模型返回空，回落到内置轮换，也要保证 prompt 里没有空要求
    assert "必须照做" not in llm.user_prompts[0]


# ------------------------------------------------------------ 知识库依据


class FakeEvidence:
    def __init__(self, chunk_id, title, content, source_id="KB_1"):
        self.chunk_id = chunk_id
        self.title = title
        self.content = content
        self.source_id = source_id


class FakeRetriever:
    """记录每次查询，返回预先准备好的段落。"""

    def __init__(self, hits=None, fail=False):
        self.hits = hits or [FakeEvidence("c1", "中国居民膳食指南（2022）核心要点", "成人每天食盐不超过五克，烹调油二十五到三十克。")]
        self.queries: list[tuple[str, str | None]] = []
        self.fail = fail

    async def search(self, query, dimension=None, top_k=5):
        self.queries.append((query, dimension))
        if self.fail:
            raise RuntimeError("chroma down")
        return self.hits


class CapturingLLM(FakeLLM):
    def __init__(self, payload=None, ready=True):
        super().__init__(payload, ready)
        self.prompts: list[str] = []

    async def try_complete(self, system, user, temperature=0.3, agent=None):
        self.calls += 1
        self.prompts.append(user)
        return self.payload


VALID_PAYLOAD = (
    '{"days":[{"breakfast":{"name":"小米粥","detail":"一碗"},"lunch":{"name":"杂粮饭","detail":"配青菜"},'
    '"dinner":{"name":"蔬菜汤","detail":"清淡"}}]}'
)


@pytest.mark.asyncio
async def test_evidence_reaches_meal_prompt():
    """菜谱要带着知识库依据生成，不是让模型凭空编。"""
    retriever = FakeRetriever()
    llm = CapturingLLM(VALID_PAYLOAD)
    await meal_plan.generate_meals(
        1, date(2026, 12, 1), allergies=[], dimensions=["cardiovascular"], llm=llm, retriever=retriever
    )

    assert retriever.queries, "没有查知识库"
    # 按健康维度查，不是拿整句用户描述查；查询词要落到「盐/蔬菜/主食」这类能配菜的方向
    cardiovascular = [q for q, dim in retriever.queries if dim == "cardiovascular"]
    assert cardiovascular, retriever.queries
    assert any("食盐" in q or "蔬菜" in q or "搭配" in q for q in cardiovascular)
    assert "膳食依据" in llm.prompts[0]
    assert "食盐不超过五克" in llm.prompts[0]


@pytest.mark.asyncio
async def test_evidence_dedupes_same_chunk():
    """几个维度查到同一段时只保留一条，避免提示词里重复三遍。"""
    same = [FakeEvidence("c1", "膳食指南", "限盐五克")]
    retriever = FakeRetriever(same)
    evidence = await meal_plan.retrieve_evidence(retriever, ["cardiovascular", "metabolic", "sleep"], [])
    assert len(evidence) == 1


@pytest.mark.asyncio
async def test_evidence_retrieval_failure_does_not_block_meals():
    """检索挂了也要照常做饭，不能因为知识库不可用就生成不出菜谱。"""
    retriever = FakeRetriever(fail=True)
    llm = CapturingLLM(VALID_PAYLOAD)
    tasks = await meal_plan.generate_meals(
        1, date(2026, 12, 1), allergies=[], dimensions=["metabolic"], llm=llm, retriever=retriever
    )
    assert len(tasks) == 3
    # 没有依据就不写这一节，别留个空标题
    assert "膳食依据" not in llm.prompts[0]


@pytest.mark.asyncio
async def test_no_retriever_keeps_old_behaviour():
    """不传 retriever 时行为与改造前一致，老调用方不受影响。"""
    llm = CapturingLLM(VALID_PAYLOAD)
    tasks = await meal_plan.generate_meals(1, date(2026, 12, 1), allergies=[], llm=llm)
    assert len(tasks) == 3
    assert "膳食依据" not in llm.prompts[0]


@pytest.mark.asyncio
async def test_allergy_query_added_when_present():
    """有过敏源时额外查一次禁忌，避免依据里推荐了不能吃的东西。"""
    retriever = FakeRetriever()
    await meal_plan.retrieve_evidence(retriever, ["metabolic"], ["花生"])
    queries = [q for q, _ in retriever.queries]
    assert any("花生" in q for q in queries)


@pytest.mark.asyncio
async def test_day_regeneration_also_uses_evidence():
    """改某天的三餐同样要带依据，否则改餐等于把菜名重摇一遍。"""
    retriever = FakeRetriever()
    llm = CapturingLLM(
        '{"breakfast":{"name":"燕麦粥","detail":"一碗"},"lunch":{"name":"杂粮饭","detail":"配菜"},'
        '"dinner":{"name":"蔬菜汤","detail":"清淡"}}'
    )
    await meal_plan.generate_meals_for_day(
        date(2026, 12, 1), allergies=[], dimensions=["cardiovascular"], preference="想吃辣", llm=llm, retriever=retriever
    )
    assert "膳食依据" in llm.prompts[0]
    # 用户那句话仍然要在，不能被依据挤掉
    assert "想吃辣" in llm.prompts[0]


@pytest.mark.asyncio
async def test_evidence_picks_distinct_topics():
    """三条依据不能都写限盐，主食和蛋白质也要有人提。

    实测只按相关性取句时，三份高血压资料里最相关的那句全是「每日食盐 5 克」，
    模型照抄三遍限盐，主食怎么配反而没有依据。
    """
    evidence = [
        {
            "title": "高血压指南",
            "content": "每人每日食盐不超过 5 克。每日蔬菜摄入不少于 500 克。主食优先选择全谷物。",
        },
        {
            "title": "食养指南",
            "content": "每日食盐控制在 5 克以内。增加富含钾的蔬果。蛋白质以鱼禽蛋奶豆为主。",
        },
        {
            "title": "膳食指南",
            "content": "成人每天食盐不超过五克。全谷物与杂豆五十到一百五十克。",
        },
    ]
    lines = meal_plan._evidence_lines(evidence)
    assert "食盐" in lines
    # 至少还有另一个方向的句子被选进来
    assert "蔬菜" in lines or "全谷物" in lines or "蛋白质" in lines
    # 同一方向只出现一次，不重复三遍限盐
    assert lines.count("食盐") <= 2


@pytest.mark.asyncio
async def test_evidence_skips_safety_only_sentences():
    """纯安全性表述不该进菜谱提示词。"""
    evidence = [
        {
            "title": "高血压指南",
            "content": "食物不能代替药物。正在服药的人不应自行减量或停药。每日食盐不超过 5 克。",
        }
    ]
    lines = meal_plan._evidence_lines(evidence)
    assert "不能代替药物" not in lines
    assert "停药" not in lines
    assert "食盐不超过 5 克" in lines


# ------------------------------------------------------------ 目标决定三餐结构


def _dishes(tasks):
    return [t["title"].split("·", 1)[-1].strip() for t in tasks if t["category"] == "meal"]


@pytest.mark.asyncio
async def test_goal_reaches_meal_prompt():
    """用户说增肌，提示词里必须出现增肌的结构要求。"""
    llm = CapturingLLM(VALID_PAYLOAD)
    await meal_plan.generate_meals(1, date(2026, 12, 1), allergies=[], llm=llm, goal="增肌")
    prompt = llm.prompts[0]
    assert "增肌" in prompt
    assert "优质蛋白" in prompt
    # 不能只有「清淡少油」，那是通用模板的来源
    assert "主食不能过少" in prompt or "不要刻意节食" in prompt


@pytest.mark.asyncio
async def test_different_goals_get_different_prompts():
    """增肌和减脂的提示词必须不一样，否则就是套模板。"""
    muscle = CapturingLLM(VALID_PAYLOAD)
    await meal_plan.generate_meals(1, date(2026, 12, 1), allergies=[], llm=muscle, goal="增肌")
    fat = CapturingLLM(VALID_PAYLOAD)
    await meal_plan.generate_meals(1, date(2026, 12, 1), allergies=[], llm=fat, goal="减脂")

    assert muscle.prompts[0] != fat.prompts[0]
    assert "增肌" in muscle.prompts[0]
    assert "减脂" in fat.prompts[0]


@pytest.mark.asyncio
async def test_resolve_goal_from_text_and_dimensions():
    assert meal_plan.resolve_goal("增肌", []) == "muscle"
    assert meal_plan.resolve_goal("想减脂", []) == "fat_loss"
    assert meal_plan.resolve_goal("控糖为主", []) == "glucose"
    # 没有目标原话时按风险维度兜底
    assert meal_plan.resolve_goal(None, ["metabolic"]) == "glucose"
    assert meal_plan.resolve_goal(None, ["cardiovascular"]) == "pressure"
    assert meal_plan.resolve_goal(None, []) == "general"
    # 原话优先于维度：说要增肌，即使代谢有风险也按增肌组织三餐
    assert meal_plan.resolve_goal("增肌", ["metabolic"]) == "muscle"


@pytest.mark.asyncio
async def test_fallback_meals_differ_by_goal():
    """模型不可用时兜底菜谱也要按目标分开，不能都端小米粥配南瓜。"""
    start = date(2026, 12, 1)
    muscle = await meal_plan.generate_meals(3, start, allergies=[], llm=None, goal="增肌")
    fat = await meal_plan.generate_meals(3, start, allergies=[], llm=None, goal="减脂")

    muscle_dishes = set(_dishes(muscle))
    fat_dishes = set(_dishes(fat))
    assert muscle_dishes != fat_dishes
    # 增肌有加餐，减脂没有
    assert any(t["title"].startswith("加餐") for t in muscle)
    assert not any(t["title"].startswith("加餐") for t in fat)


@pytest.mark.asyncio
async def test_muscle_fallback_has_enough_protein_and_staple():
    """增肌的兜底里，早餐要有蛋白，主食分量不能是「小半碗」。"""
    tasks = await meal_plan.generate_meals(1, date(2026, 12, 1), allergies=[], goal="增肌")
    breakfast = next(t for t in tasks if t["title"].startswith("早餐"))
    detail = breakfast["description"]
    assert any(word in detail for word in ("蛋", "奶", "豆浆"))
    # 减脂那种「小半碗」不该出现在增肌里
    assert "小半碗" not in detail


@pytest.mark.asyncio
async def test_avoid_dishes_reaches_prompt():
    """重新生成时要把旧菜名带进去，避免改完还是同一批。"""
    llm = CapturingLLM(VALID_PAYLOAD)
    await meal_plan.generate_meals(
        1,
        date(2026, 12, 1),
        allergies=[],
        llm=llm,
        goal="增肌",
        avoid_dishes=["燕麦牛奶配水煮蛋", "小米粥配蒸南瓜和青菜"],
    )
    assert "不要再重复" in llm.prompts[0]
    assert "燕麦牛奶配水煮蛋" in llm.prompts[0]


@pytest.mark.asyncio
async def test_goal_query_added_for_muscle_but_not_kidney():
    """增肌要查蛋白来源，不能查到肾病指南的「限制蛋白质」。"""
    retriever = FakeRetriever()
    await meal_plan.retrieve_evidence(retriever, [], [], goal="增肌")
    queries = [q for q, _ in retriever.queries]
    # 查的是「每天每公斤多少克」这个结论本身，泛泛查蛋白来源会召回钙和盐的段落
    assert any("每公斤体重" in q for q in queries), queries
    assert not any("肾病" in q or "肾脏" in q for q in queries)


def test_is_dietary_accepts_directive_without_numbers():
    """没有具体克数、但有明确烹饪指令的句子也算有用。

    早先只认「含数字」，导致「主食定量、粗细搭配」这类能直接落到菜谱的
    句子被全部过滤掉，控糖与减脂方向的依据召回为空。
    """
    assert meal_plan._is_dietary("主食定量、粗细搭配，优先低升糖的全谷物与杂豆")
    assert meal_plan._is_dietary("控制总能量，主食减到小半碗并优先全谷物")
    assert meal_plan._is_dietary("每日蔬菜不少于 500 克")


def test_is_dietary_rejects_safety_only():
    """纯安全性表述不进菜谱提示词。"""
    assert not meal_plan._is_dietary("食物不能代替药物")
    assert not meal_plan._is_dietary("正在服药的人应咨询医生")
    assert not meal_plan._is_dietary("糖尿病患者的用药需遵医嘱")


def test_is_dietary_rejects_unrelated():
    """不含食材词的句子不算（不是所有句子都在讲吃）。"""
    assert not meal_plan._is_dietary("每周进行中等强度有氧运动，减少久坐")
    assert not meal_plan._is_dietary("保持适宜体重，定期监测")


@pytest.mark.asyncio
async def test_fallback_never_serves_allergen_even_when_nothing_left():
    """所有候选都过敏时，宁可少一顿，也不能推过敏菜。

    精简菜库后暴露出这个坑：原逻辑在「找不到不过敏的」时会无条件取第一个，
    等于把过敏源端给用户。少一顿饭用户能看出来并自己处理，推过敏菜是真会出事。
    """
    # 把所有目标库里的常见食材全列进过敏源
    allergies = ["牛奶", "鸡蛋", "豆浆", "燕麦", "面包", "红薯", "米饭", "杂粮", "荞麦", "藜麦",
                 "鱼", "虾", "鸡", "牛", "豆腐", "菠菜", "西兰花", "青菜", "南瓜", "小米", "核桃", "坚果"]
    tasks = await meal_plan.generate_meals(2, date(2026, 12, 1), allergies=allergies, llm=None)

    joined = " ".join(f"{t['title']} {t['description']}" for t in tasks)
    for allergen in allergies:
        assert allergen not in joined, f"{allergen} 不该出现在应急菜单里"


@pytest.mark.asyncio
async def test_fallback_marks_generated_by():
    """应急菜单要带来源标记，前端据此提示「这是应急菜单」。

    不标记的话，应急菜单和模型菜单长得一样，用户无从分辨为什么菜单一直不变。
    """
    tasks = await meal_plan.generate_meals(1, date(2026, 12, 1), allergies=[], llm=None)
    assert tasks
    assert all(task["generated_by"] == "fallback" for task in tasks)


@pytest.mark.asyncio
async def test_fallback_meals_have_taste_tags():
    """兜底菜也要有口味标签，卡片上不能有一片空白。"""
    tasks = await meal_plan.generate_meals(1, date(2026, 12, 1), allergies=[], llm=None)
    assert all(task.get("taste") in meal_plan.taste_memory.TASTE_TAGS for task in tasks)


class SequenceLLM(FakeLLM):
    """按顺序返回不同响应的桩，用于测重试。"""

    def __init__(self, payloads, ready=True):
        super().__init__(payloads[0] if payloads else None, ready)
        self.payloads = payloads
        self.prompts: list[str] = []

    async def try_complete(self, system, user, temperature=0.3, agent=None):
        self.calls += 1
        self.prompts.append(user)
        index = min(self.calls - 1, len(self.payloads) - 1)
        return self.payloads[index]


ALL_BLAND_PAYLOAD = (
    '{"days":[{"breakfast":{"name":"小米粥","detail":"一碗","taste":"清淡"},'
    '"lunch":{"name":"清蒸鱼","detail":"清蒸","taste":"清淡"},'
    '"dinner":{"name":"蔬菜汤","detail":"清淡","taste":"清淡"}}]}'
)

HAS_SPICY_PAYLOAD = (
    '{"days":[{"breakfast":{"name":"小米粥","detail":"一碗","taste":"清淡"},'
    '"lunch":{"name":"剁椒鱼头","detail":"微辣","taste":"微辣"},'
    '"dinner":{"name":"蔬菜汤","detail":"清淡","taste":"清淡"}}]}'
)


@pytest.mark.asyncio
async def test_spicy_request_is_enforced_by_retry():
    """用户说「加点辣」，模型第一版全是清淡时必须重试。

    只靠提示词里写「必须照做」压不住模型：它经常整版都写清淡。
    不校验的话，用户说加辣和没说一样，就是这次的 bug。
    """
    llm = SequenceLLM([ALL_BLAND_PAYLOAD, HAS_SPICY_PAYLOAD])
    tasks = await meal_plan.generate_meals(
        1, date(2026, 12, 1), allergies=[], llm=llm, preference="我想加点辣"
    )
    # 重试了一次
    assert llm.calls == 2
    # 第二版的提示词要明确指出上一版没有辣菜
    assert "完全没有带" in llm.prompts[1]
    # 最终结果里应该有辣菜
    assert any(task["taste"] in ("微辣", "中辣", "重辣") for task in tasks)


@pytest.mark.asyncio
async def test_spicy_request_passes_first_attempt_when_satisfied():
    """第一版就满足要求时不该多调一次，白白增加延迟与成本。"""
    llm = SequenceLLM([HAS_SPICY_PAYLOAD])
    tasks = await meal_plan.generate_meals(
        1, date(2026, 12, 1), allergies=[], llm=llm, preference="加点辣"
    )
    assert llm.calls == 1
    assert any(task["taste"] == "微辣" for task in tasks)


@pytest.mark.asyncio
async def test_no_spice_request_does_not_retry():
    """用户没提辣度时不该进入校验分支。"""
    llm = SequenceLLM([ALL_BLAND_PAYLOAD])
    await meal_plan.generate_meals(1, date(2026, 12, 1), allergies=[], llm=llm)
    assert llm.calls == 1


@pytest.mark.asyncio
async def test_preference_reaches_prompt():
    """用户的原话必须出现在提示词里。

    早先 generate_meals 连 preference 参数都没有，这句话从没到过模型面前。
    """
    llm = CapturingLLM(HAS_SPICY_PAYLOAD)
    await meal_plan.generate_meals(
        1, date(2026, 12, 1), allergies=[], llm=llm, preference="我想吃点辣的，别太油"
    )
    prompt = llm.prompts[0]
    assert "我想吃点辣的，别太油" in prompt
    assert "必须照做" in prompt


@pytest.mark.asyncio
async def test_taste_profile_reaches_prompt():
    """长期口味档案要进提示词，并且是归纳后的可执行指令。"""
    llm = CapturingLLM(HAS_SPICY_PAYLOAD)
    await meal_plan.generate_meals(
        1,
        date(2026, 12, 1),
        allergies=[],
        llm=llm,
        taste_profile={
            "salty_styles": ["红烧"],
            "loved_dishes": {"红烧肉": 2},
            "banned_dishes": ["香菜拌牛肉"],
        },
    )
    prompt = llm.prompts[0]
    assert "红烧" in prompt and "少放盐" in prompt
    assert "红烧肉" in prompt
    assert "香菜拌牛肉" in prompt


@pytest.mark.asyncio
async def test_new_dish_quota_in_prompt():
    """新菜配额要写进提示词，否则模型只会排用户吃惯的那几道。"""
    llm = CapturingLLM(VALID_PAYLOAD)
    await meal_plan.generate_meals(7, date(2026, 12, 1), allergies=[], llm=llm, new_dish_ratio=0.5)
    prompt = llm.prompts[0]
    # 7 天 × 3 顿 = 21 顿，一半约 10 顿
    assert "约 10 顿" in prompt
    assert "新花样" in prompt


@pytest.mark.asyncio
async def test_long_duration_tiles_seven_day_llm_cycle():
    """超过 14 天的长期计划只向模型请求 7 天核心菜谱再平铺至全周期，避免超时与截断。"""
    seven_day_json = json.dumps(
        {
            "days": [
                {
                    "breakfast": {"name": f"早餐{i}", "detail": "均衡搭配", "taste": "清淡"},
                    "lunch": {"name": f"午餐{i}", "detail": "杂粮配蔬菜", "taste": "咸鲜"},
                    "dinner": {"name": f"晚餐{i}", "detail": "清淡少油", "taste": "清淡"},
                }
                for i in range(1, 8)
            ]
        },
        ensure_ascii=False,
    )
    llm = CapturingLLM(seven_day_json)
    start = date(2026, 12, 1)
    tasks = await meal_plan.generate_meals(90, start, allergies=[], llm=llm)
    assert len(tasks) == 90 * 3
    assert "天数：7 天" in llm.prompts[0]
    dates = sorted({item["scheduled_date"] for item in tasks})
    assert len(dates) == 90
    assert dates[0] == start
    assert dates[-1] == start + timedelta(days=89)
