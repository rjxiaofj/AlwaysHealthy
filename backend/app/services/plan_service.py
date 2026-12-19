import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import business_today
from app.core.exceptions import Conflict, IllegalPlan, InvalidHealthData, NotFound
from app.db.models import (
    HealthPlan,
    HealthPlanVersion,
    PlanAdjustmentRecord,
    PlanTask,
    TaskCheckin,
)
from app.repositories import plan as repo
from app.tools import plan_validator

MAX_DURATION = 30
MIN_DURATION = 7

# 主列表不展示的计划状态。已取消的计划按用户口径「留一个地方展示」，
# 用 include_cancelled=true 单独取出来放进折叠的历史区
HIDDEN_PLAN_STATUSES = ("cancelled", "archived", "completed", "superseded")


async def persist_draft(
    session: AsyncSession,
    user_id: UUID,
    draft: dict[str, Any],
    assessment_id: UUID | None,
) -> HealthPlan:
    duration = int(draft["duration_days"])
    if not MIN_DURATION <= duration <= MAX_DURATION:
        raise IllegalPlan("计划周期必须在 7 到 30 天之间")
    start = draft["start_date"] if isinstance(draft["start_date"], date) else date.fromisoformat(draft["start_date"])

    plan = HealthPlan(
        user_id=user_id,
        assessment_id=assessment_id,
        title=draft["title"],
        duration_days=duration,
        start_date=start,
        end_date=start + timedelta(days=duration - 1),
        status="pending_review",
    )
    session.add(plan)
    await session.flush()

    version = HealthPlanVersion(
        plan_id=plan.id,
        version_no=1,
        change_reason="首次生成",
        plan_content={
            "goal": draft.get("goal", ""),
            "cautions": draft.get("cautions", []),
            "basis": draft.get("basis", []),
            "dimensions": draft.get("dimensions", []),
        },
        status="draft",
    )
    session.add(version)
    await session.flush()

    for item in draft.get("tasks", []):
        session.add(
            PlanTask(
                plan_version_id=version.id,
                title=item["title"],
                category=item.get("category", "lifestyle"),
                description=item.get("description"),
                scheduled_date=item["scheduled_date"],
                scheduled_time=item.get("scheduled_time"),
                frequency=item.get("frequency"),
                duration_minutes=item.get("duration_minutes"),
                completion_criteria=item["completion_criteria"],
                checkin_type=item.get("checkin_type", "boolean"),
                # 口味标签与纯菜名要落库，卡片显示与口味反馈都依赖它们
                taste=item.get("taste"),
                dish_name=item.get("dish_name"),
                reminder_enabled=True,
            )
        )

    plan.current_version_id = version.id
    await session.commit()
    return plan


async def approve(session: AsyncSession, user_id: UUID, plan_id: UUID, version_id: UUID) -> HealthPlan:
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    if plan.status not in ("pending_review", "active"):
        raise Conflict("当前计划状态不允许确认")
    version = await repo.version_of(session, plan_id, version_id)
    if version is None:
        raise NotFound("计划版本不存在")
    if version.status not in ("draft", "pending_review"):
        raise Conflict("该版本已处理，不能重复确认")

    # 确认是草稿生效的最后一道门：用已落库的任务重建结构重新校验，
    # 防止绕过生成节点直接改库或残留的非法任务被放行
    validation = plan_validator.validate(
        {
            "duration_days": plan.duration_days,
            "start_date": plan.start_date,
            "end_date": plan.end_date,
            "tasks": [
                {
                    "title": task.title,
                    "description": task.description or "",
                    "completion_criteria": task.completion_criteria,
                    "scheduled_date": task.scheduled_date,
                }
                for task in await repo.tasks_of(session, version.id)
            ],
        }
    )
    if not validation["ok"]:
        raise IllegalPlan("；".join(validation["errors"]))

    others = await session.scalars(
        select(HealthPlan).where(
            HealthPlan.user_id == user_id,
            HealthPlan.status == "active",
            HealthPlan.id != plan.id,
        )
    )
    for other in others:
        other.status = "superseded"
        # 计划被顶替时版本状态要一起收敛，否则详情页会显示一个已失效的 active 版本
        if other.current_version_id:
            stale = await repo.version_of(session, other.id, other.current_version_id)
            if stale and stale.status == "active":
                stale.status = "superseded"

    if plan.current_version_id and plan.current_version_id != version.id:
        previous = await repo.version_of(session, plan.id, plan.current_version_id)
        if previous and previous.status == "active":
            previous.status = "superseded"

    now = datetime.now(UTC)
    version.status = "active"
    version.approved_at = now
    plan.current_version_id = version.id
    plan.status = "active"

    pending_adjust = await session.scalar(
        select(PlanAdjustmentRecord).where(
            PlanAdjustmentRecord.plan_id == plan.id,
            PlanAdjustmentRecord.new_version_id == version.id,
            PlanAdjustmentRecord.approval_status == "pending",
        )
    )
    if pending_adjust:
        pending_adjust.approval_status = "approved"
        pending_adjust.confirmed_at = now

    await session.commit()
    return plan


async def reject_version(session: AsyncSession, user_id: UUID, plan_id: UUID, version_id: UUID) -> str:
    """否掉一个草稿版本。两种来源不同处理：

    初次计划的草稿被否，计划本身也不成立，直接取消；调整产生的草稿被否，
    只作废这一版，计划继续用原来的生效版本，用户不会因为试了一次调整丢掉整个计划。
    """
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    version = await repo.version_of(session, plan_id, version_id)
    if version is None:
        raise NotFound("计划版本不存在")
    if version.status != "draft":
        raise Conflict("只有草稿版本可以拒绝")

    pending_adjust = await session.scalar(
        select(PlanAdjustmentRecord).where(
            PlanAdjustmentRecord.plan_id == plan.id,
            PlanAdjustmentRecord.new_version_id == version.id,
            PlanAdjustmentRecord.approval_status == "pending",
        )
    )
    version.status = "cancelled"
    if pending_adjust:
        pending_adjust.approval_status = "rejected"
        pending_adjust.confirmed_at = datetime.now(UTC)

    # 判断依据是计划有没有生效过，不是有没有调整记录：pending_review 的计划
    # 可能被改过好几版，每版都会留调整记录，但一直没有生效版本可退回
    if plan.status == "pending_review":
        plan.status = "cancelled"
        await session.commit()
        return "计划已取消"

    await session.commit()
    return "调整已作废，计划仍是原来的版本"


async def _cancel_old_drafts(session: AsyncSession, plan_id: UUID) -> None:
    """作废同一计划下所有旧草稿，连带把它对应的调整记录置 rejected。

    同一计划同一时间只允许一个待确认草稿。旧草稿留着会一直挂在计划页，
    用户点一下就能把刚改出来的新版本顶回旧版。
    """
    now = datetime.now(UTC)
    for old in await repo.versions_of(session, plan_id):
        if old.status != "draft":
            continue
        old.status = "cancelled"
        pending = await session.scalar(
            select(PlanAdjustmentRecord).where(
                PlanAdjustmentRecord.plan_id == plan_id,
                PlanAdjustmentRecord.new_version_id == old.id,
                PlanAdjustmentRecord.approval_status == "pending",
            )
        )
        if pending:
            pending.approval_status = "rejected"
            pending.confirmed_at = now


async def adjust(session: AsyncSession, user_id: UUID, plan_id: UUID, reason: str) -> HealthPlanVersion:
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    if plan.status not in ("active", "pending_review"):
        raise Conflict("当前计划状态不允许调整")

    await _cancel_old_drafts(session, plan.id)
    base = await repo.version_of(session, plan.id, plan.current_version_id) if plan.current_version_id else None
    version_no = await repo.next_version_no(session, plan.id)
    version = HealthPlanVersion(
        plan_id=plan.id,
        version_no=version_no,
        change_reason=reason,
        plan_content=base.plan_content if base else {},
        status="draft",
    )
    session.add(version)
    await session.flush()

    # 任务结构随版本复制，日期沿用当前周期，改期由后续调整接口处理
    if base:
        for task in await repo.tasks_of(session, base.id):
            session.add(
                PlanTask(
                    plan_version_id=version.id,
                    title=task.title,
                    category=task.category,
                    description=task.description,
                    scheduled_date=task.scheduled_date,
                    scheduled_time=task.scheduled_time,
                    frequency=task.frequency,
                    duration_minutes=task.duration_minutes,
                    completion_criteria=task.completion_criteria,
                    checkin_type=task.checkin_type,
                    taste=task.taste,
                    dish_name=task.dish_name,
                    # 沿用原任务的开关，调整版本不该把用户关掉的提醒又打开
                    reminder_enabled=task.reminder_enabled,
                )
            )

    session.add(
        PlanAdjustmentRecord(
            plan_id=plan.id,
            old_version_id=base.id if base else None,
            new_version_id=version.id,
            adjustment_reason=reason,
            approval_status="pending",
        )
    )
    if plan.status == "pending_review":
        # 初次计划还没确认时再调整，current_version_id 原来指向旧草稿，
        # 旧草稿被作废后要让计划指向新草稿，否则详情页读的是一个已作废版本
        plan.current_version_id = version.id
    await session.commit()
    return version


async def shift(
    session: AsyncSession,
    user_id: UUID,
    plan_id: UUID,
    new_start: date,
    reason: str,
) -> HealthPlanVersion:
    """整体平移计划日期。只在计划没开始、当前版本没打卡时允许。"""
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    if plan.status != "active":
        raise Conflict("当前计划状态不允许改期")

    today = business_today()
    if new_start < today:
        raise InvalidHealthData("新的开始日期不能早于今天")
    if plan.start_date < today:
        # 已经开始就有打卡和已完成任务，整体挪会把这些记录对到不存在的任务上
        raise Conflict("计划已经开始，不能整体改期，请逐条调整任务日期")

    delta = (new_start - plan.start_date).days
    if delta == 0:
        raise InvalidHealthData("新的开始日期与当前一致")

    base = await repo.version_of(session, plan.id, plan.current_version_id) if plan.current_version_id else None
    if base is not None and await repo.checkin_count_of_version(session, base.id) > 0:
        raise Conflict("当前版本已有打卡记录，不能整体改期")

    note = reason.strip()[:200] if reason and reason.strip() else f"整体改期 {delta} 天"
    version_no = await repo.next_version_no(session, plan.id)
    version = HealthPlanVersion(
        plan_id=plan.id,
        version_no=version_no,
        change_reason=note,
        plan_content=base.plan_content if base else {},
        status="active",
    )
    session.add(version)
    await session.flush()

    if base:
        for task in await repo.tasks_of(session, base.id):
            session.add(
                PlanTask(
                    plan_version_id=version.id,
                    title=task.title,
                    category=task.category,
                    description=task.description,
                    scheduled_date=task.scheduled_date + timedelta(days=delta),
                    scheduled_time=task.scheduled_time,
                    frequency=task.frequency,
                    duration_minutes=task.duration_minutes,
                    completion_criteria=task.completion_criteria,
                    checkin_type=task.checkin_type,
                    taste=task.taste,
                    dish_name=task.dish_name,
                    # 沿用原任务的开关，调整版本不该把用户关掉的提醒又打开
                    reminder_enabled=task.reminder_enabled,
                )
            )
        base.status = "superseded"

    plan.start_date = new_start
    plan.end_date = plan.end_date + timedelta(days=delta)
    plan.current_version_id = version.id

    session.add(
        PlanAdjustmentRecord(
            plan_id=plan.id,
            old_version_id=base.id if base else None,
            new_version_id=version.id,
            adjustment_reason=note,
            approval_status="approved",
            confirmed_at=datetime.now(UTC),
        )
    )
    await session.commit()
    return version


def _is_auto_title(title: str) -> bool:
    """判断标题是不是系统自动生成的「N天健康管理计划」。"""
    return bool(re.fullmatch(r"\d+天健康管理计划", (title or "").strip()))


# 自定义标题后面的周期后缀：「我的增肌计划（14天）」「备赛期(7天)」。
# 全角与半角括号、中间有没有空格都要认，否则同一个标题会叠出两个后缀
_TITLE_SUFFIX = re.compile(r"\s*[（(]\s*\d+\s*天\s*[）)]\s*$")


def sync_duration_to_title(title: str, new_duration: int) -> str:
    """让标题带上与实际周期一致的周期。

    自动标题直接改成「N天健康管理计划」；用户自定义的名称保留原名，
    在后面补一个「（N天）」后缀——用户起的名字比系统格式重要，
    但他也需要一眼看出这份计划是几天。

    已经有后缀的要把旧值换掉，不能在后面再叠一个：
    「我的计划（7天）」改成 14 天时必须变成「我的计划（14天）」，
    而不是「我的计划（7天）（14天）」。
    """
    raw = (title or "").strip()
    if not raw:
        return f"{new_duration}天健康管理计划"
    if _is_auto_title(raw):
        return f"{new_duration}天健康管理计划"
    # 先剥掉旧后缀，再统一加新后缀，避免重复叠加
    base = _TITLE_SUFFIX.sub("", raw).rstrip()
    if not base:
        return f"{new_duration}天健康管理计划"
    return f"{base}（{new_duration}天）"


async def revise_draft(
    session: AsyncSession,
    user_id: UUID,
    plan_id: UUID,
    draft: dict[str, Any],
    reason: str,
) -> HealthPlanVersion:
    """用户要求修改时生成新版本草稿，旧草稿作废，不覆盖历史。"""
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")

    # 周期变了要同步改标题、天数与结束日期。
    # 原先 revise_draft 只写版本内容，plan.title 一直是首次生成时那个
    # 「7天健康管理计划」，用户把周期改成 14 天后标题还写着 7 天。
    # 只按「N天健康管理计划」这种自动生成的标题改写，
    # 用户自己改过名的标题不能被覆盖掉
    draft_duration = draft.get("duration_days")
    if draft_duration:
        new_duration = int(draft_duration)
        if MIN_DURATION <= new_duration <= MAX_DURATION and new_duration != plan.duration_days:
            plan.duration_days = new_duration
            plan.end_date = plan.start_date + timedelta(days=new_duration - 1)
            # 自动标题直接改名；自定义标题保留原名、只换周期后缀
            plan.title = sync_duration_to_title(plan.title, new_duration)

    # 同一计划只能有一个待确认草稿。旧草稿不收敛会一直挂在计划页，
    # 用户点一下就能把刚改回来的新版本顶回去。
    await _cancel_old_drafts(session, plan.id)

    version_no = await repo.next_version_no(session, plan.id)
    version = HealthPlanVersion(
        plan_id=plan.id,
        version_no=version_no,
        change_reason=reason[:200],
        plan_content={
            "goal": draft.get("goal", ""),
            "cautions": draft.get("cautions", []),
            "basis": draft.get("basis", []),
            "dimensions": draft.get("dimensions", []),
        },
        status="draft",
    )
    session.add(version)
    await session.flush()

    for item in draft.get("tasks", []):
        session.add(
            PlanTask(
                plan_version_id=version.id,
                title=item["title"],
                category=item.get("category", "lifestyle"),
                description=item.get("description"),
                scheduled_date=item["scheduled_date"],
                scheduled_time=item.get("scheduled_time"),
                frequency=item.get("frequency"),
                duration_minutes=item.get("duration_minutes"),
                completion_criteria=item["completion_criteria"],
                checkin_type=item.get("checkin_type", "boolean"),
                # 口味标签与纯菜名要落库，卡片显示与口味反馈都依赖它们
                taste=item.get("taste"),
                dish_name=item.get("dish_name"),
                reminder_enabled=True,
            )
        )
    if plan.status == "pending_review":
        # 初次计划还没确认时连续修改，current_version_id 原来指向刚被作废的旧草稿。
        # 计划还没生效，不存在「正在用的版本」，跟着指向最新草稿才读得到任务
        plan.current_version_id = version.id
    await session.commit()
    return version


# 可以补打卡的计划状态。completed 也在里面：计划到期后 close_expired 会把它置成
# completed，原来只认 active，导致周期最后一天过了零点就再也补不上，用户丢的记录是真的执行过。
# 但补打只允许落在计划周期内的某一天，且不能是未来——过期不等于可以随便补到明天
CHECKIN_PLAN_STATUSES = ("active", "completed")


async def checkin(session: AsyncSession, user_id: UUID, task_id: UUID, payload) -> TaskCheckin:
    task = await repo.task_of(session, user_id, task_id)
    if task is None:
        raise NotFound("任务不存在")

    plan = await session.scalar(
        select(HealthPlan)
        .join(HealthPlanVersion, HealthPlanVersion.plan_id == HealthPlan.id)
        .where(HealthPlanVersion.id == task.plan_version_id, HealthPlan.user_id == user_id)
    )
    if plan is None or plan.status not in CHECKIN_PLAN_STATUSES or plan.current_version_id != task.plan_version_id:
        raise Conflict("计划未生效或该任务属于历史版本，不能打卡")

    # 补打卡的落点：默认就记在这条任务真正排到的那一天。
    # 原来不传就是今天，隔天补打昨天的任务会记成今天，打卡地图上昨天仍是 0、
    # 今天平白多出一条。显式传日期仍按传入值处理，兼容批量补录的场景
    checkin_date = payload.checkin_date or task.scheduled_date
    if not plan.start_date <= checkin_date <= plan.end_date:
        raise IllegalPlan("打卡日期不在计划周期内")
    # 不能提前给还没到的日子打卡：完成是一个发生在过去或当下的动作，
    # 允许打未来的卡等于伪造执行记录，完成率与报告都会失真。
    # 两个都要拦：checkin_date 是这次打卡声明的日期，scheduled_date 是任务本身排到的日子。
    # 前端给未来任务提交时不传 checkin_date，默认就成了今天，只看 checkin_date 会漏掉。
    if checkin_date > business_today() or task.scheduled_date > business_today():
        raise Conflict("还没到这一天，不能提前打卡")

    record = await repo.checkin_of(session, task_id, checkin_date)
    if record:
        # 同一天重复提交按更新处理，不新增记录
        record.status = payload.status
        record.feedback = payload.feedback
        record.checkin_at = datetime.now(UTC)
        task.status = payload.status
        await session.commit()
        return record

    record = TaskCheckin(
        task_id=task_id,
        user_id=user_id,
        status=payload.status,
        feedback=payload.feedback,
        checkin_date=checkin_date,
        idempotency_key=payload.idempotency_key,
    )
    session.add(record)
    task.status = payload.status
    try:
        await session.commit()
    except IntegrityError:
        # 并发点两次会同时查到没有记录、同时插入，后到的撞 uq_checkin_per_day。
        # 回滚后回查已经落库的那行，按更新处理，不能把唯一键错误漏成 500
        await session.rollback()
        record = await repo.checkin_of(session, task_id, checkin_date)
        if record is None:
            raise
        record.status = payload.status
        record.feedback = payload.feedback
        record.checkin_at = datetime.now(UTC)
        current = await repo.task_of(session, user_id, task_id)
        if current is not None:
            current.status = payload.status
        await session.commit()
    return record


async def patch_task(session: AsyncSession, user_id: UUID, task_id: UUID, payload) -> PlanTask:
    # 改日期要连带校验版本与周期，先把任务连同计划取出来，只改时间与开关时也用同一份
    found = await repo.task_with_plan(session, user_id, task_id)
    if found is None:
        raise NotFound("任务不存在")
    task, plan, version = found
    # 改时间、改提醒开关、改日期都是写操作，统一先校验是当前版本且计划可编辑；
    # 只在改日期时校验会让历史任务/已取消计划还能被改时间和开关
    if (
        "scheduled_time" in payload.model_fields_set
        or payload.reminder_enabled is not None
        or payload.scheduled_date is not None
    ):
        if plan.current_version_id != version.id:
            raise Conflict("旧版本任务不能再调整，请到当前版本操作")
        if plan.status not in ("active", "pending_review"):
            raise Conflict("当前计划状态不允许调整任务")
    if payload.scheduled_date is not None and payload.scheduled_date != task.scheduled_date:
        if payload.scheduled_date < business_today():
            raise InvalidHealthData("不能把任务改到已经过去的日期")
        if not plan.start_date <= payload.scheduled_date <= plan.end_date:
            raise InvalidHealthData("任务日期要落在计划周期内")
        if await repo.checkin_count_of_task(session, task.id) > 0:
            # 打卡按任务 id 加打卡日期唯一，日期挪走会让已完成记录对到一个空日子上
            raise Conflict("任务已有打卡记录，不能再改日期")
        task.scheduled_date = payload.scheduled_date
    # 时间允许清空：字段不出现才是「不改」，显式传 null 表示把时间去掉。
    # 用 is not None 判断的话，清空请求会被当成没传，任务时间永远删不掉
    if "scheduled_time" in payload.model_fields_set:
        task.scheduled_time = payload.scheduled_time
    if payload.reminder_enabled is not None:
        task.reminder_enabled = payload.reminder_enabled
    await session.commit()
    return task


async def replace_day_meals(
    session: AsyncSession,
    user_id: UUID,
    plan_id: UUID,
    day: date,
    meals: list[dict[str, Any]],
) -> HealthPlan:
    """只替换某一天还没完成的三餐，不动其他日期。

    已经打过卡的三餐一律不碰：删任务会级联删掉打卡记录（ondelete=CASCADE），
    重新插一条新任务等于把「今天早餐已完成」这个事实抹掉，
    用户看到的就是「改完饮食，之前的完成记录没了」。
    """
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    if plan.status != "active":
        raise Conflict("当前计划状态不允许调整三餐")
    if not plan.start_date <= day <= plan.end_date:
        raise InvalidHealthData("日期不在计划周期内")
    version = await repo.version_of(session, plan.id, plan.current_version_id)
    if version is None:
        raise NotFound("计划版本不存在")

    existing = await repo.tasks_of(session, version.id)

    # 找出当天 meal 里哪些已经有打卡记录，这些整体保留
    kept_ids: set[UUID] = set()
    for task in existing:
        if task.scheduled_date != day or task.category != "meal":
            continue
        if await repo.checkin_count_of_task(session, task.id):
            kept_ids.add(task.id)

    for task in existing:
        if task.scheduled_date != day or task.category != "meal":
            continue
        if task.id in kept_ids:
            continue
        await session.delete(task)

    # 已完成的那几餐保留原名，新生成的只填补没完成的位置，
    # 这样「改了午餐和晚餐」不会把吃完的早餐也换掉
    kept_times = {task.scheduled_time for task in existing if task.id in kept_ids}
    for item in meals:
        if item.get("scheduled_time") in kept_times:
            continue
        session.add(
            PlanTask(
                plan_version_id=version.id,
                title=item["title"],
                category=item.get("category", "meal"),
                description=item.get("description"),
                scheduled_date=item["scheduled_date"],
                scheduled_time=item.get("scheduled_time"),
                frequency=item.get("frequency"),
                duration_minutes=item.get("duration_minutes"),
                completion_criteria=item["completion_criteria"],
                checkin_type=item.get("checkin_type", "boolean"),
                # 口味标签与纯菜名要落库，卡片显示与口味反馈都依赖它们
                taste=item.get("taste"),
                dish_name=item.get("dish_name"),
                reminder_enabled=True,
            )
        )
    await session.commit()
    return plan


async def cancel(session: AsyncSession, user_id: UUID, plan_id: UUID) -> None:
    """取消计划。只改计划状态，任务与打卡记录都留着，历史还能查。"""
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    if plan.status in ("completed", "superseded"):
        raise Conflict("该计划已结束")
    # 计划取消后未决草稿与调整记录不能继续挂着 pending，
    # 否则用户还能拿一份已取消计划的草稿点确认
    now = datetime.now(UTC)
    for version in await repo.versions_of(session, plan.id):
        if version.status == "draft":
            version.status = "cancelled"
    pending = await session.scalars(
        select(PlanAdjustmentRecord).where(
            PlanAdjustmentRecord.plan_id == plan.id,
            PlanAdjustmentRecord.approval_status == "pending",
        )
    )
    for record in pending:
        record.approval_status = "rejected"
        record.confirmed_at = now
    plan.status = "cancelled"
    await session.commit()


# 暂停不影响已过去的天数，恢复只切状态。周期天数照原样算，
# 不把结束日期往后推——顺延会让「第几天」和打卡记录对不上
PAUSABLE_STATUSES = ("active",)


async def pause(session: AsyncSession, user_id: UUID, plan_id: UUID) -> HealthPlan:
    """暂停计划：任务变只读、不再生成待办提醒，随时可以恢复。"""
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    if plan.status not in PAUSABLE_STATUSES:
        raise Conflict("只有执行中的计划可以暂停")
    plan.status = "paused"
    await session.commit()
    return plan


async def resume(session: AsyncSession, user_id: UUID, plan_id: UUID) -> HealthPlan:
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    if plan.status != "paused":
        raise Conflict("只有暂停中的计划可以恢复")
    # 恢复时可能已有别的计划在跑，两份同时 active 会互相顶替，
    # 所以先确认没有其他执行中的计划
    others = await session.scalars(
        select(HealthPlan).where(
            HealthPlan.user_id == user_id,
            HealthPlan.status == "active",
            HealthPlan.id != plan.id,
        )
    )
    if list(others):
        raise Conflict("还有另一份执行中的计划，先处理它再恢复这份")
    plan.status = "active"
    await session.commit()
    return plan


async def remove(session: AsyncSession, user_id: UUID, plan_id: UUID) -> None:
    """彻底删除计划。

    计划、版本、任务、打卡记录都随外键级联删掉，不可恢复。
    之前几版接口只做到「取消」，取消后仍占着历史列表；用户要求真删。
    """
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    await session.delete(plan)
    await session.commit()


async def close_expired(session: AsyncSession, user_id: UUID) -> None:
    """把过了结束日的计划置为 completed。

    只动状态，不影响补打卡：状态收了才说明这个周期已经结束，用户才该看到总结。
    补打卡的放行在 `checkin` 里按 CHECKIN_PLAN_STATUSES 单独判断，两者不耦合。
    """
    expired = await session.scalars(
        select(HealthPlan).where(
            HealthPlan.user_id == user_id,
            HealthPlan.status == "active",
            HealthPlan.end_date < business_today(),
        )
    )
    changed = False
    for plan in expired:
        plan.status = "completed"
        changed = True
    if changed:
        await session.commit()


async def remove_draft_task(
    session: AsyncSession,
    user_id: UUID,
    plan_id: UUID,
    version_id: UUID,
    task_id: UUID,
) -> None:
    """在待确认版本里删掉一条任务。

    调整版本沿用原任务结构，用户说「任务太多」只能靠删。删的是草稿里的新行，
    原版本任务与打卡都不动，所以不会影响已经完成的记录。
    """
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    version = await repo.version_of(session, plan.id, version_id)
    if version is None:
        raise NotFound("计划版本不存在")
    if version.status != "draft":
        raise Conflict("只有待确认的版本可以删任务")

    tasks = await repo.tasks_of(session, version.id)
    target = next((item for item in tasks if item.id == task_id), None)
    if target is None:
        raise NotFound("任务不存在")
    if len(tasks) <= 1:
        raise Conflict("至少保留一项任务，否则确认后计划没有内容")

    await session.delete(target)
    await session.commit()


async def _approved_adjustment(session: AsyncSession, plan: HealthPlan) -> PlanAdjustmentRecord | None:
    """当前版本由调整产生且已生效时返回那条记录。改期也会换版本，但改期不写调整记录。"""
    if plan.current_version_id is None:
        return None
    for record in await repo.adjustment_log(session, plan.id):
        if record.new_version_id == plan.current_version_id and record.approval_status == "approved":
            return record
    return None


async def submit_adjustment_feedback(
    session: AsyncSession,
    user_id: UUID,
    plan_id: UUID,
    version_id: UUID,
    feedback: str,
) -> dict[str, Any]:
    """调整生效后收一句用户反馈。

    只收当前版本，历史调整不再回头补，否则同一条记录会混进不同时期的判断。
    同一条记录重复提交直接覆盖，不追加。
    """
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    if plan.current_version_id != version_id:
        raise Conflict("只能对当前生效的版本反馈")

    record = await _approved_adjustment(session, plan)
    if record is None:
        raise Conflict("这个版本不是调整产生的，没有可反馈的记录")

    text = feedback.strip()
    if len(text) < 2:
        raise InvalidHealthData("反馈内容太短")
    record.user_feedback = text[:200]
    await session.commit()
    return {
        "version_id": record.new_version_id,
        "feedback": record.user_feedback,
    }


async def detail(session: AsyncSession, user_id: UUID, plan_id: UUID) -> dict[str, Any]:
    await close_expired(session, user_id)
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")

    versions = await repo.versions_of(session, plan.id)
    tasks = await repo.tasks_of(session, plan.current_version_id) if plan.current_version_id else []
    # 改一次计划就多一版草稿，取第一个会把用户已经看过的那版当待确认，
    # 确认后等于把刚做的修改作废，所以取 version_no 最大的
    drafts = [item for item in versions if item.status == "draft"]
    draft = max(drafts, key=lambda item: item.version_no) if drafts else None
    draft_tasks = await repo.tasks_of(session, draft.id) if draft else []
    checkins = await repo.checkins_between(session, user_id, plan.start_date, plan.end_date)
    status_map = {item.task_id: item.status for item in checkins}
    adjustment_record = await _approved_adjustment(session, plan)
    adjustment = (
        {
            "version_id": adjustment_record.new_version_id,
            "reason": adjustment_record.adjustment_reason,
            "status": adjustment_record.approval_status,
            "created_at": adjustment_record.created_at,
            "feedback": adjustment_record.user_feedback,
        }
        if adjustment_record
        else None
    )

    # 当前生效版本的内容里有目标 / 注意事项 / 依据 / 覆盖维度，原先只藏在 versions[].content 里，
    # 前端要把整段版本内容翻一遍才能拼出概览。这里提到顶层，计划页就能直接画总览卡。
    current_version = next((v for v in versions if v.id == plan.current_version_id), None)
    content = (current_version.plan_content if current_version else {}) or {}

    return {
        "id": plan.id,
        "title": plan.title,
        "duration_days": plan.duration_days,
        "start_date": plan.start_date,
        "end_date": plan.end_date,
        "status": plan.status,
        "current_version_id": plan.current_version_id,
        "assessment_id": plan.assessment_id,
        "created_at": plan.created_at,
        "goal": content.get("goal", "") or "",
        "cautions": content.get("cautions", []) or [],
        "basis": content.get("basis", []) or [],
        "dimensions": content.get("dimensions", []) or [],
        "adjustment": adjustment,
        "pending_version": (
            {
                "id": draft.id,
                "version_no": draft.version_no,
                "change_reason": draft.change_reason,
                "tasks": [
                    {
                        "id": task.id,
                        "title": task.title,
                        "category": task.category,
                        "description": task.description,
                        "completion_criteria": task.completion_criteria,
                        "scheduled_date": task.scheduled_date,
                        "scheduled_time": task.scheduled_time,
                        "duration_minutes": task.duration_minutes,
                        "taste": task.taste,
                        "dish_name": task.dish_name,
                    }
                    for task in draft_tasks
                ],
            }
            if draft
            else None
        ),
        "tasks": [
            {
                "id": task.id,
                "title": task.title,
                "category": task.category,
                "description": task.description,
                "scheduled_date": task.scheduled_date,
                "scheduled_time": task.scheduled_time,
                "frequency": task.frequency,
                # 卡片上要显示口味标签，这里必须带出来
                "taste": task.taste,
                "dish_name": task.dish_name,
                "duration_minutes": task.duration_minutes,
                "completion_criteria": task.completion_criteria,
                "checkin_type": task.checkin_type,
                "reminder_enabled": task.reminder_enabled,
                "status": task.status,
                "checkin_status": status_map.get(task.id),
            }
            for task in tasks
        ],
        "versions": [
            {
                "id": version.id,
                "version_no": version.version_no,
                "status": version.status,
                "change_reason": version.change_reason,
                "created_at": version.created_at,
                "content": version.plan_content,
            }
            for version in versions
        ],
    }


async def list_plans(session: AsyncSession, user_id: UUID, include_cancelled: bool = False) -> list[dict[str, Any]]:
    """计划列表。

    已取消的计划默认不进主列表（用户口径：留一个地方展示，不要占着主列表），
    但可以用 include_cancelled=true 单独取出来放进折叠的历史区。
    已归档与已完成的走同一条路径，主列表只留 draft / pending_review / active。
    """
    await close_expired(session, user_id)
    plans = await repo.plans_of(session, user_id)
    if not include_cancelled:
        plans = [plan for plan in plans if plan.status not in HIDDEN_PLAN_STATUSES]
    return [
        {
            "id": plan.id,
            "title": plan.title,
            "duration_days": plan.duration_days,
            "start_date": plan.start_date,
            "end_date": plan.end_date,
            "status": plan.status,
            "created_at": plan.created_at,
            "current_version_id": plan.current_version_id,
        }
        for plan in plans
    ]


async def rename_plan(session: AsyncSession, user_id: UUID, plan_id: UUID, title: str) -> HealthPlan:
    """改计划标题。只动 health_plans.title，不建新版本、不碰任务与打卡。

    改名是展示层的事，不该让用户手上正在执行的计划冒出一个新版本，
    更不该把已有的打卡记录挂到另一个版本上。
    """
    plan = await repo.plan_of(session, user_id, plan_id)
    if plan is None:
        raise NotFound("计划不存在")
    cleaned = (title or "").strip()
    if not cleaned:
        raise Conflict("计划名称不能为空")
    if len(cleaned) > 128:
        raise Conflict("计划名称不能超过 128 个字")
    plan.title = cleaned
    await session.commit()
    await session.refresh(plan)
    return plan
