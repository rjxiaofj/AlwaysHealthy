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


_SEX_LABELS = {"male": "男", "female": "女"}


def _format_number(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.1f}".rstrip("0").rstrip(".")
    return str(value)


def profile_summary(profile: dict[str, Any] | None) -> str:
    """把用户档案压成一段话给模型。没传就返回空串，不编造默认值。"""
    if not profile:
        return ""
    parts: list[str] = []
    if profile.get("age") is not None:
        parts.append(f"年龄 {profile['age']} 岁")
    sex = profile.get("sex")
    if sex:
        parts.append(f"性别 {_SEX_LABELS.get(str(sex), str(sex))}")
    if profile.get("height_cm") is not None:
        parts.append(f"身高 {_format_number(profile['height_cm'])} cm")
    if profile.get("weight_kg") is not None:
        parts.append(f"体重 {_format_number(profile['weight_kg'])} kg")
    if profile.get("waist_cm") is not None:
        parts.append(f"腰围 {_format_number(profile['waist_cm'])} cm")
    if profile.get("bmi") is not None:
        parts.append(f"BMI {_format_number(profile['bmi'])}")
    if profile.get("sleep_hours") is not None:
        parts.append(f"睡眠 {_format_number(profile['sleep_hours'])} 小时")
    if profile.get("exercise_days") is not None:
        parts.append(f"每周运动 {profile['exercise_days']} 天")
    if profile.get("sedentary_hours") is not None:
        parts.append(f"久坐 {_format_number(profile['sedentary_hours'])} 小时")
    if profile.get("cvd_history"):
        parts.append("有心脑血管既往史")
    if profile.get("cvd_family_history"):
        parts.append("有心血管家族史")
    return "，".join(parts)


_SYSTEM_PROMPT = (
    "你是一名注册营养师，为一位用户制定逐日的家常三餐。要求：\n"
    "1. 只输出 JSON，不要解释。格式为 {\"days\":[{\"breakfast\":{\"name\":\"\",\"detail\":\"\"},\"lunch\":{...},\"dinner\":{...}}]}，"
    "数组长度必须等于给定天数，顺序对应第 1 天到最后一天。\n"
    "2. name 是具体菜名，detail 是简明搭配与做法（一句话，含大致分量），不要出现剂量、疗效、药名。\n"
    "3. 严格排除用户过敏源，任何含过敏源的菜都不能出现。\n"
    "4. 清淡、少油少盐、荤素搭配，适合中国家庭日常操作。\n"
    "5. 不写「建议就医」「遵医嘱」这类话，那不是菜谱内容。\n"
    "6. 结合用户的年龄、性别、体重与计划目标调整食材和大致分量：增肌目标适当提高优质蛋白与主食，"
    "减脂目标控制精制糖和烹调油，高血压方向少盐少腌制；只写食物搭配，不写剂量、药名、疗效。"
)


def _user_prompt(
    days: int,
    allergies: list[str],
    dimensions: list[str],
    profile: dict[str, Any] | None = None,
    goal: str | None = None,
    user_request: str | None = None,
) -> str:
    allergy_text = "、".join(allergies) if allergies else "无"
    dim_text = "、".join(dimensions) if dimensions else "一般健康管理"
    lines = [
        f"天数：{days} 天。",
        f"过敏源（必须完全避开，含这些食材的菜一律不要）：{allergy_text}。",
        f"需要兼顾的健康方向：{dim_text}。",
    ]
    profile_text = profile_summary(profile)
    if profile_text:
        lines.append(f"用户基本情况：{profile_text}。")
    if goal and str(goal).strip():
        lines.append(f"计划目标：{str(goal).strip()}。")
    if user_request and str(user_request).strip():
        lines.append(f"用户原话与诉求（在不违反过敏与安全前提下尽量满足）：{str(user_request).strip()}。")
    lines.append(f"请结合用户基本情况与计划目标，生成连续 {days} 天的早餐、午餐、晚餐。")
    return "\n".join(lines)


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
    profile: dict[str, Any] | None = None,
    goal: str | None = None,
    user_request: str | None = None,
) -> list[dict[str, Any]]:
    """生成逐日三餐任务。优先用模型，失败或不合规时回落到内置轮换。

    profile / goal / user_request 会写进提示词，让菜谱跟着用户情况和目标走，
    不再所有人一份固定轮换。模型不可用、返回空、不合规或命中过敏源都显式记日志再回落。
    """
    days = max(1, int(days))
    allergy_list = [item for item in (allergies or []) if item]
    dimension_list = [item for item in (dimensions or []) if item]

    if llm is None or not getattr(llm, "ready", False):
        log.info("meal plan fallback to rotation: llm unavailable days=%s", days)
        return _fallback_meals(days, start, allergy_list)

    raw = await llm.try_complete(
        _SYSTEM_PROMPT,
        _user_prompt(days, allergy_list, dimension_list, profile=profile, goal=goal, user_request=user_request),
        temperature=0.4,
        agent=agent,
    )
    if not raw:
        log.warning("meal plan fallback to rotation: llm returned empty days=%s", days)
        return _fallback_meals(days, start, allergy_list)
    parsed = _parse_llm_days(raw, days, start, allergy_list)
    if parsed:
        log.info("meal plan generated by llm days=%s", days)
        return parsed
    log.warning("meal plan fallback to rotation: llm output invalid or violated rules days=%s", days)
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
    profile: dict[str, Any] | None = None,
    goal: str | None = None,
) -> str:
    allergy_text = "、".join(allergies) if allergies else "无"
    dim_text = "、".join(dimensions) if dimensions else "一般健康管理"
    lines = [
        f"日期：{day.isoformat()}。",
        f"过敏源（必须完全避开，含这些食材的菜一律不要）：{allergy_text}。",
        f"需要兼顾的健康方向：{dim_text}。",
    ]
    profile_text = profile_summary(profile)
    if profile_text:
        lines.append(f"用户基本情况：{profile_text}。")
    if goal and str(goal).strip():
        lines.append(f"计划目标：{str(goal).strip()}。")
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
    profile: dict[str, Any] | None = None,
    goal: str | None = None,
) -> list[dict[str, Any]]:
    """重新生成某一天的三餐。优先用模型，失败或不合规时回落到内置轮换。

    preference 是用户在「改这天的饮食」里写的那句话，必须带进提示词；
    早先这个参数根本不存在，note 收进来就被丢掉了，用户说想吃辣也没用。
    """
    allergy_list = [item for item in (allergies or []) if item]
    dimension_list = [item for item in (dimensions or []) if item]
    wanted = (preference or "").strip()

    if llm is None or not getattr(llm, "ready", False):
        log.info("meal plan single day fallback to rotation: llm unavailable day=%s", day)
        return _fallback_day(day.toordinal(), day, allergy_list)

    raw = await llm.try_complete(
        _SINGLE_DAY_SYSTEM_PROMPT,
        _single_day_prompt(day, allergy_list, dimension_list, wanted, profile=profile, goal=goal),
        temperature=0.4,
        agent=agent,
    )
    if not raw:
        log.warning("meal plan single day fallback to rotation: llm returned empty day=%s", day)
        return _fallback_day(day.toordinal(), day, allergy_list)
    parsed = _parse_llm_day(raw, day, allergy_list)
    if parsed:
        log.info("meal plan generated by llm day=%s", day)
        return parsed
    log.warning("meal plan single day fallback to rotation: llm output invalid or violated rules day=%s", day)
    return _fallback_day(day.toordinal(), day, allergy_list)
