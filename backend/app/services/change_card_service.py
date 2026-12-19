"""对话里的修改记录卡。

计划改一版、档案纠一次，用户都需要在对话里看到「改了什么」，而不是只有一张
待确认卡，确认完就什么都不剩。这里把每次变更算成一份快照，落成一条
`message_type='change_card'` 的会话消息；前端按 meta 画卡片，不依赖再查接口。

为什么存快照而不是存版本 id 让前端现算：旧草稿会被 `_cancel_old_drafts` 标成
cancelled，任务也可能被删。事后去对比，看到的已经不是当时那一版。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, ConversationMessage, HealthPlanVersion, PlanTask
from app.repositories import plan as plan_repo
from app.services import conversation_service

CHANGE_CARD_TYPE = "change_card"

# 卡片里最多摆几条明细。一版计划可能有几十处改动，全塞进消息会把聊天记录撑爆，
# 剩下的用「等 N 处」交代，想看全部去计划页
MAX_ITEMS = 8

FIELD_LABELS: dict[str, str] = {
    "age": "年龄",
    "height_cm": "身高",
    "weight_kg": "体重",
    "waist_cm": "腰围",
    "sleep_hours": "睡眠时长",
    "sleep_latency_min": "入睡耗时",
    "exercise_days": "每周运动天数",
    "sedentary_hours": "久坐时长",
    "systolic_bp": "收缩压",
    "diastolic_bp": "舒张压",
    "fasting_glucose": "空腹血糖",
}

FIELD_UNITS: dict[str, str] = {
    "height_cm": "cm",
    "weight_kg": "kg",
    "waist_cm": "cm",
    "sleep_hours": "小时",
    "sleep_latency_min": "分钟",
    "exercise_days": "天",
    "sedentary_hours": "小时",
    "systolic_bp": "mmHg",
    "diastolic_bp": "mmHg",
    "fasting_glucose": "mmol/L",
}

CATEGORY_LABELS: dict[str, str] = {
    "monitoring": "监测",
    "diet": "饮食",
    "meal": "三餐",
    "sleep": "睡眠",
    "mental": "心理",
    "exercise": "运动",
    "lifestyle": "生活方式",
}

MEAL_SLOT_BY_TIME = {"07:30": "早餐", "12:00": "午餐", "18:30": "晚餐"}


def _jsonable(value: Any) -> Any:
    """把落库取出来的值转成能进 JSON 列的类型。

    档案表的体重、身高是 Numeric，取出来是 Decimal；任务日期是 date。
    meta 是 Json 列，直接塞进去会在 INSERT 时抛「Decimal is not JSON serializable」。
    """
    if isinstance(value, Decimal):
        # 去掉无意义的尾零：88.0 显示成 88 比 88.0 干净
        numeric = float(value)
        return int(numeric) if numeric.is_integer() else numeric
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _slot_label(task: PlanTask) -> str:
    if task.category == "meal":
        return MEAL_SLOT_BY_TIME.get(task.scheduled_time or "", "三餐")
    return CATEGORY_LABELS.get(task.category, task.category)


def _task_key(task: PlanTask) -> tuple[str, str, str]:
    """一条任务在同一份计划里的位置：日期 + 时间 + 分类。

    版本重建时任务 id 全换，只能按位置配对。三餐同一时间的早中晚各一条，
    分类相同但时间不同，所以时间必须进 key，否则三条会互相覆盖。

    注意这个 key 的局限：只改时间时 key 会变，diff 会把它算成「删一条加一条」。
    这个副作用由 diff_tasks 里的 time_changed 分支抵消（按标题配回同一任务）。
    """
    return (task.scheduled_date.isoformat(), task.scheduled_time or "", task.category)


def _merge_similar(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把同槽位、同前后值的条目合并成一行。

    隔天任务被删会连着出现「12/13 移除 晨起称重」「12/15 移除 晨起称重」……
    日期不同但是同一件事，逐条列出来像 bug。合并后带一个 dates 数组，
    前端显示「12/13 等 4 天」。
    """
    grouped: dict[tuple, dict[str, Any]] = {}
    order: list[tuple] = []
    for item in items:
        key = (item.get("slot"), item.get("before"), item.get("after"))
        if key not in grouped:
            grouped[key] = {**item, "dates": [item.get("date")]}
            order.append(key)
        else:
            grouped[key]["dates"].append(item.get("date"))
    merged = []
    for key in order:
        row = grouped[key]
        dates = [item for item in row["dates"] if item]
        row["dates"] = dates
        row["date"] = dates[0] if dates else row.get("date")
        row["day_count"] = len(dates)
        merged.append(row)
    return merged


def _title_key(task: PlanTask) -> tuple[str, str, str]:
    """按「日期 + 分类 + 标题」配对，用于识别同一条任务的时间改动。"""
    return (task.scheduled_date.isoformat(), task.category, task.title)


def diff_tasks(old_tasks: list[PlanTask], new_tasks: list[PlanTask]) -> dict[str, Any]:
    old_map = {_task_key(task): task for task in old_tasks}
    new_map = {_task_key(task): task for task in new_tasks}

    # 时间改动单独识别：标题没变、时间变了，说明是同一任务改了时间。
    # 不单独处理的话，这类改动会落进 added + removed 两个桶，
    # 用户看到的是「删了一条又加了一条」，误以为任务被删了
    old_by_title = {_title_key(task): task for task in old_tasks}
    old_by_id = {task.id: task for task in old_tasks}
    time_changed: list[dict[str, Any]] = []
    # 先收集要摘掉的 key，遍历结束后再删。边遍历边改字典会抛
    # RuntimeError: dictionary changed size during iteration
    matched: list[tuple[tuple[str, str, str], str]] = []
    for key, task in new_map.items():
        if old_map.get(key) is not None:
            continue
        twin = old_by_title.get(_title_key(task))
        if twin is None or twin.scheduled_time == task.scheduled_time:
            continue
        time_changed.append(
            {
                "date": task.scheduled_date.isoformat(),
                "slot": _slot_label(task),
                "title": task.title,
                "before": twin.scheduled_time or "",
                "after": task.scheduled_time or "",
            }
        )
        matched.append((key, _task_key(twin)))
    # 已归入时间改动的这一对，从新增/删除里摘掉，避免重复计数
    for new_key, old_key in matched:
        new_map.pop(new_key, None)
        old_map.pop(old_key, None)

    changed: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    # 三餐单独计数：每次重排都会重新生成菜名，逐条列出来会把真正的结构调整淹掉。
    # 用户关心「每天少了两项」，不关心「周三的青菜换成了木耳」
    meal_changed = 0
    meal_added = 0
    meal_removed = 0

    for key, task in new_map.items():
        previous = old_map.get(key)
        if previous is None:
            if task.category == "meal":
                meal_added += 1
                continue
            added.append(
                {
                    "date": task.scheduled_date.isoformat(),
                    "slot": _slot_label(task),
                    "after": task.title,
                }
            )
        elif previous.title != task.title:
            if task.category == "meal":
                meal_changed += 1
                continue
            changed.append(
                {
                    "date": task.scheduled_date.isoformat(),
                    "slot": _slot_label(task),
                    "before": previous.title,
                    "after": task.title,
                }
            )
    for key, task in old_map.items():
        if key not in new_map:
            if task.category == "meal":
                meal_removed += 1
                continue
            removed.append(
                {
                    "date": task.scheduled_date.isoformat(),
                    "slot": _slot_label(task),
                    "before": task.title,
                }
            )

    # 变更明细按日期排序，同一天内先改后增再删，读起来跟日历顺序一致
    changed.sort(key=lambda item: (item["date"], item["slot"]))
    added.sort(key=lambda item: (item["date"], item["slot"]))
    removed.sort(key=lambda item: (item["date"], item["slot"]))
    merged_changed = _merge_similar(changed + time_changed)
    merged_added = _merge_similar(added)
    merged_removed = _merge_similar(removed)
    items = merged_changed + merged_added + merged_removed
    # 计数只算非三餐。三餐单独汇总一行，混进来会让用户以为有十几处监测任务被改了，
    # 实际只是每天换了个菜
    # 计数按「合并后的行数」算，不按原始条数：同一条任务改 4 天，
    # 用户看到的是 1 处改动，文案却写「4 处结构调整」，点开只有一条，对不上
    structural = len(items)
    meal_total = meal_changed + meal_added + meal_removed
    return {
        "counts": {
            "changed": len(merged_changed),
            "added": len(merged_added),
            "removed": len(merged_removed),
        },
        "total": structural + meal_total,
        # 合并后实际要画几行。前端据此判断「还有几处」，不能用 total：
        # 隔天任务合并后行数会少很多，三餐也不进明细
        "detail_total": len(items),
        "items": items[:MAX_ITEMS],
        "structural": structural,
        "meal_summary": {
            "changed": meal_changed,
            "added": meal_added,
            "removed": meal_removed,
        },
    }


async def _tasks_of_version(session: AsyncSession, version_id: UUID | None) -> list[PlanTask]:
    if version_id is None:
        return []
    rows = await session.scalars(
        select(PlanTask).where(PlanTask.plan_version_id == version_id).order_by(PlanTask.scheduled_date)
    )
    return list(rows)


async def _version_no(session: AsyncSession, version_id: UUID | None) -> int | None:
    if version_id is None:
        return None
    version = await session.get(HealthPlanVersion, version_id)
    return version.version_no if version else None


def _describe_meal_change(summary: dict[str, int]) -> str:
    parts = []
    if summary.get("changed"):
        parts.append(f"{summary['changed']} 餐换菜")
    if summary.get("added"):
        parts.append(f"新增 {summary['added']} 餐")
    if summary.get("removed"):
        parts.append(f"删除 {summary['removed']} 餐")
    return "、".join(parts)


async def record_plan_change(
    session: AsyncSession,
    conversation: Conversation,
    plan_id: UUID,
    old_version_id: UUID | None,
    new_version_id: UUID,
    reason: str,
) -> ConversationMessage | None:
    """记一条计划改动卡。同一版本只记一次，重复调用直接跳过。

    `_save_plan` 与 `_enrich_interrupt` 都可能触达落库，无法保证只走一条路，
    所以幂等放在这里而不是靠调用方自觉。
    """
    existing = await find_plan_change(session, conversation.id, new_version_id)
    if existing is not None:
        return None

    # 新版本一落库，上一版的卡就不能再挂着「待确认」——那一版已经被顶掉了。
    # 用户回看时能看到「已替换」，不会以为还有两张卡等着点
    if old_version_id is not None:
        await update_status_by_version(session, conversation.user_id, old_version_id, "superseded")

    plan = await plan_repo.plan_of(session, conversation.user_id, plan_id)
    if plan is None:
        return None
    old_tasks = await _tasks_of_version(session, old_version_id)
    new_tasks = await _tasks_of_version(session, new_version_id)
    diff = diff_tasks(old_tasks, new_tasks)
    from_no = await _version_no(session, old_version_id)
    to_no = await _version_no(session, new_version_id)

    action = "created" if old_version_id is None else "revised"
    meal_note = _describe_meal_change(diff["meal_summary"])
    if action == "created":
        content = f"计划已生成：{plan.title}，共 {len(new_tasks)} 项任务"
    elif diff["total"]:
        parts = []
        if diff["structural"]:
            parts.append(f"{diff['structural']} 处结构调整")
        if meal_note:
            parts.append(meal_note)
        detail = "，".join(parts) or f"{diff['total']} 处改动"
        content = f"计划已修改：v{from_no} → v{to_no}，{detail}"
    else:
        content = f"计划已更新：v{from_no} → v{to_no}，任务内容没有变化"

    meta: dict[str, Any] = {
        "kind": "plan_change",
        "action": action,
        "plan_id": str(plan_id),
        "plan_title": plan.title,
        "from_version_id": str(old_version_id) if old_version_id else None,
        "to_version_id": str(new_version_id),
        "from_version": from_no,
        "to_version": to_no,
        "reason": reason,
        "duration_days": plan.duration_days,
        "task_count": len(new_tasks),
        "counts": diff["counts"],
        "total": diff["total"],
        "detail_total": diff["detail_total"],
        "structural": diff["structural"],
        "items": diff["items"],
        "meal_summary": diff["meal_summary"],
        "status": "pending",
    }
    return await conversation_service.add_message(
        session,
        conversation,
        "assistant",
        content,
        message_type=CHANGE_CARD_TYPE,
        meta=meta,
    )


async def record_answer_revision(
    session: AsyncSession,
    conversation: Conversation,
    changes: list[dict[str, Any]],
) -> ConversationMessage | None:
    """记一条档案更正卡。只带真正改动的字段，没变的不写。"""
    if not changes:
        return None
    items = [
        {
            "field": item["field"],
            "label": FIELD_LABELS.get(item["field"], item["field"]),
            "before": _jsonable(item.get("before")),
            "after": _jsonable(item.get("after")),
            "unit": FIELD_UNITS.get(item["field"], ""),
        }
        for item in changes
    ]
    content = "档案已更正：" + "、".join(f"{item['label']} {item['before']} → {item['after']}" for item in items)
    return await conversation_service.add_message(
        session,
        conversation,
        "assistant",
        content,
        message_type=CHANGE_CARD_TYPE,
        meta={"kind": "answer_revision", "items": items, "total": len(items), "status": "done"},
    )


async def find_plan_change(
    session: AsyncSession, conversation_id: UUID, version_id: UUID
) -> ConversationMessage | None:
    rows = await session.scalars(
        select(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.message_type == CHANGE_CARD_TYPE,
        )
        .order_by(ConversationMessage.created_at.desc())
    )
    for row in rows:
        meta = row.meta or {}
        if meta.get("kind") == "plan_change" and str(meta.get("to_version_id")) == str(version_id):
            return row
    return None


async def update_plan_change_status(
    session: AsyncSession, conversation_id: UUID, version_id: UUID, status: str
) -> None:
    """计划被确认或放弃后，把对应卡片的状态改掉，用户回看时知道那一版最后怎么了。"""
    rows = await session.scalars(
        select(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.message_type == CHANGE_CARD_TYPE,
        )
        .order_by(ConversationMessage.created_at.desc())
    )
    for row in rows:
        meta = row.meta or {}
        if meta.get("kind") == "plan_change" and str(meta.get("to_version_id")) == str(version_id):
            row.meta = {**meta, "status": status}
            return


async def update_status_by_version(session: AsyncSession, user_id: UUID, version_id: UUID, status: str) -> None:
    """按版本找卡片，不要求知道会话 id。

    计划页的确认 / 放弃走 REST，服务层拿不到 conversation。卡片本身按 user_id
    与 to_version_id 能唯一命中，扫一遍这个用户的卡片就够了（数量本来就少）。
    """
    rows = await session.scalars(
        select(ConversationMessage).where(
            ConversationMessage.user_id == user_id,
            ConversationMessage.message_type == CHANGE_CARD_TYPE,
        )
    )
    for row in rows:
        meta = row.meta or {}
        if meta.get("kind") == "plan_change" and str(meta.get("to_version_id")) == str(version_id):
            row.meta = {**meta, "status": status}
            return
