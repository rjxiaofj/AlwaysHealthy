"""口味档案与菜品反馈的读写。

反馈的价值不在于「记下来」，而在于能不能影响下一次生成。所以这里做三件事：
把一次反馈落库、把它归纳进口味档案、把档案与权重算成生成时能直接用的输入。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import taste_memory
from app.core.exceptions import NotFound
from app.core.logging import get_logger
from app.db.models import DishFeedback, TasteProfile
from app.repositories import plan as plan_repo

log = get_logger(__name__)

# 合法的反馈取值。前端按这组值渲染按钮，后端也按这组值校验，
# 不接受自由文本，否则「有点咸」「咸死了」会被拆成两种互不相干的记录
VALID_VERDICTS = ("good", "salty", "bland", "greasy", "never_again")


async def _get_profile(session: AsyncSession, user_id: UUID) -> TasteProfile | None:
    result = await session.execute(select(TasteProfile).where(TasteProfile.user_id == user_id))
    return result.scalar_one_or_none()


async def load_profile_dict(session: AsyncSession, user_id: UUID) -> dict[str, Any]:
    """取口味档案，转成纯 dict 供算法使用。

    档案还没建立时返回空 dict，让上层按「没有偏好」处理，
    而不是在生成路径上到处判断 None。
    """
    profile = await _get_profile(session, user_id)
    if profile is None:
        return {}
    return {
        "spice_level": profile.spice_level,
        "dislikes": list(profile.dislikes or []),
        "salty_styles": list(profile.salty_styles or []),
        "bland_styles": list(profile.bland_styles or []),
        "greasy_styles": list(profile.greasy_styles or []),
        "loved_dishes": dict(profile.loved_dishes or {}),
        "banned_dishes": list(profile.banned_dishes or []),
    }


async def _upsert_profile(session: AsyncSession, user_id: UUID) -> TasteProfile:
    profile = await _get_profile(session, user_id)
    if profile is None:
        profile = TasteProfile(user_id=user_id)
        session.add(profile)
        await session.flush()
    return profile


async def record_feedback(
    session: AsyncSession,
    user_id: UUID,
    task_id: UUID,
    verdict: str,
    note: str | None = None,
) -> dict[str, Any]:
    """记录一次菜品反馈，并同步归纳进口味档案。

    反馈是可选的，不填就不记——不为了数据完整而强迫用户评价每一顿，
    那样只会让人放弃打卡。
    """
    if verdict not in VALID_VERDICTS:
        raise ValueError(f"未知的反馈类型: {verdict}")

    # 口味反馈挂在任务上，任务必须属于当前用户；跨用户与不存在返回同一个错误，
    # 不把任务是否存在透给别的账号
    task = await plan_repo.task_of(session, user_id, task_id)
    if task is None:
        raise NotFound("任务不存在")
    if task.category != "meal":
        raise ValueError("只有三餐任务可以给口味反馈")

    dish_name = task.dish_name or (task.title.split("·", 1)[-1].strip() if task.title else "")
    if not dish_name:
        raise ValueError("任务缺少菜名，无法记录口味反馈")

    style = taste_memory.detect_cooking_style(dish_name)

    existing = await session.execute(
        select(DishFeedback).where(
            DishFeedback.task_id == task_id,
            DishFeedback.user_id == user_id,
        )
    )
    record = existing.scalar_one_or_none()
    if record is None:
        record = DishFeedback(
            user_id=user_id,
            task_id=task_id,
            dish_name=dish_name,
            cooking_style=style,
            verdict=verdict,
            note=note,
        )
        session.add(record)
    else:
        # 同一顿改了主意时按最新一次算，不叠加。
        # 叠加会把「先点错了又改对」变成两次互相冲突的记录
        record.verdict = verdict
        record.note = note
        record.cooking_style = style

    profile = await _upsert_profile(session, user_id)
    current = {
        "loved_dishes": dict(profile.loved_dishes or {}),
        "banned_dishes": list(profile.banned_dishes or []),
        "salty_styles": list(profile.salty_styles or []),
        "bland_styles": list(profile.bland_styles or []),
        "greasy_styles": list(profile.greasy_styles or []),
    }
    updates = taste_memory.feedback_to_profile_updates(verdict, dish_name, style)
    merged = taste_memory.merge_profile(current, updates)

    profile.loved_dishes = merged["loved_dishes"]
    profile.banned_dishes = merged["banned_dishes"]
    profile.salty_styles = merged["salty_styles"]
    profile.bland_styles = merged["bland_styles"]
    profile.greasy_styles = merged["greasy_styles"]

    await session.commit()

    log.info(
        "dish feedback recorded user=%s dish=%s verdict=%s style=%s",
        user_id,
        dish_name,
        verdict,
        style,
    )
    return {
        "dish_name": dish_name,
        "verdict": verdict,
        "cooking_style": style,
        # 告诉前端这次反馈影响了什么，用户才知道填了有用
        "affected_style": updates.get("salty_style") or updates.get("bland_style") or updates.get("greasy_style"),
    }


async def recent_eaten_dishes(session: AsyncSession, user_id: UUID, days: int = 21) -> list[str]:
    """取最近吃过的菜名，用于计算重复惩罚。

    只看打卡与反馈记录，不看计划文本：计划排了但没吃的不该算「吃过」，
    否则会误伤用户根本没入口的菜。
    """
    from datetime import datetime

    cutoff = taste_memory.recency_cutoff(days)
    result = await session.execute(
        select(DishFeedback.dish_name)
        .where(
            DishFeedback.user_id == user_id,
            DishFeedback.created_at >= cutoff,
        )
        .distinct()
    )
    return [row[0] for row in result.all() if row[0]]


async def build_generation_inputs(
    session: AsyncSession,
    user_id: UUID,
) -> tuple[dict[str, Any], list[str]]:
    """准备生成菜单需要的口味输入。

    返回 (口味档案, 可以再排的好评菜名)。
    好评菜要按权重筛一遍再交给模型：模型算不出「最近吃过要扣分」，
    把菜名整批丢给它，它会把每道都排进去。
    """
    profile = await load_profile_dict(session, user_id)
    recently = await recent_eaten_dishes(session, user_id)

    loved = profile.get("loved_dishes") or {}
    banned = set(profile.get("banned_dishes") or [])
    kept: list[str] = []
    for dish, likes in sorted(loved.items(), key=lambda item: -int(item[1])):
        if dish in banned:
            continue
        weight = taste_memory.dish_weight(
            dish,
            loved_dishes=loved,
            banned_dishes=banned,
            recently_eaten=recently,
        )
        # 只有明显高于普通菜（1.0）的才主动推荐。用户要的是「偶尔出现」，
        # 阈值压到 1.0 的话，一道菜被夸过一次就会长期占一个名额，
        # 把新菜的花样挤掉
        if weight > 1.05:
            kept.append(dish)
    # 只给模型两三个候选：给太多等于又让它反复排这几道
    return profile, kept[:3]


async def update_spice_preference(
    session: AsyncSession,
    user_id: UUID,
    text: str,
) -> str | None:
    """用户原话里出现辣度要求时，同步更新长期档案。

    这样可以形成累积：一次说「加辣」只是一次的偏好，
    几次说出来就变成了档案里的稳定偏好。
    """
    spice = taste_memory.parse_spice_request(text)
    if not spice:
        return None
    profile = await _upsert_profile(session, user_id)
    profile.spice_level = spice
    await session.commit()
    return spice