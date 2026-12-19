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


# 识别「把 A 改成 B」「19:00的快走帮我改成健身，所有的都改」这类替换表达
_REPLACE_PATTERN = re.compile(
    r"(?:把|将)?(?P<src>[^，。！？\n]{1,30}?)(?:帮我|给我|请)?(?:全部|都)?(?:改|换|替换)(?:成|为|做)(?P<dst>[^，。！？\n]{1,30})"
)

# 剥离替换目标里的时间、修饰语与泛指词，只留核心任务名
_DST_STRIP_PATTERNS = (
    re.compile(r"^(?:去|做|进行|安排|每天|每日|天天|晚上|早上|上午|下午|傍晚|凌晨|所有|全部|都)+"),
    re.compile(r"(?:吧|啊|呀|了|的|哦|呢|一下|好了|就行|就可以了)+$"),
)


def _clean_task_name(raw: str) -> str:
    text = (raw or "").strip()
    # 先去掉时刻片段，避免「改成明天晚上7点」把时间当任务名
    for pattern in _TIME_PATTERNS:
        text = pattern.sub("", text)
    text = re.sub(r"[零一二两三四五六七八九十]{1,3}\s*点\s*半?", "", text)
    text = re.sub(r"(?:每天|每日|天天|隔天|每周|晚上|早上|早晨|上午|中午|下午|傍晚|凌晨|夜里|夜间)", "", text)
    for pattern in _DST_STRIP_PATTERNS:
        text = pattern.sub("", text).strip()
    return text.strip(" ，。、:：")


def _match_target_task(
    tasks: list[dict[str, Any]],
    src_text: str,
    when: str | None,
) -> dict[str, Any] | None:
    """按原话关键词与时刻精准定位目标任务，避免误改无关任务。"""
    if not tasks:
        return None
    src_clean = _clean_task_name(src_text)
    scored: list[tuple[int, dict[str, Any]]] = []
    for task in tasks:
        title = str(task.get("title") or "")
        score = 0
        if src_clean and (src_clean in title or title in src_clean):
            score += 10
        elif src_clean:
            # 两字以上的公共片段也算命中（如「快走」命中「快走二十分钟」）
            for idx in range(max(0, len(src_clean) - 1)):
                piece = src_clean[idx : idx + 2]
                if len(piece) == 2 and piece in title:
                    score += 6
                    break
        if when and task.get("scheduled_time") == when:
            score += 4
        if score > 0:
            scored.append((score, task))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def _task_ref(task: dict[str, Any]) -> str:
    raw_id = str(task.get("id") or "").strip()
    if raw_id:
        return raw_id
    return f"title:{task.get('title') or ''}"


def _unique_task_templates(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按标题去重展示给模型，避免 7 天 30 条重复行干扰模型定位。"""
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for task in tasks:
        title = str(task.get("title") or "")
        key = f"{title}|{task.get('category') or ''}|{task.get('scheduled_time') or ''}"
        if key in seen:
            continue
        seen.add(key)
        unique.append(task)
    return unique


def fallback_adjustment(
    text: str,
    tasks: list[dict[str, Any]],
) -> dict[str, Any]:
    """模型不可用时按规则改一处。

    支持两类高频调整：
    1. 「把 19:00 的快走改成健身」→ 精准匹配目标任务做 update（改名/内容），不动其他任务；
    2. 「每天晚上 7 点去健身」→ 改运动任务的时间与频率，无运动任务时新增。
    改动范围必须最小——宁可少改，也不要因为猜错而删掉用户的任务。
    """
    when = parse_time_text(text)
    wants_daily = "每天" in (text or "") or "天天" in (text or "")

    # 优先识别「把 A 改成 B」：这类要求改的是任务内容本身，不能只做 retime
    replace_match = _REPLACE_PATTERN.search(text or "")
    if replace_match and tasks:
        src_part = replace_match.group("src")
        dst_part = replace_match.group("dst")
        new_title = _clean_task_name(dst_part)
        # 目标是纯时间（例如「把快走改成8点」）时走下面的 retime，不改标题
        if new_title:
            target = _match_target_task(tasks, src_part, when)
            if target is not None:
                dst_time = parse_time_text(dst_part)
                result: dict[str, Any] = {
                    "action": "update",
                    "task_id": _task_ref(target),
                    "target_title": target.get("title"),
                    "title": new_title,
                    "description": f"按自己的节奏完成「{new_title}」，注意循序渐进与安全",
                    "completion_criteria": f"完成当天的{new_title}安排",
                    "reason": f"把「{target.get('title')}」改成「{new_title}」",
                }
                if dst_time:
                    result["scheduled_time"] = dst_time
                if wants_daily:
                    result["frequency"] = "daily"
                return result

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

    result = {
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
    支持单动作 JSON 或多动作 {"actions":[...]}，覆盖「取消运动 + 晚饭换清淡」等复合调整。
    """
    # 去重后只给标题、分类、时间、频率这几个字段：减少噪音并确保草稿任务也有稳定标识
    lines: list[str] = []
    for task in _unique_task_templates(tasks)[:40]:
        lines.append(
            f"- id={_task_ref(task)} | {task.get('title', '')} | "
            f"{task.get('category', '')} | {task.get('scheduled_time') or '不限时'} | "
            f"{task.get('frequency') or 'daily'}"
        )
    task_block = "\n".join(lines) if lines else "（当前没有任务）"

    return f"""用户要求调整计划，原话是：「{text}」。

当前计划共 {duration_days} 天，现有任务如下（同名任务会在计划各天批量同步）：
{task_block}

请判断用户到底想改什么，然后**只输出要改的那部分**，不要重写整份计划。
如果一句话包含多个调整要求（例如既取消今天运动又把晚饭换清淡），请用 {{"actions":[动作1, 动作2, ...]}} 全部列出。

单个动作 JSON 格式九选一：
1. 修改/替换任务（改名称、内容，可同时改时间或频率）：{{"action":"update","task_id":"要改的任务id","title":"新任务名","description":"简短做法（可选）","completion_criteria":"完成标准（可选）","duration_minutes":30,"scheduled_time":"HH:MM（可选，不改时间可不填）","frequency":"daily|every_other_day（可选）"}}
2. 仅改时间/频率：{{"action":"retime","task_id":"要改的任务id","scheduled_time":"HH:MM","frequency":"daily|every_other_day（可选，用户说每天时用 daily）"}}
3. 新增任务：{{"action":"add","task":{{"title":"任务名","category":"exercise|diet|monitoring|sleep|mental","description":"做法","scheduled_time":"HH:MM","frequency":"daily|every_other_day","duration_minutes":30,"completion_criteria":"完成标准","checkin_type":"boolean"}}}}
4. 删除/取消任务：{{"action":"remove","task_id":"要删的任务id","scope":"today|all（只取消今天填today，否则all）"}}
5. 调整三餐/口味/忌口（如不要放辣、加点辣、清淡些、不吃香菜、晚餐不要主食、换菜）：{{"action":"meal_taste","preference":"用户对菜品、口味或忌口的具体要求"}}
6. 减少每日任务量（如任务太多了帮我减少一点）：{{"action":"reduce_tasks","max_daily_tasks":null或整数}}
7. 设置每周休息日（如把周六设为休息日）：{{"action":"rest_day","weekday":0到6的整数（周一0、周六5、周日6）}}
8. 暂停当前执行中的计划（如「出差一周，帮我暂停计划」「先暂停计划」）：{{"action":"pause_plan","reason":"用户原因"}}
9. 不改：{{"action":"none","reason":"说明为什么"}}

规则（按顺序判断，前一条优先）：
1. 用户说「把某任务改成另一件事」（例如「19:00的快走改成健身」），必须用 update，精准定位那个 task_id 并同时更新 title、description 和 completion_criteria（完成标准必须与新任务匹配，不能残留旧任务做法），绝对不能改其他无关任务。
2. 用户只说某件事的时间，就只改那件事，其他任务一律不动。
3. **已有同类任务时只能用 update 或 retime，绝对不能新增**。例如列表里已有「快走二十分钟」(category=exercise)，用户说「改成健身」就用 update，说「改到晚上7点」就用 retime。
4. 只有列表里完全没有同类任务时，才允许 add。
5. 用户说「每天」而原任务是 every_other_day 时，要同时把 frequency 改成 daily。
6. 不要因为非饮食调整就顺带加 meal_taste；只有明确提到菜品/口味/忌口时才输出 meal_taste。
7. 只输出 JSON，不要解释。"""


def _validate_single_action(parsed: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(parsed, dict):
        return None
    action = parsed.get("action")
    if action not in ("update", "retime", "add", "remove", "meal_taste", "reduce_tasks", "rest_day", "pause_plan", "none"):
        return None
    if action == "update":
        if not parsed.get("task_id"):
            return None
        if parsed.get("scheduled_time"):
            fixed = parse_time_text(str(parsed.get("scheduled_time") or ""))
            if fixed:
                parsed["scheduled_time"] = fixed
            else:
                parsed.pop("scheduled_time", None)
        has_change = any(
            parsed.get(field)
            for field in ("title", "description", "completion_criteria", "duration_minutes", "scheduled_time", "frequency")
        )
        if not has_change:
            return None
    if action == "retime":
        if not parsed.get("task_id"):
            return None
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


def parse_adjust_actions(raw: str) -> list[dict[str, Any]]:
    """解析模型返回的单动作或多动作调整指令列表。"""
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        begin, end = text.find("{"), text.rfind("}")
        if begin == -1 or end == -1:
            return []
        try:
            parsed = json.loads(text[begin : end + 1])
        except json.JSONDecodeError:
            return []
    if not isinstance(parsed, dict):
        return []
    if isinstance(parsed.get("actions"), list):
        valid: list[dict[str, Any]] = []
        for item in parsed["actions"]:
            ok = _validate_single_action(dict(item)) if isinstance(item, dict) else None
            if ok is not None:
                valid.append(ok)
        return valid
    single = _validate_single_action(parsed)
    return [single] if single is not None else []


def parse_adjust_response(raw: str) -> dict[str, Any] | None:
    """解析模型返回的调整指令。不合规返回 None 让调用方走规则兜底。"""
    actions = parse_adjust_actions(raw)
    return actions[0] if actions else None


def fallback_adjustments(text: str, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """模型不可用时的多动作规则兜底：支持同一句同时包含取消运动与换菜/改口味。"""
    raw = text or ""
    actions: list[dict[str, Any]] = []

    # 0. 暂停当前执行中的计划
    if any(cue in raw for cue in ("暂停计划", "先暂停", "计划暂停", "暂停一下", "停一下计划")):
        actions.append({"action": "pause_plan", "reason": "用户要求暂停计划"})

    # 1. 取消/跳过运动任务
    wants_cancel_exercise = any(
        cue in raw for cue in ("不想运动", "取消运动", "运动任务先取消", "今天不运动", "不练了", "取消今天运动", "取消今天的运动")
    )
    if wants_cancel_exercise:
        ex_tasks = [t for t in tasks if t.get("category") == "exercise"]
        if ex_tasks:
            actions.append(
                {
                    "action": "remove",
                    "task_id": _task_ref(ex_tasks[0]),
                    "target_title": ex_tasks[0].get("title"),
                    "scope": "today" if "今天" in raw or "今日" in raw else "all",
                    "reason": "取消运动任务",
                }
            )

    # 2. 菜品/口味调整
    wants_meal = any(
        cue in raw for cue in ("换菜", "改菜", "菜单", "清淡", "加辣", "不要辣", "少放辣", "太咸", "太淡", "太油", "别放", "不要放")
    )
    if wants_meal:
        actions.append({"action": "meal_taste", "preference": raw})

    if actions:
        return actions
    return [fallback_adjustment(raw, tasks)]


def _resolve_target_title(
    tasks: list[dict[str, Any]],
    target_id: str,
    explicit_title: str | None = None,
) -> str | None:
    if explicit_title:
        return explicit_title
    if target_id.startswith("title:"):
        return target_id[6:] or None
    if not target_id:
        return None
    return next(
        (task.get("title") for task in tasks if str(task.get("id") or "") == target_id),
        None,
    )


def _matches_target(task: dict[str, Any], target_id: str, target_title: str | None) -> bool:
    task_id = str(task.get("id") or "")
    if target_id and not target_id.startswith("title:") and task_id and task_id == target_id:
        return True
    if target_title is not None and task.get("title") == target_title:
        return True
    return False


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

    if action == "update":
        target_id = str(adjustment.get("task_id") or "")
        target_title = _resolve_target_title(updated, target_id, adjustment.get("target_title"))
        new_title = str(adjustment.get("title") or "").strip() or None
        new_desc = str(adjustment.get("description") or "").strip() or None
        new_criteria = str(adjustment.get("completion_criteria") or "").strip() or None
        new_duration = adjustment.get("duration_minutes")
        new_time = adjustment.get("scheduled_time")
        wanted_freq = adjustment.get("frequency")

        for task in updated:
            if not _matches_target(task, target_id, target_title):
                continue
            old_title = task.get("title")
            old_time = task.get("scheduled_time")
            old_frequency = task.get("frequency")

            if new_title and new_title != old_title:
                task["title"] = new_title
                # 标题已换成新活动但未显式给新完成标准/做法时，同步更新，避免「健身」仍留着「连续快走不少于二十分钟」
                if not new_criteria:
                    task["completion_criteria"] = f"完成当天的{new_title}安排"
                if not new_desc:
                    task["description"] = f"按计划完成{new_title}，注意热身与节奏"
                if not any(item.get("field") == "title" and item.get("from") == old_title for item in changed):
                    changed.append(
                        {
                            "task_id": str(task.get("id") or ""),
                            "title": new_title,
                            "field": "title",
                            "from": old_title,
                            "to": new_title,
                        }
                    )
            if new_desc:
                task["description"] = new_desc
            if new_criteria:
                task["completion_criteria"] = new_criteria
            if isinstance(new_duration, int) and 1 <= new_duration <= 240:
                task["duration_minutes"] = new_duration
            if new_time and new_time != old_time:
                task["scheduled_time"] = new_time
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
            if wanted_freq and wanted_freq != old_frequency:
                task["frequency"] = wanted_freq
                if not any(item.get("field") == "frequency" and item.get("title") == task.get("title") for item in changed):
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

    if action == "retime":
        target_id = str(adjustment.get("task_id") or "")
        new_time = adjustment.get("scheduled_time")
        # 匹配到的任务可能是「每天一条」铺开的多个实例，改就要全改。
        # 只改第一个的话，用户会看到第一天按新时间提醒、后面几天还是老时间。
        # 按标题识别同一批任务，而不是只认 id
        target_title = _resolve_target_title(updated, target_id, adjustment.get("target_title"))
        for task in updated:
            if not _matches_target(task, target_id, target_title):
                continue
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
        target_title = _resolve_target_title(updated, target_id, adjustment.get("target_title"))
        scope = str(adjustment.get("scope") or "all").strip().lower()
        today_iso = date.today().isoformat()
        start_iso = start.isoformat() if isinstance(start, date) else str(start)[:10]
        kept: list[dict[str, Any]] = []
        for task in updated:
            raw_d = task.get("scheduled_date")
            task_iso = raw_d.isoformat() if isinstance(raw_d, date) else str(raw_d or "")[:10]
            in_scope = True if scope != "today" else (task_iso in (today_iso, start_iso))
            if in_scope and _matches_target(task, target_id, target_title):
                if not any(item.get("title") == task.get("title") for item in removed):
                    removed.append({"task_id": str(task.get("id") or target_id), "title": task.get("title")})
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