"""三餐菜谱生成。

用户要的是「今天吃什么、明天吃什么」的具体三餐，而不是笼统的「注意饮食」。
优先让模型按天给出早/中/晚的具体菜名与搭配，并排除过敏源；模型不可用或返回不合规时
回落到内置的均衡菜谱轮换，保证任何环境下都有可执行的三餐。

菜谱只作饮食建议，不写剂量与疗效；安全护栏在 plan_validator 里另有兜底。
"""

import json
from datetime import date, timedelta
from typing import Any

from app.core.logging import get_logger

log = get_logger(__name__)

MEAL_SLOTS: tuple[tuple[str, str, int], ...] = (
    # (槽位, 默认时间, 预计分钟)
    ("早餐", "07:30", 20),
    ("午餐", "12:00", 30),
    ("晚餐", "18:30", 30),
)

# 兜底菜谱库：每项是 (菜名, 搭配说明)。按天轮换，命中过敏源关键词的会被跳过。
_FALLBACK = {
    "早餐": [
        ("燕麦牛奶配水煮蛋", "燕麦 50g 用热牛奶冲泡，配水煮蛋一个，加一小把坚果"),
        ("全麦面包配豆浆", "两片全麦面包，一杯无糖豆浆，配一个鸡蛋"),
        ("小米粥配凉拌菜", "小米粥一碗，凉拌黄瓜或木耳，配一个白煮蛋"),
        ("蒸红薯配牛奶", "一个中等红薯蒸熟，一杯牛奶，配几颗圣女果"),
    ],
    "午餐": [
        ("杂粮饭配清蒸鱼", "半碗杂粮饭，清蒸鱼一份，炒时蔬一份"),
        ("米饭配番茄炒蛋和青菜", "一小碗米饭，番茄炒蛋，清炒绿叶菜"),
        ("荞麦面配鸡胸肉", "一碗荞麦面，水煮鸡胸肉，焯西兰花"),
        ("杂粮饭配豆腐和青菜", "半碗杂粮饭，家常豆腐，清炒菜心"),
    ],
    "晚餐": [
        ("小米粥配蒸南瓜和青菜", "小米粥一碗，蒸南瓜，清炒时蔬，分量偏少"),
        ("杂粮饭配清炒虾仁", "小半碗杂粮饭，清炒虾仁，凉拌菠菜"),
        ("蔬菜汤配鸡蛋", "一碗蔬菜汤，一个水煮蛋，少量主食"),
        ("藜麦饭配香菇青菜", "小半碗藜麦饭，香菇炒青菜，清淡少油"),
    ],
}

_MEAL_CATEGORY = "meal"

# 维度对应的检索口径。直接拿维度名去查会召回「危险因素」「运动指导」这类段落，
# 要的是这三餐怎么配，所以带上具体食材与量的限定词。实测这两组词能把
# 「每日食盐 5 克」「蔬菜 500 克」「主食定量优先全谷物」这类可直接落到菜谱的句子顶上来
DIMENSION_QUERY = {
    "cardiovascular": "高血压 每日食盐 烹调油 蔬菜 搭配",
    "metabolic": "糖尿病 主食 全谷物 蔬菜 蛋白质 搭配",
    "sleep": "晚餐 睡眠 咖啡因 进食时间 搭配",
    "mental": "情绪 压力 规律进餐 饮食 搭配",
    "lifestyle": "成人平衡膳食 一日三餐 谷类 蔬菜 搭配",
}

DIMENSION_LABEL = {
    "cardiovascular": "心血管",
    "metabolic": "代谢",
    "sleep": "睡眠",
    "mental": "心理",
    "lifestyle": "生活方式",
}


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split())


def _allergy_blocked(text: str, allergies: list[str]) -> bool:
    haystack = text.lower()
    for allergen in allergies:
        token = _clean(allergen).lower()
        if token and token in haystack:
            return True
    return False


def _fallback_day(day_index: int, current: date, allergies: list[str]) -> list[dict[str, Any]]:
    """按天轮换内置菜谱，跳过命中过敏源的搭配。"""
    tasks = []
    for slot, time_str, minutes in MEAL_SLOTS:
        options = _FALLBACK[slot]
        # 从当天索引开始往后找一个不过敏的搭配
        chosen = None
        for offset in range(len(options)):
            name, detail = options[(day_index + offset) % len(options)]
            if not _allergy_blocked(f"{name} {detail}", allergies):
                chosen = (name, detail)
                break
        if chosen is None:
            chosen = options[day_index % len(options)]
        name, detail = chosen
        tasks.append(
            {
                "title": f"{slot} · {name}",
                "category": _MEAL_CATEGORY,
                "description": detail,
                "scheduled_date": current,
                "scheduled_time": time_str,
                "frequency": "daily",
                "duration_minutes": minutes,
                "completion_criteria": f"按这份搭配吃{slot}，别额外加含糖饮料",
                "checkin_type": "boolean",
            }
        )
    return tasks


def _fallback_meals(days: int, start: date, allergies: list[str]) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for index in range(days):
        tasks.extend(_fallback_day(index, start + timedelta(days=index), allergies))
    return tasks


_SYSTEM_PROMPT = (
    "你是一名注册营养师，为一位用户制定逐日的家常三餐。要求：\n"
    "1. 只输出 JSON，不要解释。格式为 {\"days\":[{\"breakfast\":{\"name\":\"\",\"detail\":\"\"},\"lunch\":{...},\"dinner\":{...}}]}，"
    "数组长度必须等于给定天数，顺序对应第 1 天到最后一天。\n"
    "2. name 是具体菜名，detail 是简明搭配与做法（一句话，含大致分量），不要出现剂量、疗效、药名。\n"
    "3. 严格排除用户过敏源，任何含过敏源的菜都不能出现。\n"
    "4. 清淡、少油少盐、荤素搭配，适合中国家庭日常操作。\n"
    "5. 不写「建议就医」「遵医嘱」这类话，那不是菜谱内容。\n"
    "6. 如果给出了膳食依据，菜品的搭配方向必须与依据一致（例如限盐、控制精制碳水、增加膳食纤维），"
    "但不要把依据原文抄进 detail，要说人话。"
)


def _evidence_lines(evidence: list[dict[str, Any]]) -> str:
    """把检索到的膳食依据压成几行提示词。

    只取能直接落到菜谱的句子：含数量、含具体食材、讲搭配或进餐方式。
    「不能替代药物」「咨询医生」这类安全性表述对生成菜名没有帮助，
    整段灌进去只会把「逐日菜谱」这件事从提示词里挤掉。

    每条依据挑一句，且方向不重复：三条都写「每天食盐 5 克」，模型只会照着写三遍限盐，
    主食和蛋白质怎么配反而没人说。
    """
    lines = []
    used_topics: set[str] = set()
    for item in evidence[:3]:
        title = _clean(item.get("title"))
        content = _clean(item.get("content"))
        if not content:
            continue
        sentences = [part.strip() for part in content.replace("；", "。").split("。") if part.strip()]
        picked = None
        for sentence in sentences:
            if not _is_dietary(sentence):
                continue
            topic = _topic_of(sentence)
            if topic in used_topics:
                continue
            used_topics.add(topic)
            picked = sentence
            break
        if picked is None:
            # 这条依据里没有新方向的句子，跳过，别拿重复的凑数
            continue
        lines.append(f"- 《{title}》{picked[:180]}")
    return "\n".join(lines)


def _topic_of(sentence: str) -> str:
    """把一句依据归到一个方向，用来去重。"""
    if any(word in sentence for word in ("盐", "钠", "调味品")):
        return "salt"
    if any(word in sentence for word in ("油", "脂肪", "胆固醇", "反式")):
        return "fat"
    if any(word in sentence for word in ("全谷物", "杂豆", "主食", "米面", "薯")):
        return "staple"
    if any(word in sentence for word in ("蔬菜", "水果")):
        return "produce"
    if any(word in sentence for word in ("蛋白质", "鱼", "禽", "蛋", "奶", "豆制品", "瘦肉")):
        return "protein"
    if any(word in sentence for word in ("膳食纤维",)):
        return "fiber"
    if any(word in sentence for word in ("进餐", "定时", "定量", "顺序")):
        return "habit"
    return "other"


def _is_dietary(sentence: str) -> bool:
    """判断一句依据能不能用来配菜。

    命中具体数量（克、毫升、份、两）或餐次相关的词就算有用；
    纯安全性表述（药物、就医、咨询医生）不算——那属于评估链路该说的话。
    """
    if any(word in sentence for word in ("不能替代", "咨询医生", "遵医嘱", "用药", "停药")):
        return False
    amount = any(unit in sentence for unit in ("克", "毫升", "份", "两", "碗", "%"))
    meal = any(word in sentence for word in ("主食", "蔬菜", "水果", "蛋白质", "膳食纤维", "食盐", "盐", "油", "鱼", "肉", "豆", "奶", "蛋", "谷", "进餐", "搭配"))
    return amount and meal


async def retrieve_evidence(
    retriever,
    dimensions: list[str],
    allergies: list[str],
    top_k: int = 3,
) -> list[dict[str, Any]]:
    """按健康维度检索膳食依据。

    每个维度查一次，同一份资料只留一条，避免三档取回同一段。
    检索失败一律返回空列表：没有依据时照常生成菜谱，不能因为检索挂了就不做饭。
    """
    if retriever is None:
        return []
    queries: list[tuple[str, str | None]] = []
    for dimension in dimensions or []:
        queries.append((DIMENSION_QUERY.get(dimension, f"{DIMENSION_LABEL.get(dimension, dimension)} 饮食安排"), dimension))
    if not queries:
        queries.append(("成人平衡膳食 一日三餐 搭配", None))
    if allergies:
        queries.append((f"{'、'.join(allergies)} 过敏 饮食禁忌", None))

    seen: set[str] = set()
    evidence: list[dict[str, Any]] = []
    for query, dimension in queries:
        try:
            hits = await retriever.search(query, dimension=dimension, top_k=top_k)
        except Exception as exc:  # 检索通道挂了不该挡住菜谱生成
            log.warning("meal evidence retrieve failed query=%s err=%s", query, exc)
            continue
        for item in hits:
            key = getattr(item, "chunk_id", "") or f"{getattr(item, 'source_id', '')}:{_clean(getattr(item, 'content', ''))[:40]}"
            if key in seen:
                continue
            seen.add(key)
            evidence.append(
                {
                    "title": getattr(item, "title", ""),
                    "content": getattr(item, "content", ""),
                    "source_id": getattr(item, "source_id", ""),
                }
            )
            if len(evidence) >= 4:
                return evidence
    return evidence


def _dimension_text(dimensions: list[str]) -> str:
    """把维度 key 翻成中文再给模型。

    直接传 cardiovascular / metabolic 这类键时，模型偶尔会在 detail 里冒出英文，
    也会因为看不懂而跑偏。翻译一次成本极低。
    """
    labels = [DIMENSION_LABEL.get(item, item) for item in dimensions if item]
    return "、".join(labels) if labels else "一般健康管理"


def _user_prompt(days: int, allergies: list[str], dimensions: list[str], evidence: list[dict[str, Any]] | None = None) -> str:
    allergy_text = "、".join(allergies) if allergies else "无"
    dim_text = _dimension_text(dimensions)
    parts = [
        f"天数：{days} 天。",
        f"过敏源（必须完全避开，含这些食材的菜一律不要）：{allergy_text}。",
        f"需要兼顾的健康方向：{dim_text}。",
    ]
    block = _evidence_lines(evidence or [])
    if block:
        parts.append(f"膳食依据（菜品方向要与之一致）：\n{block}")
    parts.append(f"请生成连续 {days} 天的早餐、午餐、晚餐。")
    return "\n".join(parts)


def _parse_llm_day(raw: str, day: date, allergies: list[str]) -> list[dict[str, Any]] | None:
    """解析模型返回的单日 JSON。任何不合规都返回 None 让调用方回落。"""
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        begin, end = text.find("{"), text.rfind("}")
        if begin == -1 or end == -1 or end <= begin:
            return None
        try:
            parsed = json.loads(text[begin : end + 1])
        except json.JSONDecodeError:
            return None
    entry = parsed if isinstance(parsed, dict) else None
    if not entry:
        return None
    tasks: list[dict[str, Any]] = []
    for slot, time_str, minutes in MEAL_SLOTS:
        key = {"早餐": "breakfast", "午餐": "lunch", "晚餐": "dinner"}[slot]
        meal = entry.get(key)
        if not isinstance(meal, dict):
            return None
        name = _clean(meal.get("name"))
        detail = _clean(meal.get("detail"))
        if not name:
            return None
        if _allergy_blocked(f"{name} {detail}", allergies):
            log.warning("meal plan violated allergy filter, fallback. name=%s", name)
            return None
        tasks.append(
            {
                "title": f"{slot} · {name}",
                "category": _MEAL_CATEGORY,
                "description": detail,
                "scheduled_date": day,
                "scheduled_time": time_str,
                "frequency": "daily",
                "duration_minutes": minutes,
                "completion_criteria": f"按这份搭配吃{slot}，别额外加含糖饮料",
                "checkin_type": "boolean",
            }
        )
    return tasks


def _parse_llm_days(raw: str, days: int, start: date, allergies: list[str]) -> list[dict[str, Any]] | None:
    """解析模型返回的 JSON。任何不合规都返回 None 让调用方回落，不半信半疑地采用。"""
    text = (raw or "").strip()
    if not text:
        return None
    # 容忍 ```json 包裹
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        # 退一步：截取第一个 { 到最后一个 }
        begin, end = text.find("{"), text.rfind("}")
        if begin == -1 or end == -1 or end <= begin:
            return None
        try:
            parsed = json.loads(text[begin : end + 1])
        except json.JSONDecodeError:
            return None
    day_list = parsed.get("days") if isinstance(parsed, dict) else None
    if not isinstance(day_list, list) or len(day_list) < days:
        return None

    tasks: list[dict[str, Any]] = []
    for index in range(days):
        entry = day_list[index]
        if not isinstance(entry, dict):
            return None
        current = start + timedelta(days=index)
        for slot, time_str, minutes in MEAL_SLOTS:
            key = {"早餐": "breakfast", "午餐": "lunch", "晚餐": "dinner"}[slot]
            meal = entry.get(key)
            if not isinstance(meal, dict):
                return None
            name = _clean(meal.get("name"))
            detail = _clean(meal.get("detail"))
            if not name:
                return None
            if _allergy_blocked(f"{name} {detail}", allergies):
                # 模型没守住过敏源，宁可回落也不用可疑菜谱
                log.warning("meal plan violated allergy filter, fallback. name=%s", name)
                return None
            tasks.append(
                {
                    "title": f"{slot} · {name}",
                    "category": _MEAL_CATEGORY,
                    "description": detail,
                    "scheduled_date": current,
                    "scheduled_time": time_str,
                    "frequency": "daily",
                    "duration_minutes": minutes,
                    "completion_criteria": f"按这份搭配吃{slot}，别额外加含糖饮料",
                    "checkin_type": "boolean",
                }
            )
    return tasks


async def generate_meals(
    days: int,
    start: date,
    allergies: list[str] | None = None,
    dimensions: list[str] | None = None,
    llm=None,
    agent: str = "plan",
    retriever=None,
) -> list[dict[str, Any]]:
    """生成逐日三餐任务。优先用模型，失败或不合规时回落到内置轮换。

    retriever 传进来时先查知识库，把膳食依据一起交给模型。早先只传 llm，
    菜谱全靠模型自己编，和知识库里的限盐、控碳水这些结论完全脱钩——
    用户看到的「低盐」只是模型的通用说法，不是我们那份指南里的要求。
    """
    days = max(1, int(days))
    allergy_list = [item for item in (allergies or []) if item]
    dimension_list = [item for item in (dimensions or []) if item]

    if llm is not None and getattr(llm, "ready", False):
        evidence = await retrieve_evidence(retriever, dimension_list, allergy_list)
        raw = await llm.try_complete(
            _SYSTEM_PROMPT,
            _user_prompt(days, allergy_list, dimension_list, evidence),
            temperature=0.4,
            agent=agent,
        )
        if raw:
            parsed = _parse_llm_days(raw, days, start, allergy_list)
            if parsed:
                log.info("meal plan generated by llm days=%s evidence=%s", days, len(evidence))
                return parsed
            # 把原文长度记下来：模型输出被 max_tokens 截断时只是 JSON 不完整，
            # 只看「unusable」查不出是被截断还是天数不够
            log.warning(
                "meal plan llm output unusable days=%s raw_len=%s evidence=%s",
                days,
                len(raw),
                len(evidence),
            )

    return _fallback_meals(days, start, allergy_list)


_SINGLE_DAY_SYSTEM_PROMPT = (
    "你是一名注册营养师，为一位用户制定某一天的家常三餐。要求：\n"
    "1. 只输出 JSON，不要解释。格式为 {\"breakfast\":{\"name\":\"\",\"detail\":\"\"},\"lunch\":{...},\"dinner\":{...}}。\n"
    "2. name 是具体菜名，detail 是简明搭配与做法（一句话，含大致分量），不要出现剂量、疗效、药名。\n"
    "3. 严格排除用户过敏源，任何含过敏源的菜都不能出现。\n"
    "4. 按用户当天的口味要求安排，用户明确要的口味必须体现出来；没有口味要求时才按清淡、少油少盐安排。\n"
    "5. 荤素搭配，适合中国家庭日常操作。"
)


def _single_day_prompt(
    day: date,
    allergies: list[str],
    dimensions: list[str],
    preference: str = "",
    evidence: list[dict[str, Any]] | None = None,
) -> str:
    allergy_text = "、".join(allergies) if allergies else "无"
    dim_text = _dimension_text(dimensions)
    lines = [
        f"日期：{day.isoformat()}。",
        f"过敏源（必须完全避开，含这些食材的菜一律不要）：{allergy_text}。",
        f"需要兼顾的健康方向：{dim_text}。",
    ]
    block = _evidence_lines(evidence or [])
    if block:
        lines.append(f"膳食依据（菜品方向要与之一致）：\n{block}")
    # 用户当天的口味要求优先于通用清淡原则：他说想吃辣就得有辣，
    # 否则改完三餐和没改一样，等于没听
    if preference.strip():
        lines.append(f"用户对这天三餐的要求（必须照做）：{preference.strip()}。")
    lines.append("请只生成这一天的早餐、午餐、晚餐。")
    return "\n".join(lines)


async def generate_meals_for_day(
    day: date,
    allergies: list[str] | None = None,
    dimensions: list[str] | None = None,
    preference: str = "",
    llm=None,
    agent: str = "plan",
    retriever=None,
) -> list[dict[str, Any]]:
    """重新生成某一天的三餐。优先用模型，失败或不合规时回落到内置轮换。

    preference 是用户在「改这天的饮食」里写的那句话，必须带进提示词；
    早先这个参数根本不存在，note 收进来就被丢掉了，用户说想吃辣也没用。
    """
    allergy_list = [item for item in (allergies or []) if item]
    dimension_list = [item for item in (dimensions or []) if item]
    wanted = (preference or "").strip()

    if llm is not None and getattr(llm, "ready", False):
        evidence = await retrieve_evidence(retriever, dimension_list, allergy_list)
        raw = await llm.try_complete(
            _SINGLE_DAY_SYSTEM_PROMPT,
            _single_day_prompt(day, allergy_list, dimension_list, wanted, evidence),
            temperature=0.4,
            agent=agent,
        )
        if raw:
            parsed = _parse_llm_day(raw, day, allergy_list)
            if parsed:
                log.info("meal plan generated by llm day=%s evidence=%s", day, len(evidence))
                return parsed
            log.warning("meal plan llm single day unusable, fallback to rotation")

    return _fallback_day(day.toordinal(), day, allergy_list)
