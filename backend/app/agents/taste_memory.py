"""菜品口味反馈的泛化与权重计算。

用户说「红烧肉太咸」，下次不该只是这一道菜降盐——红烧、卤、酱爆、干锅这一整类
都容易偏咸，只改单道菜的话下次吃红烧排骨照样嫌。所以反馈要落到「做法类别」上，
再向外泛化一层。

「这个好吃」则相反：要记住具体菜名，下次多排几次，但也不能变成天天吃，
所以排过之后要有一个冷却期，好评菜的冷却期比普通菜短。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

# 做法类别词表。顺序有意义：长词在前，「清蒸」要先于「蒸」匹配，
# 否则「清蒸鲈鱼」会被归成「蒸」再被别的规则抢走
COOKING_STYLES: tuple[str, ...] = (
    "清蒸",
    "红烧",
    "酱爆",
    "酱烧",
    "卤",
    "干锅",
    "干煸",
    "香辣",
    "麻辣",
    "酸辣",
    "凉拌",
    "清炒",
    "蒜蓉",
    "白灼",
    "炖",
    "煲",
    "煎",
    "烤",
    "蒸",
    "炒",
    "煮",
    "烩",
    "焖",
    "滑",
    "烧",
    "麻婆",
    "可乐",
    "糖醋",
    "鱼香",
    "回锅",
    "水煮",
    "焯",
    "拌",
    "炸",
)

# 容易偏咸的做法。「太咸」命中这些类别时，下次同类菜直接降盐。
# 「炒」「煮」「拌」这类不进来：几乎每道家常菜都是炒，按「炒」降盐等于所有菜一起降，
# 反馈就失去了区分度。只保留调味重的做法
SALTY_PRONE_STYLES: frozenset[str] = frozenset(
    {"红烧", "酱爆", "酱烧", "酱", "卤", "干锅", "干煸", "烩", "香辣", "麻辣", "酸辣",
     "鱼香", "回锅", "水煮", "麻婆"}
)

# 泛化能力太弱、放到提示词里没有指导意义的类别。
# 用户说「这道炒菜太咸」，下次告诉他「炒类要少放盐」——所有菜都是炒的，
# 等于什么都没说。这类只记菜名不记类别
TOO_BROAD_STYLES: frozenset[str] = frozenset({"炒", "煮", "拌", "蒸", "烤", "煎", "炸", "焯"})

# 容易偏油的做法
GREASY_PRONE_STYLES: frozenset[str] = frozenset(
    {"红烧", "干锅", "干煸", "炸", "煎", "爆", "酱爆"}
)

# 口味标签取值。限定枚举，不让模型自由发挥，否则卡片上会出现
# 「微辣偏中辣」「微微辣」这类无法统一渲染的字符串
TASTE_TAGS: tuple[str, ...] = ("清淡", "微辣", "中辣", "重辣", "酸甜", "咸鲜", "麻香")

# 辣度排序，用于把「加点辣」换算成一个具体的标签
SPICE_ORDER = {"清淡": 0, "微辣": 1, "中辣": 2, "重辣": 3}


def detect_cooking_style(dish_name: str) -> str | None:
    """从菜名里判断做法类别。

    菜名是模型生成的自由文本，没有结构化字段，只能靠关键词识别。
    识别不出时返回 None —— 不硬猜，猜错会把「太咸」泛化到错误的一类菜上。
    """
    name = (dish_name or "").strip()
    if not name:
        return None
    # 必须长词优先：「水煮鱼」里同时含「水煮」和「煮」，按表里顺序匹配会拿到「煮」，
    # 而「煮」是宽泛类不参与泛化，等于把这道菜的做法信息丢掉了
    for style in sorted(COOKING_STYLES, key=len, reverse=True):
        if style in name:
            return style
    return None


def normalize_taste(raw: str | None) -> str | None:
    """把模型给的标签归到固定枚举。

    模型偶尔会写「微辣适中」「偏清淡」，直接存会让前端分支膨胀；
    这里做一次收敛，归不进去就返回 None，由上层按清淡处理。
    """
    text = (raw or "").strip()
    if not text:
        return None
    if text in TASTE_TAGS:
        return text
    for tag in TASTE_TAGS:
        if tag in text:
            return tag
    # 「不辣」「无辣」归清淡
    if any(word in text for word in ("不辣", "无辣", "清淡")):
        return "清淡"
    if "辣" in text:
        return "微辣"
    return None


def bump_spice(base: str | None, step: int = 1) -> str:
    """把辣度往上调一档。

    用户说「加点辣」，如果原计划全是清淡，那么下一版至少要到微辣；
    已经是重辣则不再上调（没有更辣的标签了）。
    """
    current = SPICE_ORDER.get(base or "清淡", 0)
    target = min(current + step, max(SPICE_ORDER.values()))
    for tag, level in SPICE_ORDER.items():
        if level == target:
            return tag
    return "微辣"


def feedback_to_profile_updates(
    verdict: str,
    dish_name: str,
    cooking_style: str | None,
) -> dict[str, Any]:
    """把一次反馈翻译成对口味档案的修改。

    只返回「要改哪些字段」，真正的合并逻辑在 merge_profile 里，
    这样纯逻辑可以单独测，不用起数据库。
    """
    style = cooking_style or detect_cooking_style(dish_name)
    updates: dict[str, Any] = {"dish_name": dish_name, "verdict": verdict}

    if verdict == "good":
        updates["loved_dish"] = dish_name
        # 好评也给一个正向的辣度信号：如果这道菜是辣的，说明用户能接受辣
        return updates

    if verdict == "never_again":
        updates["banned_dish"] = dish_name
        return updates

    # 太咸/太淡/太油都要泛化到做法类别，泛化不到就只记菜名，不瞎猜
    field_by_verdict = {
        "salty": "salty_style",
        "bland": "bland_style",
        "greasy": "greasy_style",
    }
    field = field_by_verdict.get(verdict)
    # 过宽的类别不泛化：说「炒菜太咸」就只针对那一道，否则会把所有炒菜都降盐
    if field and style and style not in TOO_BROAD_STYLES:
        updates[field] = style
    return updates


def merge_profile(profile: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """把一次反馈的更新合并进口味档案。

    同一类别重复出现时不重复记，但要累计次数——次数决定它在提示词里的强度。
    「红烧偏咸」出现一次可能只是偶然，出现三次就是稳定偏好。
    """
    merged = dict(profile or {})
    verdict = updates.get("verdict")
    dish = updates.get("dish_name")

    loved = dict(merged.get("loved_dishes") or {})
    banned = list(merged.get("banned_dishes") or [])

    if verdict == "good" and dish:
        loved[dish] = int(loved.get(dish, 0)) + 1
    elif verdict == "never_again" and dish:
        if dish not in banned:
            banned.append(dish)
        # 说过不想再吃的菜，从好评表里摘掉，否则两处冲突
        loved.pop(dish, None)

    merged["loved_dishes"] = loved
    merged["banned_dishes"] = banned

    for field, key in (
        ("salty_style", "salty_styles"),
        ("bland_style", "bland_styles"),
        ("greasy_style", "greasy_styles"),
    ):
        style = updates.get(field)
        if not style:
            continue
        styles = list(merged.get(key) or [])
        if style not in styles:
            styles.append(style)
        merged[key] = styles

    return merged


def dish_weight(
    dish_name: str,
    loved_dishes: dict[str, Any] | None = None,
    banned_dishes: Iterable[str] | None = None,
    recently_eaten: Iterable[str] | None = None,
    days_since_last: int | None = None,
) -> float:
    """算一道菜的排序权重。

    基准 1.0。好评的加分刻意做小：每出现一次只加 0.15，封顶 +0.45。
    用户要的是「偶尔出现就好」，不是「多排几次」——加分太大时，
    一道被夸过的菜会挤掉同类的其他菜，几天内反复上桌，反而腻。

    最近的重复惩罚比加分更重（0.5），所以好评菜刚吃过之后仍然排不进来，
    要等一两天才重新有机会。好评与普通菜的惩罚只差 0.15：
    好吃不等于可以连着吃。

    「不想再吃」直接归零，不参与排序。
    """
    weight = 1.0

    if banned_dishes and dish_name in set(banned_dishes):
        return 0.0

    likes = int((loved_dishes or {}).get(dish_name, 0))
    if likes:
        weight += min(likes * 0.15, 0.45)

    if recently_eaten and dish_name in set(recently_eaten):
        # 刚吃过就扣分。好评菜的惩罚只轻一点（0.35 vs 0.5），
        # 不足以让它连着两天出现
        penalty = 0.35 if likes else 0.5
        weight -= penalty

    # 天数越久越该重新出现：超过 10 天给一点补偿，避免长期被埋没
    if days_since_last is not None and days_since_last >= 10:
        weight += 0.1

    return max(weight, 0.0)


def profile_to_prompt_lines(profile: dict[str, Any] | None) -> list[str]:
    """把口味档案转成提示词里的可执行约束。

    不给模型的是一堆原始反馈，而是归纳后的结论：
    「红烧类偏咸」→「红烧、卤、酱爆类做法要少放盐」。
    模型对具体指令的执行率明显高于对一堆评价的执行率。
    """
    if not profile:
        return []
    lines: list[str] = []

    spice = profile.get("spice_level")
    if spice:
        lines.append(f"用户辣度偏好：{spice}。所有菜品按这个辣度安排，不要一律做成清淡。")

    loves = profile.get("loved_dishes") or {}
    if loves:
        top = sorted(loves.items(), key=lambda item: -int(item[1]))[:5]
        names = "、".join(name for name, _ in top)
        lines.append(
            f"用户明确说过好吃的菜：{names}。这些菜偶尔安排一次即可，"
            "不要因为用户夸过就反复排——一份计划里最多出现一次，隔几天再轮到。"
        )

    banned = profile.get("banned_dishes") or []
    if banned:
        lines.append(f"用户表示不想再吃的菜（不要出现）：{'、'.join(banned)}。")

    dislikes = profile.get("dislikes") or []
    if dislikes:
        lines.append(f"用户不吃的食材（不要出现）：{'、'.join(dislikes)}。")

    salty = profile.get("salty_styles") or []
    if salty:
        lines.append(f"用户反馈这些做法偏咸：{'、'.join(salty)}。同类做法要明显少放盐与酱油。")

    bland = profile.get("bland_styles") or []
    if bland:
        lines.append(f"用户反馈这些做法偏淡：{'、'.join(bland)}。同类菜可以适当提高调味强度。")

    greasy = profile.get("greasy_styles") or []
    if greasy:
        lines.append(f"用户反馈这些做法偏油：{'、'.join(greasy)}。同类菜要减少用油，改用蒸煮或少油快炒。")

    return lines


def parse_spice_request(text: str) -> str | None:
    """从用户原话里读出辣度要求。

    「加点辣」「辣一点」→ 微辣；「要中辣」「重辣」→ 对应档位。
    读不到就返回 None，不硬套一个默认值。
    """
    raw = (text or "").strip()
    if not raw:
        return None
    # 否定说法要先判，否则「不要辣」「我不太能吃辣」会被下面「含辣就算辣」的
    # 兜底规则误读成想要辣——这类说法在中文里非常常见，顺序错了就是反向理解
    if any(word in raw for word in ("不要辣", "不吃辣", "别放辣", "不放辣", "不能吃辣", "不太能吃辣", "怕辣")):
        return "清淡"
    if any(word in raw for word in ("重辣", "特辣", "很辣", "特别辣")):
        return "重辣"
    if any(word in raw for word in ("中辣", "中度辣")):
        return "中辣"
    if any(word in raw for word in ("微辣", "一点点辣", "稍微辣", "不太辣")):
        return "微辣"
    if any(word in raw for word in ("加辣", "辣一点", "要点辣", "放辣", "吃辣", "辣味")):
        return "微辣"
    # 「加点辣」「放点辣子」「来点辣」这类中间插了量词的说法，上面几条都匹配不到。
    # 这不是罕见说法，中文里反而最常见，必须单独处理
    if re.search(r"(加|放|来|要|多)[点些]?(一?点)?辣", raw):
        return "微辣"
    if "清淡" in raw:
        return "清淡"
    if "辣" in raw:
        return "微辣"
    return None


def recency_cutoff(days: int = 21) -> datetime:
    """「最近吃过」的时间窗。超过这个天数就不再算重复。"""
    return datetime.now(timezone.utc) - timedelta(days=days)