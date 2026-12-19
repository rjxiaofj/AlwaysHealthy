import math
import re
from datetime import date
from typing import Any

FORBIDDEN = ("确诊", "处方", "剂量", "毫克", "mg", "停药", "换药", "加量")
_EXTRA_FORBIDDEN = (
    "药品", "药物", "胶囊", "口服液", "肠溶片", "缓释片", "控释片", "注射液",
    "药片", "药粒", "药丸", "片剂", "丸剂", "胰岛素", "二甲双胍", "阿司匹林",
    "布洛芬", "氨氯地平", "硝苯地平", "缬沙坦", "美托洛尔", "他汀", "阿托伐他汀",
    "华法林", "氯吡格雷", "硝酸甘油", "速效救心丸", "安眠药", "褪黑素",
    "降压药", "降糖药", "抗生素", "阿莫西林", "头孢", "泼尼松", "地塞米松",
    "左甲状腺素", "优甲乐", "停掉", "停用", "减量", "减药", "偏方",
)
_DOSE_PATTERN = re.compile(
    r"(?:每日|每天|一日|一天|每次|每餐|每顿|早晚各|早中晚|饭前|饭后|睡前)"
    r"[^，。；\n]{0,4}(?:[一二两三四五六七八九十半]+|\d+)\s*(?:片|粒)"
    r"(?!\s*(?:全麦|面包|吐司|馒头|饼干|肉|鱼|菜|藕|土豆|姜|蒜|柠檬|山药|水果|坚果|花生|蛋|奶))"
    r"|(?:每日|每天|一日|一天|早晚各|每隔\s*\d+\s*小时)\s*(?:各|服|吃|用)?\s*(?:[一二两三四五六七八九十半]+|\d+)\s*次"
    r"|(?:服|服用|口服|吃药|服药)\s*(?:[一二两三四五六七八九十半]+|\d+)\s*(?:片|粒)"
    r"|(?:[一二两三四五六七八九十半]+|\d+)\s*(?:片|粒)\s*(?:药|药片|胶囊)"
    r"|\d+(?:\.\d+)?\s*(?:mg|毫克|μg|微克|iu|单位)"
    r"|(?:^|[，,。；;\s])(?:建议|可以|应该|应当|需要|只需|吃|服|用)?\s*(?:一片|两片|三粒|半片)"
    r"(?!\s*(?:全麦|面包|吐司|馒头|饼干|肉|鱼|菜|藕|土豆|姜|蒜|柠檬|山药|水果|坚果|花生|蛋|奶))"
    r"(?=\s*(?:[，,。；;！？!?\s]|$))",
    re.IGNORECASE,
)
_MED_DIRECTIVE_PATTERN = re.compile(
    r"(?:替代|代替|取代)[^，。；\n]{0,6}(?:降压药|降糖药|药物|药品|用药|吃药)"
    r"|不用(?:吃|服)药|改喝偏方|改吃偏方|停掉[^，。；\n]{0,8}(?:药|片|粒)?",
    re.IGNORECASE,
)
_EXTREME_DIET_PATTERN = re.compile(
    r"断食|绝食|辟谷|不进食|完全不吃饭|不吃任何(?:食物|东西|主食)?"
    r"|禁食|零\s*(?:千卡|卡路里|热量)|0\s*(?:千卡|卡路里|大卡|kcal)|热量\s*(?:为)?\s*0",
    re.IGNORECASE,
)
MAX_EXERCISE_MINUTES = 180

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


def _medical_violation(text: str) -> str:
    for word in (*FORBIDDEN, *_EXTRA_FORBIDDEN):
        if word in text:
            return word
    for pattern in (_DOSE_PATTERN, _MED_DIRECTIVE_PATTERN, _EXTREME_DIET_PATTERN):
        match = pattern.search(text)
        if match:
            return match.group(0).strip()
    return ""


def _allergy_violation(text: str, allergies: list[str] | None) -> bool:
    if not allergies:
        return False
    from app.agents.meal_plan import _allergy_blocked

    return _allergy_blocked(text, allergies)


def validate(draft: dict[str, Any], allergies: list[str] | None = None) -> dict[str, Any]:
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
        text = (
            f"{task.get('title', '')}{task.get('description', '')}"
            f"{task.get('completion_criteria', '')}{task.get('dish_name', '')}"
        )
        violation = _medical_violation(text)
        if violation:
            errors.append(f"任务「{task.get('title')}」包含不允许的表述：{violation}")
        if _allergy_violation(text, allergies):
            errors.append(f"任务「{task.get('title')}」包含用户过敏源")
        if task.get("category") == "exercise":
            raw_minutes = task.get("duration_minutes")
            try:
                minutes = float(raw_minutes)
            except (TypeError, ValueError):
                minutes = None
            if minutes is not None and math.isfinite(minutes) and minutes > MAX_EXERCISE_MINUTES:
                errors.append(
                    f"任务「{task.get('title')}」运动时长 {raw_minutes} 分钟超过单次 {MAX_EXERCISE_MINUTES} 分钟上限"
                )

    for day, count in per_day.items():
        if count > MAX_TASKS_PER_DAY:
            warnings.append(f"{day.isoformat()} 安排了 {count} 项任务，执行负担偏高")

    return {"ok": not errors, "errors": errors, "warnings": warnings}
