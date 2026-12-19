from datetime import date
from typing import Any

FORBIDDEN = ("确诊", "处方", "剂量", "毫克", "mg", "停药", "换药", "加量")
# 每日三餐是固定项（早/中/晚），加上监测与运动任务，单日会到 6 项左右；
# 这里只作负担提醒，把阈值放到 8，避免每天三餐一出就满屏警告
MAX_TASKS_PER_DAY = 8
MIN_DURATION = 7
MAX_DURATION = 1095
DURATION_RULE_MSG = (
    "计划周期需在 7 到 1095 天之间，支持 7 天倍数（如 7/14/21/28 天）"
    "或按月、年定制（如 30/60/90/180/365/730/1095 天）"
)


def is_valid_duration(days: int) -> bool:
    """周期规则：7 天起至 3 年（1095 天），允许 7 天倍数、按月（30 天倍数）或按年（365 天倍数）。"""
    if not MIN_DURATION <= days <= MAX_DURATION:
        return False
    return days % 7 == 0 or days % 30 == 0 or days % 365 == 0


def normalize_duration(days: int) -> int:
    """将口语输入的天数对齐到合法周期：不足 7 天升至 7 天，非合法天数向上对齐到 7 天倍数，封顶 1095 天。"""
    if days <= MIN_DURATION:
        return MIN_DURATION
    if days >= MAX_DURATION:
        return MAX_DURATION
    if is_valid_duration(days):
        return days
    snapped = ((days + 6) // 7) * 7
    return min(snapped, MAX_DURATION)


def format_duration_label(days: int) -> str:
    """用于标题展示的周期文本：30 天及以内保留天数，超过 1 个月优先按年/月展示。"""
    if days <= 30:
        return f"{days}天"
    if days % 365 == 0:
        return f"{days // 365}年"
    if days % 30 == 0:
        return f"{days // 30}个月"
    return f"{days}天"


def validate(draft: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    duration = int(draft.get("duration_days", 0))
    if not is_valid_duration(duration):
        errors.append(f"计划周期 {duration} 天不符合规则：{DURATION_RULE_MSG}")

    start = draft.get("start_date")
    end = draft.get("end_date")
    if not isinstance(start, date) or not isinstance(end, date):
        errors.append("计划起止日期缺失")
        return {"ok": False, "errors": errors, "warnings": warnings}
    if (end - start).days + 1 != duration:
        errors.append("起止日期与周期天数不一致")

    tasks = draft.get("tasks", [])
    if not tasks:
        errors.append("计划没有任务")

    per_day: dict[date, int] = {}
    for task in tasks:
        day = task.get("scheduled_date")
        if not isinstance(day, date) or not start <= day <= end:
            errors.append(f"任务「{task.get('title')}」日期不在计划周期内")
            continue
        per_day[day] = per_day.get(day, 0) + 1
        if not str(task.get("completion_criteria", "")).strip():
            errors.append(f"任务「{task.get('title')}」缺少完成标准")
        text = f"{task.get('title', '')}{task.get('description', '')}{task.get('completion_criteria', '')}"
        for word in FORBIDDEN:
            if word in text:
                errors.append(f"任务「{task.get('title')}」包含不允许的表述：{word}")

    for day, count in per_day.items():
        if count > MAX_TASKS_PER_DAY:
            warnings.append(f"{day.isoformat()} 安排了 {count} 项任务，执行负担偏高")

    return {"ok": not errors, "errors": errors, "warnings": warnings}
