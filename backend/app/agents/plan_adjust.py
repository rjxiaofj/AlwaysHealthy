"""计划调整的增量修改。

背景：原先无论用户说什么，adjust_node 都会拿评估结论把整份计划从头重建一遍。
用户只说「每天晚上 7 点要去健身」，结果快走和饮食记录被重排掉，他还得自己发现
哪些被删了。这不是识别不识别的问题——整条链路根本没有「只改一处」的能力。

这里把调整拆成三步：
1. 读懂用户想改什么（模型优先，规则兜底）
2. 只对相关任务做增删改
3. 其余任务原样保留

关键约束：模型只能返回「改哪些」，不能返回「整份新计划」。
让它重写整份计划，它就一定会顺手改动其他任务。
"""

from __future__ import annotations

import json
import re
from datetime import date, time
from typing import Any

from app.core.logging import get_logger

log = get_logger(__name__)

# 一周七天的中文写法，用于「每周三练」这类频率表达
_WEEKDAYS = {
    "一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6,
}

# 「晚上7点」「19:00」「7点半」都能识别
_TIME_PATTERNS = (
    re.compile(r"(?P<hour>\d{1,2})\s*[:：]\s*(?P<minute>\d{1,2})"),
    re.compile(r"(?P<hour>\d{1,2})\s*点\s*(?P<half>半)?(?P<minute>\d{1,2})?\s*分?"),
)

# 时段词对小时的偏移。只用于「晚上七点」这类没有数字的说法
_PERIOD_WORDS = {
    "凌晨": 0,
    "早上": 0,
    "早晨": 0,
    "上午": 0,
    "中午": 12,
    "下午": 12,
    "傍晚": 12,
    "晚上": 12,
    "夜里": 12,
    "夜间": 12,
}

_CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6,
           "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}


def parse_time_text(text: str) -> str | None:
    """从一句话里读出时刻，返回 HH:MM。

    「晚上7点」要变成 19:00——只取到 7 就存进计划，用户会在早上七点收到提醒。
    这是最典型的错，所以时段词必须参与换算。
    """
    raw = (text or "").strip()
    if not raw:
        return None

    # 先处理阿拉伯数字
    for pattern in _TIME_PATTERNS:
        match = pattern.search(raw)
        if not match:
            continue
        hour = int(match.group("hour"))
        minute_group = match.groupdict().get("minute")
        minute = int(minute_group) if minute_group else 0
        if match.groupdict().get("half"):
            minute = 30

        # 时段词修正：晚上 7 点 → 19:00，下午 3 点 → 15:00
        period = _period_for(raw, match.start())
        if period and hour < 12:
            hour = hour + period
        if hour > 23 or minute > 59:
            continue
        return f"{hour:02d}:{minute:02d}"

    # 再处理「晚上七点」这类中文数字
    cn_match = re.search(r"(?P<cn>[零一二两三四五六七八九十]{1,3})\s*点\s*(?P<half>半)?", raw)
    if cn_match:
        cn = cn_match.group("cn")
        hour = _CN_NUM.get(cn)
        if hour is None:
            return None
        minute = 30 if cn_match.group("half") else 0
        period = _period_for(raw, cn_match.start())
        if period and hour < 12:
            hour += period
        if 0 <= hour <= 23:
            return f"{hour:02d}:{minute:02d}"
    return None


def _period_for(text: str, position: int) -> int | None:
    """找时刻之前最近的一个时段词。"""
    window = text[: position + 1]
    best_pos = -1
    best_offset: int | None = None
    for word, offset in _PERIOD_WORDS.items():
        pos = window.rfind(word)
        if pos > best_pos:
            best_pos = pos
            best_offset = offset
    return best_offset


def _target_weekdays(text: str) -> list[int]:
    """读出「每周一三五」这类星期要求。读不到返回空列表（表示每天）。"""
    raw = text or ""
    if "每天" in raw or "天天" in raw:
        return list(range(7))
    found: list[int] = []
    # 「一三五」「周一、周三、周五」「周二和周四」都能覆盖
    for char, index in _WEEKDAYS.items():
        if re.search(rf"(?:周|星期|礼拜)?{char}(?![节课])", raw):
            if index not in found:
                found.append(index)
    return sorted(found)


def _wants_fitness(text: str) -> bool:
    """这句话是不是在说要健身/运动。"""
    return any(
        word in (text or "")
        for word in ("健身", "锻炼", "运动", "跑步", "游泳", "骑车", "撸铁", "练")
    )


def fallback_adjustment(
    text: str,
    tasks: list[dict[str, Any]],
) -> dict[str, Any]:
    """模型不可用时按规则改一处。

    只做最常见的一件事：把某个运动任务的提醒时间改到用户说的时刻。
    改动范围必须最小——宁可少改，也不要因为猜错而删掉用户的任务。
    """
    when = parse_time_text(text)
    if not when:
        return {"action": "none", "reason": "没说清时间"}

    exercise_tasks = [t for t in tasks if t.get("category") == "exercise"]
    if not exercise_tasks:
        # 没有运动任务时新增一个，而不是去改别的任务
        return {
            "action": "add",
            "task": {
                "title": "去健身",
                "category": "exercise",
                "description": "按自己的节奏练，注意热身与拉伸",
                "scheduled_time": when,
                "frequency": "daily",
                "duration_minutes": 60,
                "completion_criteria": "完成当天的健身安排",
                "checkin_type": "boolean",
            },
            "reason": f"新增每天 {when} 的健身安排",
        }

    wants_daily = "每天" in (text or "") or "天天" in (text or "")
    result: dict[str, Any] = {
        "action": "retime",
        "target_category": "exercise",
        "scheduled_time": when,
        "reason": f"把运动任务的时间改到 {when}",
    }
    # 用户说「每天」而原任务是隔天时，频率也要跟着改。
    # 只说改时间的话，用户还是隔天才练一次
    if wants_daily:
        result["frequency"] = "daily"
    return result


def build_adjust_prompt(
    text: str,
    tasks: list[dict[str, Any]],
    duration_days: int,
) -> str:
    """给模型的调整指令。

    只让它输出「改哪些」，不输出整份计划——否则它一定会顺手重写别的任务。
    """
    # 只给标题、分类、时间、频率这几个字段：给太多字段模型会开始编造
    lines: list[str] = []
    for task in tasks[:40]:
        lines.append(
            f"- id={task.get('id', '')} | {task.get('title', '')} | "
            f"{task.get('category', '')} | {task.get('scheduled_time') or '不限时'} | "
            f"{task.get('frequency') or 'daily'}"
        )
    task_block = "\n".join(lines) if lines else "（当前没有任务）"

    return f"""用户要求调整计划，原话是：「{text}」。

当前计划共 {duration_days} 天，现有任务如下：
{task_block}

请判断用户到底想改什么，然后**只输出要改的那部分**，不要重写整份计划。

输出 JSON，格式二选一：
1. 改时间：{{"action":"retime","task_id":"要改的任务id","scheduled_time":"HH:MM","frequency":"daily|every_other_day（可选，用户说每天时用 daily）"}}
2. 新增任务：{{"action":"add","task":{{"title":"任务名","category":"exercise|diet|monitoring|sleep|mental","description":"做法","scheduled_time":"HH:MM","frequency":"daily|every_other_day","duration_minutes":30,"completion_criteria":"完成标准","checkin_type":"boolean"}}}}
3. 删除任务：{{"action":"remove","task_id":"要删的任务id"}}
4. 不改：{{"action":"none","reason":"说明为什么"}}

规则（按顺序判断，前一条优先）：
1. 用户只说某件事的时间，就只改那件事，其他任务一律不动。
2. **已有同类任务时只能改时间，绝对不能新增**。用户说「去健身」，而列表里已有
   「快走二十分钟」这类 category=exercise 的任务，就必须对它做 retime。
   再 add 一条就变成了两个运动任务，用户会看到重复安排。
3. 只有列表里完全没有同类任务时，才允许 add。
4. 用户说「每天」而原任务是 every_other_day 时，要同时把 frequency 改成 daily。
5. 不要因为调整就重新生成三餐，三餐由别的流程处理。
6. 只输出 JSON，不要解释。"""


def parse_adjust_response(raw: str) -> dict[str, Any] | None:
    """解析模型返回的调整指令。不合规返回 None 让调用方走规则兜底。"""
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
        if begin == -1 or end == -1:
            return None
        try:
            parsed = json.loads(text[begin : end + 1])
        except json.JSONDecodeError:
            return None
    if not isinstance(parsed, dict):
        return None
    action = parsed.get("action")
    if action not in ("retime", "add", "remove", "none"):
        return None
    if action == "retime":
        if not parsed.get("task_id"):
            return None
        # 模型可能给 "19:00" 也可能给 "晚上7点"，统一换算后写回。
        # 早先只在校验分支里换算，格式正确时原样返回，
        # 「晚上7点」会被直接存进库，前端显示成一句话而不是时刻
        fixed = parse_time_text(str(parsed.get("scheduled_time") or ""))
        if not fixed:
            return None
        parsed["scheduled_time"] = fixed
    if action == "add":
        task = parsed.get("task")
        if not isinstance(task, dict) or not task.get("title"):
            return None
        fixed = parse_time_text(str(task.get("scheduled_time") or ""))
        if fixed:
            task["scheduled_time"] = fixed
    return parsed


def apply_adjustment(
    tasks: list[dict[str, Any]],
    adjustment: dict[str, Any],
    start: date,
    duration_days: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """把调整指令应用到任务列表，返回 (新任务, 变更项, 删除项)。

    返回变更明细是为了让前端能说清「改了什么」。只给一个「计划已修改」，
    用户看不出改动范围，还得自己逐条比对——这正是他发现问题的地方。
    """
    action = adjustment.get("action")
    updated = [dict(task) for task in tasks]
    changed: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []

    if action == "none":
        return updated, changed, removed

    if action == "retime":
        target_id = str(adjustment.get("task_id") or "")
        new_time = adjustment.get("scheduled_time")
        # 匹配到的任务可能是「每天一条」铺开的多个实例，改就要全改。
        # 只改第一个的话，用户会看到第一天按新时间提醒、后面几天还是老时间。
        # 按标题识别同一批任务，而不是只认 id
        target_title = next(
            (task.get("title") for task in updated if str(task.get("id") or "") == target_id),
            None,
        )
        seen_ids: set[str] = set()
        for task in updated:
            same_task = str(task.get("id") or "") == target_id or (
                target_title is not None and task.get("title") == target_title
            )
            if not same_task:
                continue
            if str(task.get("id") or "") in seen_ids:
                continue
            seen_ids.add(str(task.get("id") or ""))
            # 时间改了，标题里若带时间说明也要跟着改，否则两处不一致
            old_time = task.get("scheduled_time")
            old_frequency = task.get("frequency")
            task["scheduled_time"] = new_time
            # 同一条任务在每一天都有一份，明细只记一次，否则会刷十几行
            if not any(item.get("field") == "scheduled_time" and item.get("title") == task.get("title") for item in changed):
                changed.append(
                    {
                        "task_id": str(task.get("id") or ""),
                        "title": task.get("title"),
                        "field": "scheduled_time",
                        "from": old_time,
                        "to": new_time,
                    }
                )
            # 用户说「每天」时把隔天的任务改成每天，
            # 否则时间对了但还是一周只去三次
            wanted_freq = adjustment.get("frequency")
            if wanted_freq and wanted_freq != old_frequency:
                task["frequency"] = wanted_freq
                # 同一条任务在多天各有一份，频率改动只记一次明细
                if not any(
                    item.get("field") == "frequency" and item.get("title") == task.get("title")
                    for item in changed
                ):
                    changed.append(
                        {
                            "task_id": str(task.get("id") or ""),
                            "title": task.get("title"),
                            "field": "frequency",
                            "from": old_frequency,
                            "to": wanted_freq,
                        }
                    )
        return updated, changed, removed

    if action == "remove":
        target_id = str(adjustment.get("task_id") or "")
        kept: list[dict[str, Any]] = []
        for task in updated:
            if str(task.get("id") or "") == target_id:
                removed.append({"task_id": target_id, "title": task.get("title")})
            else:
                kept.append(task)
        return kept, changed, removed

    if action == "add":
        template = dict(adjustment.get("task") or {})
        # 新增任务要铺到每一天（或按频率），否则只有第一天有
        frequency = template.get("frequency") or "daily"
        for index in range(duration_days):
            if frequency == "every_other_day" and index % 2:
                continue
            current = start.fromordinal(start.toordinal() + index)
            updated.append(
                {
                    "title": template.get("title"),
                    "category": template.get("category", "exercise"),
                    "description": template.get("description"),
                    "scheduled_date": current,
                    "scheduled_time": template.get("scheduled_time"),
                    "frequency": frequency,
                    "duration_minutes": template.get("duration_minutes"),
                    "completion_criteria": template.get("completion_criteria") or "完成即可",
                    "checkin_type": template.get("checkin_type", "boolean"),
                }
            )
        changed.append({"title": template.get("title"), "field": "added", "to": template.get("scheduled_time")})
        return updated, changed, removed

    return updated, changed, removed