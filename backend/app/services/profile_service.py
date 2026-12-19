from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFound
from app.core.timeutil import business_today
from app.db.models import HealthProfile, MedicalHistory
from app.repositories import health as repo
from app.schemas.health import MedicalHistoryOut, ProfileOut, ProfilePatch
from app.tools.histories import (
    CUSTOM_PREFIX,
    HISTORY_CODES,
    HISTORY_OPTIONS,
    display_name,
    is_custom_code as is_custom,
)
from app.tools.metrics import SNAPSHOT_METRICS

def age_of(birth_date: date | None) -> int | None:
    if not birth_date:
        return None
    today = business_today()
    return today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))


def compute_bmi(height_cm: float | None, weight_kg: float | None) -> float | None:
    if not height_cm or not weight_kg:
        return None
    meters = height_cm / 100
    return round(weight_kg / (meters * meters), 1)


def _f(value) -> float | None:
    return float(value) if value is not None else None


async def ensure_profile(session: AsyncSession, user_id: UUID) -> HealthProfile:
    profile = await repo.profile_of(session, user_id)
    if profile:
        return profile
    profile = HealthProfile(user_id=user_id, lifestyle={})
    session.add(profile)
    try:
        # 默认档案要立刻落库，否则请求结束事务回滚，每次 GET /profiles/me 都换一个 id
        await session.commit()
    except IntegrityError:
        # 并发首次访问时另一个请求已经建好档案，回滚后直接复用那一行
        await session.rollback()
        existing = await repo.profile_of(session, user_id)
        if existing is not None:
            return existing
        raise
    return profile


async def patch_profile(session: AsyncSession, user_id: UUID, data: ProfilePatch) -> HealthProfile:
    profile = await ensure_profile(session, user_id)
    # exclude_unset 已经能区分「没传这个字段」与「传了 null」，所以下面不能再用
    # value is not None 过滤：那样会把清空生日、职业这类操作当成没传，点了保存也不生效
    changes = data.model_dump(exclude_unset=True)
    touched = False
    for field, value in changes.items():
        if field == "lifestyle":
            # 整体传 null 表示不动生活方式；子键传 null 表示把这个子键去掉
            if value is None:
                continue
            merged = dict(profile.lifestyle or {})
            for key, item in value.items():
                if item is None:
                    merged.pop(key, None)
                else:
                    merged[key] = item
            if merged != (profile.lifestyle or {}):
                profile.lifestyle = merged
                touched = True
        elif value is None:
            # 显式清空。本来就是空的不算改动，避免空保存也递增版本
            if getattr(profile, field) is not None:
                setattr(profile, field, value)
                touched = True
        else:
            setattr(profile, field, value)
            touched = True
    if profile.birth_date is not None and profile.age_years is not None:
        # 生日是更强的事实。留着对话里报的年龄，用户以后清空生日就会回退成几年前的岁数
        profile.age_years = None
        touched = True
    if touched:
        # 档案版本是历史评估快照的锚点，任何字段变动都要递增
        profile.profile_version = (profile.profile_version or 1) + 1
    # 会话依赖只负责 yield，不会在请求结束时提交，这里必须自己 commit，
    # 否则请求一结束事务被回滚，用户看到「档案已更新」但值根本没落库
    await session.commit()
    return profile


def is_custom_code(condition_code: str) -> bool:
    return is_custom(condition_code)


async def add_history(session: AsyncSession, user_id: UUID, payload) -> MedicalHistory:
    code = (payload.condition_code or "").strip()
    label = (getattr(payload, "condition_label", None) or "").strip() or None
    # 自定义条目没给 label 时，用编码本身剥掉前缀顶上，避免出现「有 code 无 name」
    if label is None and is_custom_code(code):
        label = code[len(CUSTOM_PREFIX) :] or None
    record = MedicalHistory(
        user_id=user_id,
        history_type=payload.history_type,
        condition_code=code,
        condition_label=label,
        description=payload.description,
    )
    session.add(record)
    await session.flush()
    await session.commit()
    # commit 默认过期实例属性，后面还要读 id，显式刷新一次
    await session.refresh(record)
    return record


async def delete_history(session: AsyncSession, user_id: UUID, history_id: UUID) -> None:
    row = await session.scalar(
        select(MedicalHistory).where(MedicalHistory.id == history_id, MedicalHistory.user_id == user_id)
    )
    if row is None:
        raise NotFound("既往史记录不存在")
    await session.delete(row)
    await session.commit()


async def add_histories(
    session: AsyncSession, user_id: UUID, items: list[dict[str, str]]
) -> tuple[int, int]:
    """按确认卡的选择落库既往史条目，返回 (新增条数, 移除条数)。

    item 的 key：history_type、condition_code、condition_label、resolution。
    resolution 三种：
    - normalized：用 suggested_code 顶替 condition_code，落标准编码，label 留空
    - verbatim：原样落，自定义条目保留 custom: 前缀与原话 label
    - drop：跳过
    先删后加，让「我爸有高血压，我本人没有了」这类同句翻转的最终态生效。
    """
    existing = await repo.histories_of(session, user_id)
    removed = 0
    added = 0
    for item in items:
        history_type = (item.get("history_type") or "personal").strip()
        code = (item.get("condition_code") or "").strip()
        if not code:
            continue
        resolution = item.get("resolution") or "verbatim"
        if resolution == "drop":
            continue
        target_code = code
        target_label = (item.get("condition_label") or "").strip() or None
        if resolution == "normalized":
            suggested = (item.get("suggested_code") or "").strip()
            # 没有建议值时 normalized 与 verbatim 等价，不能落一个空编码
            if suggested:
                target_code = suggested
                target_label = None
        # 同类型同编码已有则先删掉，让「说没有了」和「改口径」都只留一条
        for row in existing:
            if row.history_type == history_type and (row.condition_code or "").strip() == target_code:
                await session.delete(row)
                removed += 1
        session.add(
            MedicalHistory(
                user_id=user_id,
                history_type=history_type,
                condition_code=target_code,
                condition_label=target_label,
                description=item.get("description") or None,
            )
        )
        added += 1
    await session.flush()
    return added, removed


async def remove_histories(session: AsyncSession, user_id: UUID, items: list[dict[str, str]]) -> int:
    """按确认卡里的移除项删库，返回删掉的条数。"""
    if not items:
        return 0
    wanted = {
        ((item.get("history_type") or "personal").strip(), (item.get("condition_code") or "").strip())
        for item in items
    }
    existing = await repo.histories_of(session, user_id)
    removed = 0
    for row in existing:
        key = (row.history_type, (row.condition_code or "").strip())
        if key in wanted:
            await session.delete(row)
            removed += 1
    if removed:
        await session.flush()
    return removed


async def allergy_names(session: AsyncSession, user_id: UUID) -> list[str]:
    """返回用户当前登记的过敏源名称（既往史里 history_type=allergy 的条目）。

    过敏源既用于计划生成时排除食材，也用于对话里增删的长期记忆，所以单独给一个读取口。
    condition_code 存的是食材/过敏名称，description 可留空。
    """
    histories = await repo.histories_of(session, user_id)
    names: list[str] = []
    for item in histories:
        if item.history_type != "allergy":
            continue
        name = (item.condition_code or "").strip()
        if name and name not in names:
            names.append(name)
    return names


async def add_allergy(session: AsyncSession, user_id: UUID, name: str) -> bool:
    """追加一条过敏源。已存在同名则不重复。返回是否真的新增。"""
    name = (name or "").strip()
    if not name:
        return False
    histories = await repo.histories_of(session, user_id)
    for item in histories:
        if item.history_type == "allergy" and (item.condition_code or "").strip() == name:
            return False
    session.add(MedicalHistory(user_id=user_id, history_type="allergy", condition_code=name))
    await session.flush()
    return True


async def remove_allergy(session: AsyncSession, user_id: UUID, name: str) -> bool:
    """删除匹配的过敏源条目（按名称精确匹配）。返回是否删到了东西。"""
    name = (name or "").strip()
    if not name:
        return False
    histories = await repo.histories_of(session, user_id)
    removed = False
    for item in histories:
        if item.history_type == "allergy" and (item.condition_code or "").strip() == name:
            await session.delete(item)
            removed = True
    if removed:
        await session.flush()
    return removed


async def get_profile(session: AsyncSession, user_id: UUID) -> ProfileOut:
    profile = await ensure_profile(session, user_id)
    histories = await repo.histories_of(session, user_id)
    return ProfileOut(
        id=profile.id,
        birth_date=profile.birth_date,
        age=age_of(profile.birth_date) or profile.age_years,
        age_years=profile.age_years,
        sex=profile.sex,
        height_cm=_f(profile.height_cm),
        weight_kg=_f(profile.weight_kg),
        bmi=compute_bmi(_f(profile.height_cm), _f(profile.weight_kg)),
        waist_cm=_f(profile.waist_cm),
        occupation=profile.occupation,
        lifestyle=profile.lifestyle or {},
        profile_version=profile.profile_version,
        medical_histories=[MedicalHistoryOut.model_validate(item) for item in histories],
    )


async def build_snapshot(session: AsyncSession, user_id: UUID) -> tuple[dict[str, Any], int]:
    profile = await ensure_profile(session, user_id)
    metrics = await repo.latest_metrics(session, user_id, SNAPSHOT_METRICS)
    histories = await repo.histories_of(session, user_id)
    lifestyle = profile.lifestyle or {}

    snapshot: dict[str, Any] = {
        "age": age_of(profile.birth_date) or profile.age_years,
        "sex": profile.sex,
        "height_cm": _f(profile.height_cm),
        "weight_kg": _f(profile.weight_kg),
        "waist_cm": _f(profile.waist_cm),
    }

    for code in SNAPSHOT_METRICS:
        record = metrics.get(code)
        if record is None:
            continue
        snapshot[code] = float(record.value)
        if code == "fasting_glucose":
            snapshot["glucose_fasting_confirmed"] = bool((record.measurement_context or {}).get("fasting"))

    # 最近一次测量比档案里的旧值更可信，只在没有记录时回落到档案
    if snapshot.get("waist_cm") is None and "waist_cm" in metrics:
        snapshot["waist_cm"] = float(metrics["waist_cm"].value)

    snapshot["bmi"] = compute_bmi(snapshot.get("height_cm"), snapshot.get("weight_kg"))

    personal = {h.condition_code for h in histories if h.history_type == "personal"}
    family = {h.condition_code for h in histories if h.history_type == "family"}
    snapshot["cvd_history"] = bool(personal & {"chd", "stroke", "cvd"})
    snapshot["cvd_family_history"] = "cvd" in family or "chd" in family
    # 过敏源透出到快照，计划生成时据此排除食材
    snapshot["allergies"] = [h.condition_code for h in histories if h.history_type == "allergy" and h.condition_code]

    keys = (
        "sleep_hours",
        "sleep_latency_min",
        "apnea_suspected",
        "daytime_sleepiness",
        "phq2_score",
        "phq9_score",
        "stress_level",
        "function_impaired",
        "exercise_days",
        "sedentary_hours",
        "smoking_status",
        "drinking_frequency",
        "salt_intake_high",
        "sugary_drinks_daily",
        "vegetable_servings",
    )
    for key in keys:
        snapshot.setdefault(key, lifestyle.get(key))

    return snapshot, profile.profile_version
