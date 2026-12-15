import copy
import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from app.agents.meal_plan import profile_summary
from app.core.logging import get_logger
from app.core.timeutil import business_today
from app.tools.plan_validator import FORBIDDEN

log = get_logger(__name__)

TASK_TEMPLATES: dict[str, list[dict[str, Any]]] = {
    "cardiovascular": [
        {
            "title": "测量并记录血压",
            "category": "monitoring",
            "description": "静坐五分钟后测量，连续测两次取平均值",
            "scheduled_time": "08:00",
            "frequency": "daily",
            "duration_minutes": 5,
            "completion_criteria": "记录收缩压与舒张压两个数值",
            "checkin_type": "value",
        }
    ],
    "metabolic": [
        {
            "title": "记录三餐与含糖饮料",
            "category": "diet",
            "description": "只记录，不刻意节食，用于找出可调整的一餐",
            "scheduled_time": "20:30",
            "frequency": "daily",
            "duration_minutes": 5,
            "completion_criteria": "写出三餐主要内容与饮料份数",
            "checkin_type": "text",
        },
        {
            "title": "晨起称重",
            "category": "monitoring",
            "description": "排空后空腹，同一台秤",
            "scheduled_time": "07:00",
            "frequency": "every_other_day",
            "duration_minutes": 2,
            "completion_criteria": "记录体重数值",
            "checkin_type": "value",
        },
    ],
    "sleep": [
        {
            "title": "固定起床时间",
            "category": "sleep",
            "description": "比入睡时间更容易执行，先固定起床时间",
            "scheduled_time": "07:00",
            "frequency": "daily",
            "duration_minutes": 1,
            "completion_criteria": "起床时间与目标相差不超过三十分钟",
            "checkin_type": "boolean",
        },
        {
            "title": "睡前减少屏幕使用",
            "category": "sleep",
            "description": "睡前一小时停止刷手机与短视频",
            "scheduled_time": "22:00",
            "frequency": "daily",
            "duration_minutes": 60,
            "completion_criteria": "睡前最后一小时没有使用手机",
            "checkin_type": "boolean",
        },
    ],
    "mental": [
        {
            "title": "十分钟放松练习",
            "category": "mental",
            "description": "腹式呼吸或渐进式肌肉放松，选一种固定做",
            "scheduled_time": "21:00",
            "frequency": "daily",
            "duration_minutes": 10,
            "completion_criteria": "完成一次十分钟练习并记录主观紧张程度",
            "checkin_type": "boolean",
        },
        {
            "title": "记录情绪与压力来源",
            "category": "mental",
            "description": "写下当天最明显的一次情绪波动与触发事件",
            "scheduled_time": "21:30",
            "frequency": "daily",
            "duration_minutes": 5,
            "completion_criteria": "写下一件具体事件，不写笼统感受",
            "checkin_type": "text",
        },
    ],
    "lifestyle": [
        {
            "title": "快走二十分钟",
            "category": "exercise",
            "description": "能说话但略喘的强度，不追求配速",
            "scheduled_time": "19:00",
            "frequency": "every_other_day",
            "duration_minutes": 20,
            "completion_criteria": "连续快走不少于二十分钟",
            "checkin_type": "boolean",
        },
        {
            "title": "每餐增加一份蔬菜",
            "category": "diet",
            "description": "优先深色蔬菜，不额外增加烹调油",
            "scheduled_time": "12:00",
            "frequency": "daily",
            "duration_minutes": 1,
            "completion_criteria": "三餐中至少两餐有蔬菜",
            "checkin_type": "boolean",
        },
    ],
}


def _should_schedule(frequency: str, index: int) -> bool:
    if frequency == "daily":
        return True
    if frequency == "every_other_day":
        return index % 2 == 0
    if frequency == "weekly":
        return index % 7 == 0
    return False


# 只有明确带数字的表述才改任务量。「少一点」「太累」这类没有数字的说法保留原结构，
# 交给用户在待确认版本里逐条删，避免模型把模糊诉求猜成具体数字
_CN_DIGITS = {"一": 1, "两": 2, "二": 2, "三": 3}
_DAILY_LIMIT_PATTERNS = (
    re.compile(
        r"(?:每天|每日|一天|1天)\s*(?:最多|只|就|要)?\s*(?:安排|做|完成|保留)?\s*"
        r"([1-3一二两三])\s*(?:项|个|件)"
    ),
    re.compile(
        r"(?:任务|任务量|工作量).*?(?:减|降|少|控制|限制)(?:到|成|为|至)?\s*"
        r"(?:每天|每日)?\s*([1-3一二两三])\s*(?:项|个|件)"
    ),
    re.compile(r"(?:减|降|少)(?:到|成|为|至)?\s*(?:每天|每日)?\s*([1-3一二两三])\s*(?:项|个|件)"),
)


def daily_task_limit(feedback: str | None) -> int | None:
    """从修改意见里解析每日任务上限，解析不到返回 None。

    返回 1 到 3 之间的整数；超出这个范围的说法（「每天五项」）不接受，
    上限已经写死在模板里，每天最多三项。
    """
    text = (feedback or "").strip()
    if not text:
        return None
    for pattern in _DAILY_LIMIT_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        token = match.group(1)
        value = _CN_DIGITS.get(token) or (int(token) if token.isdigit() else None)
        if value and 1 <= value <= 3:
            return value
    return None


def build(
    recommendations: list[dict[str, Any]],
    duration_days: int,
    start_date: date | None = None,
    goal: str | None = None,
    change_reason: str = "首次生成",
    max_daily_tasks: int | None = None,
    meal_tasks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    start = start_date or business_today()
    end = start + timedelta(days=duration_days - 1)

    dimensions: list[str] = []
    for item in recommendations:
        dimension = item["dimension"]
        if dimension in TASK_TEMPLATES and dimension not in dimensions:
            dimensions.append(dimension)

    # 每天最多三项，先保证能执行再谈覆盖度；用户明确要求更少时按反馈收紧
    limit = max_daily_tasks if max_daily_tasks and 1 <= max_daily_tasks <= 3 else 3
    templates: list[dict[str, Any]] = []
    for dimension in dimensions:
        for template in TASK_TEMPLATES[dimension]:
            if len(templates) >= limit:
                break
            templates.append({**template, "dimension": dimension})

    tasks = []
    for index in range(duration_days):
        current = start + timedelta(days=index)
        for template in templates:
            if not _should_schedule(template["frequency"], index):
                continue
            tasks.append(
                {
                    "title": template["title"],
                    "category": template["category"],
                    "description": template["description"],
                    "scheduled_date": current,
                    "scheduled_time": template["scheduled_time"],
                    "frequency": template["frequency"],
                    "duration_minutes": template["duration_minutes"],
                    "completion_criteria": template["completion_criteria"],
                    "checkin_type": template["checkin_type"],
                }
            )

    # 逐日三餐由 meal_plan 模块生成（已在生成端做过过敏过滤），这里直接并入。
    # 三餐和监测/运动任务分开看：每日饮食上限由 meal_plan 自身控制（固定 3 餐），
    # 不受 max_daily_tasks 影响——用户说「每天少一点」缩的是监测/运动任务，不是一日三餐。
    tasks.extend(_normalize_meal_tasks(meal_tasks, start, end))

    cautions = ["未完成的任务不等于健康变差，先记录原因", "症状加重时停止计划并就医"]
    for item in recommendations:
        for caution in item.get("cautions", []):
            if caution not in cautions:
                cautions.append(caution)

    return {
        "title": f"{duration_days}天健康管理计划",
        "goal": goal or _default_goal(recommendations),
        "duration_days": duration_days,
        "start_date": start,
        "end_date": end,
        "dimensions": dimensions,
        "tasks": tasks,
        "cautions": cautions,
        "basis": [
            {"title": source.get("title"), "version": source.get("version")}
            for item in recommendations
            for source in item.get("evidence_sources", [])
            if source.get("source_id")
        ][:6],
        "change_reason": change_reason,
    }


def _default_goal(recommendations: list[dict[str, Any]]) -> str:
    titles = [item["title"] for item in recommendations if item["priority"] != "low"]
    if not titles:
        return "保持现有作息，完成每日记录"
    return "先做到" + "、".join(titles[:2]) + "，形成可记录的日常"


def _normalize_meal_tasks(
    meal_tasks: list[dict[str, Any]] | None,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    if not meal_tasks:
        return tasks
    for item in meal_tasks:
        if not start <= item["scheduled_date"] <= end:
            continue
        tasks.append(
            {
                "title": item["title"],
                "category": item.get("category", "meal"),
                "description": item.get("description"),
                "scheduled_date": item["scheduled_date"],
                "scheduled_time": item.get("scheduled_time"),
                "frequency": item.get("frequency", "daily"),
                "duration_minutes": item.get("duration_minutes"),
                "completion_criteria": item["completion_criteria"],
                "checkin_type": item.get("checkin_type", "boolean"),
            }
        )
    return tasks


def _clean_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _has_forbidden(*parts: Any) -> bool:
    text = "".join(str(part or "") for part in parts)
    return any(word in text for word in FORBIDDEN)


def _allergy_hit(text: str, allergies: list[str]) -> bool:
    haystack = text.lower()
    for allergen in allergies:
        token = _clean_text(allergen).lower()
        if token and token in haystack:
            return True
    return False


def _load_json_object(raw: str) -> dict[str, Any] | None:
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
    return parsed if isinstance(parsed, dict) else None


_ACTIVITY_CATEGORIES = {"exercise", "monitoring", "diet", "sleep", "mental", "lifestyle"}
_TASK_CATEGORIES = _ACTIVITY_CATEGORIES | {"meal"}
_ALLOWED_FREQUENCIES = {"daily", "every_other_day", "weekly"}
_ALLOWED_CHECKIN_TYPES = {"boolean", "value", "text"}
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

_ACTIVITY_SYSTEM_PROMPT = (
    "你是一名健康管理师，根据用户档案、健康评估建议和计划目标，制定每日可执行的健康管理任务。\n"
    "要求：\n"
    "1. 只输出 JSON，不要解释。格式为 {\"tasks\":[{\"title\":\"\",\"category\":\"exercise|monitoring|diet|sleep|mental|lifestyle\","
    "\"description\":\"\",\"scheduled_time\":\"HH:MM\",\"frequency\":\"daily|every_other_day|weekly\","
    "\"duration_minutes\":10,\"completion_criteria\":\"\",\"checkin_type\":\"boolean|value|text\"}]}。\n"
    "2. 每个任务都是重复执行的模板，不需要写日期；系统会按 frequency 铺到计划周期内。\n"
    "3. 运动类任务结合用户年龄、体重与既往史，量力而行，不写极限强度或高风险动作。\n"
    "4. 不写疾病诊断、处方、药物名称、剂量、停药换药；不得出现「确诊」「处方」「剂量」「毫克」「mg」「停药」「换药」「加量」。\n"
    "5. 任务数量不超过每日上限，优先保留监测、运动和作息类可执行任务。"
)


def _activity_prompt(
    recommendations: list[dict[str, Any]],
    duration_days: int,
    profile: dict[str, Any] | None,
    goal: str | None,
    user_request: str | None,
    max_daily_tasks: int | None,
) -> str:
    lines = [f"计划周期：{duration_days} 天。"]
    profile_text = profile_summary(profile)
    if profile_text:
        lines.append(f"用户基本情况：{profile_text}。")
    if goal and str(goal).strip():
        lines.append(f"计划目标：{str(goal).strip()}。")
    if user_request and str(user_request).strip():
        lines.append(f"用户原话与诉求（在不违反安全前提下尽量满足）：{str(user_request).strip()}。")
    titles = [
        _clean_text(item.get("title") or item.get("dimension"))
        for item in recommendations
        if isinstance(item, dict)
    ]
    titles = [item for item in titles if item]
    if titles:
        lines.append("健康评估关注方向：" + "、".join(titles[:4]) + "。")
    limit = max_daily_tasks if max_daily_tasks and 1 <= max_daily_tasks <= 3 else 3
    lines.append(f"每日任务上限：{limit} 项（不含三餐）。")
    lines.append("请输出任务列表 JSON。")
    return "\n".join(lines)


def _parse_activity_tasks(
    raw: str,
    duration_days: int,
    start: date,
    max_daily_tasks: int | None,
) -> list[dict[str, Any]] | None:
    parsed = _load_json_object(raw)
    items = parsed.get("tasks") if isinstance(parsed, dict) else None
    if not isinstance(items, list) or not items:
        return None
    limit = max_daily_tasks if max_daily_tasks and 1 <= max_daily_tasks <= 3 else 3
    templates: list[dict[str, Any]] = []
    for entry in items:
        if len(templates) >= limit:
            break
        if not isinstance(entry, dict):
            return None
        title = _clean_text(entry.get("title"))
        category = str(entry.get("category") or "").strip()
        description = _clean_text(entry.get("description"))
        scheduled_time = str(entry.get("scheduled_time") or "").strip()
        frequency = str(entry.get("frequency") or "").strip()
        criteria = _clean_text(entry.get("completion_criteria"))
        checkin_type = str(entry.get("checkin_type") or "").strip()
        try:
            minutes = int(entry.get("duration_minutes"))
        except (TypeError, ValueError):
            return None
        if not title or category not in _ACTIVITY_CATEGORIES or not _TIME_RE.match(scheduled_time):
            return None
        if frequency not in _ALLOWED_FREQUENCIES or not criteria or checkin_type not in _ALLOWED_CHECKIN_TYPES:
            return None
        if not 1 <= minutes <= 240 or _has_forbidden(title, description, criteria):
            return None
        templates.append(
            {
                "title": title,
                "category": category,
                "description": description,
                "scheduled_time": scheduled_time,
                "frequency": frequency,
                "duration_minutes": minutes,
                "completion_criteria": criteria,
                "checkin_type": checkin_type,
            }
        )
    if not templates:
        return None
    tasks: list[dict[str, Any]] = []
    for index in range(duration_days):
        current = start + timedelta(days=index)
        for template in templates:
            if not _should_schedule(template["frequency"], index):
                continue
            tasks.append(
                {
                    "title": template["title"],
                    "category": template["category"],
                    "description": template["description"],
                    "scheduled_date": current,
                    "scheduled_time": template["scheduled_time"],
                    "frequency": template["frequency"],
                    "duration_minutes": template["duration_minutes"],
                    "completion_criteria": template["completion_criteria"],
                    "checkin_type": template["checkin_type"],
                }
            )
    return tasks or None


async def generate_activities(
    recommendations: list[dict[str, Any]],
    duration_days: int,
    start_date: date | None = None,
    profile: dict[str, Any] | None = None,
    goal: str | None = None,
    user_request: str | None = None,
    max_daily_tasks: int | None = None,
    llm=None,
    agent: str = "plan",
) -> list[dict[str, Any]] | None:
    """让模型按用户档案、评估建议、计划目标与用户原话生成每日活动任务。

    返回 None 表示模型不可用或输出不合规，调用方应回落到 TASK_TEMPLATES。
    """
    start = start_date or business_today()
    duration = max(1, int(duration_days))
    if llm is None or not getattr(llm, "ready", False):
        log.info("plan activities fallback to templates: llm unavailable days=%s", duration)
        return None
    raw = await llm.try_complete(
        _ACTIVITY_SYSTEM_PROMPT,
        _activity_prompt(recommendations, duration, profile, goal, user_request, max_daily_tasks),
        temperature=0.4,
        agent=agent,
    )
    if not raw:
        log.warning("plan activities fallback to templates: llm returned empty days=%s", duration)
        return None
    tasks = _parse_activity_tasks(raw, duration, start, max_daily_tasks)
    if not tasks:
        log.warning("plan activities fallback to templates: llm output invalid days=%s", duration)
        return None
    log.info("plan activities generated by llm days=%s tasks=%s", duration, len(tasks))
    return tasks


async def build_with_llm(
    recommendations: list[dict[str, Any]],
    duration_days: int,
    start_date: date | None = None,
    goal: str | None = None,
    change_reason: str = "首次生成",
    max_daily_tasks: int | None = None,
    meal_tasks: list[dict[str, Any]] | None = None,
    profile: dict[str, Any] | None = None,
    user_request: str | None = None,
    llm=None,
    agent: str = "plan",
) -> dict[str, Any]:
    """生成完整计划草稿：活动任务优先让模型按用户情况生成，不可用或不合规回落模板。"""
    draft = build(
        recommendations,
        duration_days,
        start_date=start_date,
        goal=goal,
        change_reason=change_reason,
        max_daily_tasks=max_daily_tasks,
        meal_tasks=None,
    )
    activities = await generate_activities(
        recommendations,
        duration_days,
        start_date=draft["start_date"],
        profile=profile,
        goal=draft["goal"],
        user_request=user_request,
        max_daily_tasks=max_daily_tasks,
        llm=llm,
        agent=agent,
    )
    if activities is not None:
        draft["tasks"] = activities
    draft["tasks"].extend(_normalize_meal_tasks(meal_tasks, draft["start_date"], draft["end_date"]))
    return draft


_MODIFY_SYSTEM_PROMPT = (
    "你是一名健康管理师，正在按用户意见修改一份已有的健康管理计划。\n"
    "要求：\n"
    "1. 只输出 JSON，不要解释。格式为 {\"tasks\":[...]}，tasks 是修改后的完整任务列表，每项字段为 "
    "title、category、description、scheduled_date（YYYY-MM-DD）、scheduled_time（HH:MM）、frequency、"
    "duration_minutes、completion_criteria、checkin_type。\n"
    "2. 保留所有未被用户明确要求删除或替换的原任务，包括逐日三餐和其他日常任务；不得因为新增一项就清空、重排或重造原任务。\n"
    "3. 只有用户明确说「删掉/删除/去掉某项任务」时才删除对应任务。\n"
    "4. 用户说「每天晚上7点半要健身」这类新增要求时，在保留原任务的前提下按时间新增对应任务；"
    "同一时间已有同类型运动任务时可合理调整该任务。\n"
    "5. category 只能是 exercise、monitoring、diet、sleep、mental、lifestyle、meal；checkin_type 只能是 "
    "boolean、value、text；frequency 只能是 daily、every_other_day、weekly。\n"
    "6. 不写疾病诊断、处方、药物名称、剂量、停药换药；不得出现「确诊」「处方」「剂量」「毫克」「mg」「停药」「换药」「加量」。\n"
    "7. 任务日期必须在计划起止日期范围内，每天任务总数不超过 8 项。"
)

_CN_NUM = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
_NUM_TOKEN = r"\d{1,2}|[零一二两三四五六七八九十]{1,3}"
_TIME_EXPR_RE = re.compile(
    r"(?P<period>早上|早晨|上午|中午|下午|傍晚|晚上|夜里)?\s*"
    r"(?P<hour>" + _NUM_TOKEN + r")\s*(?:点|时|:|：)\s*"
    r"(?:(?P<minute>\d{1,2}|半|[零一二两三四五六七八九十]{1,3})\s*分?)?"
)


def _token_to_int(token: str | None) -> int | None:
    text = (token or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text in _CN_NUM:
        return _CN_NUM[text]
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_NUM.get(left, 1) if left else 1
        ones = _CN_NUM.get(right, 0) if right else 0
        return tens * 10 + ones
    return None


def parse_time_expression(text: str | None) -> str | None:
    """从用户原话里解析一个时刻，例如「晚上7点半」→ 19:30。解析不到返回 None。"""
    match = _TIME_EXPR_RE.search(text or "")
    if not match:
        return None
    hour = _token_to_int(match.group("hour"))
    if hour is None or not 0 <= hour <= 23:
        return None
    minute_token = match.group("minute")
    if minute_token is None:
        minute = 0
    elif minute_token == "半":
        minute = 30
    else:
        minute = _token_to_int(minute_token)
        if minute is None or not 0 <= minute <= 59:
            return None
    period = match.group("period") or ""
    if period in ("下午", "傍晚", "晚上", "夜里") and hour < 12:
        hour += 12
    elif period == "中午" and 1 <= hour < 12:
        hour += 12
    elif period in ("早上", "早晨", "上午") and hour == 12:
        hour = 0
    if not 0 <= hour <= 23:
        return None
    return f"{hour:02d}:{minute:02d}"


_ACTIVITY_KEYWORDS: tuple[tuple[tuple[str, ...], dict[str, Any]], ...] = (
    (
        ("健身", "力量训练", "撸铁", "器械"),
        {
            "title": "健身",
            "category": "exercise",
            "description": "按自身情况做力量或器械训练，动作规范，量力而行，不追求大重量",
            "duration_minutes": 45,
            "completion_criteria": "完成一次不少于 30 分钟的健身训练",
            "checkin_type": "boolean",
        },
    ),
    (
        ("慢跑", "跑步", "夜跑", "晨跑"),
        {
            "title": "慢跑",
            "category": "exercise",
            "description": "以能正常说话的配速慢跑，开始前热身，结束后拉伸",
            "duration_minutes": 30,
            "completion_criteria": "完成一次不少于 20 分钟的慢跑",
            "checkin_type": "boolean",
        },
    ),
    (
        ("快走", "健走", "散步"),
        {
            "title": "快走",
            "category": "exercise",
            "description": "能说话但略喘的强度，不追求配速",
            "duration_minutes": 20,
            "completion_criteria": "连续快走不少于 20 分钟",
            "checkin_type": "boolean",
        },
    ),
    (
        ("游泳",),
        {
            "title": "游泳",
            "category": "exercise",
            "description": "下水前充分热身，按自身体能分段游，不逞强",
            "duration_minutes": 40,
            "completion_criteria": "完成一次不少于 30 分钟的游泳",
            "checkin_type": "boolean",
        },
    ),
    (
        ("瑜伽",),
        {
            "title": "瑜伽",
            "category": "exercise",
            "description": "跟练基础体式与呼吸，动作缓慢，不追求高难度",
            "duration_minutes": 30,
            "completion_criteria": "完成一次不少于 20 分钟的瑜伽练习",
            "checkin_type": "boolean",
        },
    ),
    (
        ("骑行", "骑车"),
        {
            "title": "骑行",
            "category": "exercise",
            "description": "佩戴头盔，选择平缓路线，保持中等强度",
            "duration_minutes": 40,
            "completion_criteria": "完成一次不少于 30 分钟的骑行",
            "checkin_type": "boolean",
        },
    ),
    (
        ("跳绳",),
        {
            "title": "跳绳",
            "category": "exercise",
            "description": "分组跳，每组之间休息，膝踝不适立即停止",
            "duration_minutes": 15,
            "completion_criteria": "完成累计不少于 10 分钟的跳绳",
            "checkin_type": "boolean",
        },
    ),
    (
        ("拉伸", "放松操"),
        {
            "title": "拉伸放松",
            "category": "exercise",
            "description": "全身主要肌群静态拉伸，每个动作保持二十秒左右",
            "duration_minutes": 10,
            "completion_criteria": "完成一次全身拉伸",
            "checkin_type": "boolean",
        },
    ),
    (
        ("冥想", "正念", "深呼吸"),
        {
            "title": "放松练习",
            "category": "mental",
            "description": "腹式呼吸或正念冥想，找安静处坐下进行",
            "duration_minutes": 10,
            "completion_criteria": "完成一次十分钟放松练习",
            "checkin_type": "boolean",
        },
    ),
    (
        ("血压",),
        {
            "title": "测量并记录血压",
            "category": "monitoring",
            "description": "静坐五分钟后测量，连续测两次取平均值",
            "duration_minutes": 5,
            "completion_criteria": "记录收缩压与舒张压两个数值",
            "checkin_type": "value",
        },
    ),
    (
        ("血糖",),
        {
            "title": "测量并记录血糖",
            "category": "monitoring",
            "description": "按平时习惯时点测量并记录数值",
            "duration_minutes": 5,
            "completion_criteria": "记录一次血糖数值",
            "checkin_type": "value",
        },
    ),
    (
        ("称重", "体重"),
        {
            "title": "晨起称重",
            "category": "monitoring",
            "description": "排空后空腹，同一台秤",
            "duration_minutes": 2,
            "completion_criteria": "记录体重数值",
            "checkin_type": "value",
        },
    ),
    (
        ("喝水", "饮水"),
        {
            "title": "少量多次喝水",
            "category": "diet",
            "description": "全天分次喝白水，不拿含糖饮料代替",
            "duration_minutes": 5,
            "completion_criteria": "当天有意识分次喝水",
            "checkin_type": "boolean",
        },
    ),
    (
        ("早起", "起床"),
        {
            "title": "固定起床时间",
            "category": "sleep",
            "description": "先固定起床时间，周末也尽量不大幅推迟",
            "duration_minutes": 1,
            "completion_criteria": "按计划时间起床",
            "checkin_type": "boolean",
        },
    ),
    (
        ("早睡", "睡觉", "入睡"),
        {
            "title": "按时上床睡觉",
            "category": "sleep",
            "description": "睡前一小时停止刷手机，按计划时间上床",
            "duration_minutes": 30,
            "completion_criteria": "按计划时间上床睡觉",
            "checkin_type": "boolean",
        },
    ),
)


def _detect_activity(text: str) -> dict[str, Any] | None:
    for keywords, template in _ACTIVITY_KEYWORDS:
        for keyword in keywords:
            if keyword in text:
                return {**template, "keyword": keyword}
    return None


def _detect_frequency(text: str) -> str:
    if any(word in text for word in ("隔天", "隔日", "每隔一天", "隔一天")):
        return "every_other_day"
    if any(word in text for word in ("每周", "一周", "每星期")):
        return "weekly"
    return "daily"


_DELETE_CUES = ("删掉", "删除", "去掉", "移除", "去除", "删了", "删去")
_DELETE_NOISE = (
    "这一项",
    "这项",
    "那个",
    "任务",
    "每天",
    "每日",
    "全部",
    "所有",
    "帮我",
    "不想",
    "不要",
    "把",
    "请",
    "我",
    "的",
    "了",
    "吧",
    "掉",
)


def _delete_targets(feedback: str) -> list[str]:
    targets: list[str] = []
    for segment in re.split(r"[，,。；;！!？?\n]", feedback or ""):
        segment = segment.strip()
        if not segment or not any(cue in segment for cue in _DELETE_CUES):
            continue
        for cue in _DELETE_CUES:
            if cue not in segment:
                continue
            before, _, after = segment.partition(cue)
            for part in (before, after):
                cleaned = part
                for noise in _DELETE_NOISE:
                    cleaned = cleaned.replace(noise, "")
                cleaned = re.sub(r"[\s「」『』“”\"'（）()]", "", cleaned)
                if len(cleaned) >= 2 and cleaned not in targets:
                    targets.append(cleaned)
            break
    return targets


def _task_matches_target(task: dict[str, Any], targets: list[str]) -> bool:
    title = _clean_text(task.get("title"))
    if not title:
        return False
    parts = [part.strip() for part in title.split("·") if part.strip()]
    for target in targets:
        if target in title or title in target:
            return True
        if any(len(part) >= 2 and part in target for part in parts):
            return True
    return False


def _apply_daily_limit(tasks: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    counts: dict[Any, int] = {}
    for task in tasks:
        if task.get("category") == "meal":
            kept.append(task)
            continue
        day = task.get("scheduled_date")
        used = counts.get(day, 0)
        if used >= limit:
            continue
        counts[day] = used + 1
        kept.append(task)
    return kept


def _modify_deterministic(draft: dict[str, Any], feedback: str) -> dict[str, Any]:
    """模型不可用时的确定性增量修改：只删明确点名的任务、按每日上限裁剪非三餐任务、
    按时间与活动关键词新增或改时间，其余原任务（含三餐）一律保留。"""
    start = draft["start_date"]
    end = draft["end_date"]
    tasks = [dict(task) for task in draft.get("tasks", [])]

    limit = daily_task_limit(feedback)
    if limit:
        tasks = _apply_daily_limit(tasks, limit)

    targets = _delete_targets(feedback)
    if targets:
        tasks = [task for task in tasks if not _task_matches_target(task, targets)]

    time_str = parse_time_expression(feedback)
    activity = _detect_activity(feedback)
    if time_str and activity:
        keyword = activity["keyword"]
        existing = [
            task
            for task in tasks
            if keyword in _clean_text(task.get("title")) or _clean_text(task.get("title")) in keyword
        ]
        change_cue = any(cue in feedback for cue in ("改到", "改成", "改时间", "调整到", "挪到", "移到"))
        if change_cue and existing:
            for task in existing:
                task["scheduled_time"] = time_str
        else:
            replaced = False
            if activity["category"] == "exercise":
                for task in tasks:
                    if task.get("category") == "exercise" and task.get("scheduled_time") == time_str:
                        task["title"] = activity["title"]
                        task["description"] = activity["description"]
                        task["duration_minutes"] = activity["duration_minutes"]
                        task["completion_criteria"] = activity["completion_criteria"]
                        task["checkin_type"] = activity["checkin_type"]
                        replaced = True
            if not replaced:
                frequency = _detect_frequency(feedback)
                total_days = (end - start).days + 1
                target_days = []
                for index in range(total_days):
                    if frequency == "daily":
                        target_days.append(start + timedelta(days=index))
                    elif frequency == "every_other_day" and index % 2 == 0:
                        target_days.append(start + timedelta(days=index))
                    elif frequency == "weekly" and index % 7 == 0:
                        target_days.append(start + timedelta(days=index))
                for day in target_days:
                    duplicate = any(
                        task.get("scheduled_date") == day
                        and task.get("title") == activity["title"]
                        and task.get("scheduled_time") == time_str
                        for task in tasks
                    )
                    if duplicate:
                        continue
                    if sum(1 for task in tasks if task.get("scheduled_date") == day) >= 8:
                        continue
                    tasks.append(
                        {
                            "title": activity["title"],
                            "category": activity["category"],
                            "description": activity["description"],
                            "scheduled_date": day,
                            "scheduled_time": time_str,
                            "frequency": frequency,
                            "duration_minutes": activity["duration_minutes"],
                            "completion_criteria": activity["completion_criteria"],
                            "checkin_type": activity["checkin_type"],
                        }
                    )
    return {**draft, "tasks": tasks}


def _task_to_prompt_dict(task: dict[str, Any]) -> dict[str, Any]:
    day = task.get("scheduled_date")
    return {
        "title": task.get("title"),
        "category": task.get("category"),
        "description": task.get("description"),
        "scheduled_date": day.isoformat() if isinstance(day, date) else str(day),
        "scheduled_time": task.get("scheduled_time"),
        "frequency": task.get("frequency"),
        "duration_minutes": task.get("duration_minutes"),
        "completion_criteria": task.get("completion_criteria"),
        "checkin_type": task.get("checkin_type"),
    }


def _modify_prompt(
    draft: dict[str, Any],
    feedback: str,
    profile: dict[str, Any] | None,
    allergies: list[str],
) -> str:
    lines = [
        f"计划周期：{draft.get('duration_days')} 天，{draft['start_date'].isoformat()} 至 {draft['end_date'].isoformat()}。",
    ]
    if draft.get("goal"):
        lines.append(f"计划目标：{draft['goal']}。")
    profile_text = profile_summary(profile)
    if profile_text:
        lines.append(f"用户基本情况：{profile_text}。")
    if allergies:
        lines.append("用户过敏源（任何任务都不能出现含这些食材的安排）：" + "、".join(allergies) + "。")
    lines.append("当前已有任务列表（JSON）：")
    lines.append(
        json.dumps(
            [_task_to_prompt_dict(task) for task in draft.get("tasks", [])],
            ensure_ascii=False,
        )
    )
    lines.append(f"用户的修改意见：{feedback}")
    lines.append("请输出修改后的完整任务列表 JSON，保留未要求改动的任务。")
    return "\n".join(lines)


def _parse_task_list(
    raw: str,
    start: date,
    end: date,
    allergies: list[str],
) -> list[dict[str, Any]] | None:
    parsed = _load_json_object(raw)
    items = parsed.get("tasks") if isinstance(parsed, dict) else None
    if not isinstance(items, list) or not items:
        return None
    tasks: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict):
            return None
        title = _clean_text(entry.get("title"))
        category = str(entry.get("category") or "").strip()
        description = _clean_text(entry.get("description"))
        day_raw = entry.get("scheduled_date")
        if isinstance(day_raw, date):
            day = day_raw
        else:
            try:
                day = date.fromisoformat(str(day_raw))
            except ValueError:
                return None
        if not start <= day <= end:
            return None
        scheduled_time = str(entry.get("scheduled_time") or "").strip()
        frequency = str(entry.get("frequency") or "daily").strip()
        criteria = _clean_text(entry.get("completion_criteria"))
        checkin_type = str(entry.get("checkin_type") or "boolean").strip()
        try:
            minutes = int(entry.get("duration_minutes"))
        except (TypeError, ValueError):
            return None
        if not title or category not in _TASK_CATEGORIES:
            return None
        if not _TIME_RE.match(scheduled_time) or frequency not in _ALLOWED_FREQUENCIES:
            return None
        if not criteria or checkin_type not in _ALLOWED_CHECKIN_TYPES:
            return None
        if not 1 <= minutes <= 240:
            return None
        if _has_forbidden(title, description, criteria):
            return None
        if _allergy_hit(f"{title} {description}", allergies):
            return None
        tasks.append(
            {
                "title": title,
                "category": category,
                "description": description,
                "scheduled_date": day,
                "scheduled_time": scheduled_time,
                "frequency": frequency,
                "duration_minutes": minutes,
                "completion_criteria": criteria,
                "checkin_type": checkin_type,
            }
        )
    return tasks or None


def _coerce_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _normalize_draft_dates(draft: dict[str, Any]) -> dict[str, Any]:
    """状态快照反序列化后日期可能变成字符串，增量修改前统一还原成 date。"""
    normalized = copy.deepcopy(draft)
    start = _coerce_date(normalized.get("start_date"))
    end = _coerce_date(normalized.get("end_date"))
    if start:
        normalized["start_date"] = start
    if end:
        normalized["end_date"] = end
    for task in normalized.get("tasks", []):
        day = _coerce_date(task.get("scheduled_date"))
        if day:
            task["scheduled_date"] = day
    return normalized


_DELETE_INTENT_RE = re.compile(r"(?:删|删除|去掉|取消|不要|移除|减少|精简|只保留|去掉所有)")
_MEAL_MENTION_RE = re.compile(r"(?:早餐|午餐|晚餐|三餐|饮食|菜谱|吃饭|加餐)")


def _meal_slot_of(task: dict[str, Any]) -> str:
    title = str(task.get("title") or "")
    for slot in ("早餐", "午餐", "晚餐"):
        if title.startswith(slot):
            return slot
    return str(task.get("scheduled_time") or "")


def _merge_llm_modification(
    original_tasks: list[dict[str, Any]],
    llm_tasks: list[dict[str, Any]],
    feedback: str,
) -> list[dict[str, Any]]:
    """合并护栏：防止模型只返回增量任务或误删未提及的原任务。

    用户未表达删除意图时，保留所有未被模型替换/同槽位更新的原有任务（含三餐与每日活动）；
    即使表达了删除意图，只要未提及三餐/饮食且模型把原有三餐全清空，也会把三餐保住。
    """
    has_delete = bool(_DELETE_INTENT_RE.search(feedback or ""))
    mentions_meal = bool(_MEAL_MENTION_RE.search(feedback or ""))

    merged = list(llm_tasks)
    if has_delete:
        orig_meals = [t for t in original_tasks if t.get("category") == "meal"]
        llm_meals = [t for t in llm_tasks if t.get("category") == "meal"]
        if orig_meals and not llm_meals and not mentions_meal:
            merged.extend(copy.deepcopy(orig_meals))
    else:
        llm_meal_slots = {
            (t.get("scheduled_date"), _meal_slot_of(t))
            for t in llm_tasks
            if t.get("category") == "meal"
        }
        llm_titles = {
            (t.get("scheduled_date"), str(t.get("title") or "").strip())
            for t in llm_tasks
        }
        llm_cat_time = {
            (t.get("scheduled_date"), t.get("category"), t.get("scheduled_time"))
            for t in llm_tasks
            if t.get("scheduled_time")
        }
        for orig in original_tasks:
            day = orig.get("scheduled_date")
            if orig.get("category") == "meal":
                if (day, _meal_slot_of(orig)) not in llm_meal_slots:
                    merged.append(copy.deepcopy(orig))
                continue
            title = str(orig.get("title") or "").strip()
            if (day, title) in llm_titles:
                continue
            if orig.get("scheduled_time") and (day, orig.get("category"), orig.get("scheduled_time")) in llm_cat_time:
                continue
            merged.append(copy.deepcopy(orig))

    merged.sort(
        key=lambda t: (
            t.get("scheduled_date") or date.min,
            str(t.get("scheduled_time") or "99:99"),
            str(t.get("title") or ""),
        )
    )
    return merged


async def modify_draft(
    draft: dict[str, Any],
    feedback: str,
    *,
    profile: dict[str, Any] | None = None,
    allergies: list[str] | None = None,
    llm=None,
    agent: str = "plan",
) -> dict[str, Any]:
    """在现有草稿上做增量修改：保留原任务，只按用户意见增删改。

    模型可用时把当前完整任务列表、用户档案、过敏源与修改意见一起交给模型；
    模型返回后经过合并护栏防止误删未提及的原任务；
    模型不可用或输出不合规时走确定性规则，绝不能退回「推倒重建」。
    """
    draft = _normalize_draft_dates(draft)
    text = (feedback or "").strip()
    if not text:
        return copy.deepcopy(draft)
    start = draft.get("start_date")
    end = draft.get("end_date")
    if not isinstance(start, date) or not isinstance(end, date):
        log.warning("plan modify skipped: draft missing date range")
        return copy.deepcopy(draft)
    allergy_list = [item for item in (allergies or []) if item]
    original_tasks = draft.get("tasks") or []

    if llm is not None and getattr(llm, "ready", False):
        raw = await llm.try_complete(
            _MODIFY_SYSTEM_PROMPT,
            _modify_prompt(draft, text, profile, allergy_list),
            temperature=0.2,
            agent=agent,
        )
        if not raw:
            log.warning("plan modify fallback to rule: llm returned empty")
        else:
            parsed = _parse_task_list(raw, start, end, allergy_list)
            if parsed:
                merged = _merge_llm_modification(original_tasks, parsed, text)
                log.info(
                    "plan modified by llm raw_tasks=%s merged_tasks=%s",
                    len(parsed),
                    len(merged),
                )
                return {**copy.deepcopy(draft), "tasks": merged, "change_reason": text}
            log.warning("plan modify fallback to rule: llm output invalid")
    else:
        log.info("plan modify using rule fallback: llm unavailable")

    result = _modify_deterministic(draft, text)
    result["change_reason"] = text
    return result
