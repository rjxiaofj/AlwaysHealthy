from datetime import date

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
