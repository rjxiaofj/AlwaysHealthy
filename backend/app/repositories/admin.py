from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SecurityAuditLog, SecurityIncident, User


async def list_users(
    session: AsyncSession,
    page: int,
    page_size: int,
    *,
    keyword: str | None = None,
    role: str | None = None,
    status: str | None = None,
) -> tuple[list[User], int]:
    query = select(User)
    if keyword:
        query = query.where(User.username.ilike(f"%{keyword}%"))
    if role:
        query = query.where(User.role == role)
    if status:
        query = query.where(User.status == status)
    total = int(
        await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    )
    rows = await session.scalars(
        query.order_by(User.created_at.asc(), User.username.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total


async def user_of(session: AsyncSession, user_id: UUID) -> User | None:
    return await session.get(User, user_id)


async def count_admins(session: AsyncSession) -> int:
    # 降权前必须确认还有别的 admin，否则库里一个管理员都不剩，后台再也进不去
    return int(
        await session.scalar(select(func.count()).select_from(User).where(User.role == "admin")) or 0
    )


async def list_audits(
    session: AsyncSession,
    page: int,
    page_size: int,
    *,
    action: str | None = None,
    actions: list[str] | None = None,
    actor_user_id: UUID | None = None,
    result: str | None = None,
    abnormal_only: bool = False,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> tuple[list[tuple[SecurityAuditLog, str | None]], int]:
    """审计分页。操作者用户名用 outer join 带出来：审计表不存冗余用户名，
    账号改名后历史行跟着变，这是有意的（看的是当前是谁干的）。"""
    query = (
        select(SecurityAuditLog, User.username)
        .outerjoin(User, User.id == SecurityAuditLog.actor_user_id)
    )
    if action:
        query = query.where(SecurityAuditLog.action == action)
    if actions:
        query = query.where(SecurityAuditLog.action.in_(actions))
    if actor_user_id:
        query = query.where(SecurityAuditLog.actor_user_id == actor_user_id)
    if result:
        query = query.where(SecurityAuditLog.result == result)
    if abnormal_only:
        query = query.where(SecurityAuditLog.result != "success")
    if date_from is not None:
        query = query.where(SecurityAuditLog.created_at >= date_from)
    if date_to is not None:
        query = query.where(SecurityAuditLog.created_at < date_to)
    total = int(
        await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    )
    rows = await session.execute(
        query.order_by(SecurityAuditLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return [(row[0], row[1]) for row in rows], total


async def audit_rows_for_export(
    session: AsyncSession,
    *,
    actions: list[str] | None = None,
    action: str | None = None,
    actor_user_id: UUID | None = None,
    result: str | None = None,
    abnormal_only: bool = False,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[tuple[SecurityAuditLog, str | None]]:
    """导出口径与列表一致，不分页。上限在服务层截断，避免一次拉爆内存。"""
    query = (
        select(SecurityAuditLog, User.username)
        .outerjoin(User, User.id == SecurityAuditLog.actor_user_id)
    )
    if action:
        query = query.where(SecurityAuditLog.action == action)
    if actions:
        query = query.where(SecurityAuditLog.action.in_(actions))
    if actor_user_id:
        query = query.where(SecurityAuditLog.actor_user_id == actor_user_id)
    if result:
        query = query.where(SecurityAuditLog.result == result)
    if abnormal_only:
        query = query.where(SecurityAuditLog.result != "success")
    if date_from is not None:
        query = query.where(SecurityAuditLog.created_at >= date_from)
    if date_to is not None:
        query = query.where(SecurityAuditLog.created_at < date_to)
    rows = await session.execute(query.order_by(SecurityAuditLog.created_at.desc()).limit(5000))
    return [(row[0], row[1]) for row in rows]


async def admin_actors(session: AsyncSession) -> list[tuple[UUID, str]]:
    """操作者下拉只给管理员：审计页的范围就是管理员自己的操作。"""
    rows = await session.execute(
        select(User.id, User.username).where(User.role == "admin").order_by(User.username.asc())
    )
    return [(row[0], row[1]) for row in rows]


async def trend_window(session: AsyncSession, since: datetime) -> dict:
    """总览四条线一次取回：登录成功、登录失败、新增账号、咨询运行。

    与其它看板一样只取原始时间戳，服务层按业务时区归日。
    """
    from app.db.models import WorkflowRun

    login_success = list(
        await session.scalars(
            select(SecurityAuditLog.created_at).where(
                SecurityAuditLog.action == "login",
                SecurityAuditLog.result == "success",
                SecurityAuditLog.created_at >= since,
            )
        )
    )
    login_fail = list(
        await session.scalars(
            select(SecurityAuditLog.created_at).where(
                SecurityAuditLog.action == "login",
                SecurityAuditLog.result == "fail",
                SecurityAuditLog.created_at >= since,
            )
        )
    )
    new_users = list(
        await session.scalars(select(User.created_at).where(User.created_at >= since))
    )
    run_times = list(
        await session.scalars(
            select(WorkflowRun.started_at).where(WorkflowRun.started_at >= since)
        )
    )
    return {
        "login_success": login_success,
        "login_fail": login_fail,
        "new_users": new_users,
        "runs": run_times,
    }


async def run_quality_window(session: AsyncSession, since: datetime) -> list[tuple]:
    """区间内每次运行的（状态、开始时间）。服务层按天拆成功与失败。"""
    from app.db.models import WorkflowRun

    rows = await session.execute(
        select(WorkflowRun.status, WorkflowRun.started_at).where(WorkflowRun.started_at >= since)
    )
    return [tuple(row) for row in rows]


async def completed_durations(session: AsyncSession, since: datetime) -> list[float]:
    """已结束运行的耗时秒数。只取 completed / failed，正在跑的不算平均值。"""
    from app.db.models import WorkflowRun

    rows = await session.execute(
        select(WorkflowRun.started_at, WorkflowRun.completed_at).where(
            WorkflowRun.started_at >= since,
            WorkflowRun.completed_at.is_not(None),
        )
    )
    durations: list[float] = []
    for started_at, completed_at in rows:
        if started_at is None or completed_at is None:
            continue
        durations.append((completed_at - started_at).total_seconds())
    return durations


async def recent_admin_actions(session: AsyncSession, actions: list[str], limit: int = 8) -> list[tuple]:
    """最近的管理操作，带操作者用户名。总览的「最近操作」与审计页共用同一份动作范围。"""
    rows = await session.execute(
        select(SecurityAuditLog, User.username)
        .outerjoin(User, User.id == SecurityAuditLog.actor_user_id)
        .where(SecurityAuditLog.action.in_(actions))
        .order_by(SecurityAuditLog.created_at.desc())
        .limit(limit)
    )
    return [(row[0], row[1]) for row in rows]


async def account_summary(session: AsyncSession) -> dict[str, int]:
    total = int(await session.scalar(select(func.count()).select_from(User)) or 0)
    active = int(
        await session.scalar(select(func.count()).select_from(User).where(User.status == "active")) or 0
    )
    admins = int(
        await session.scalar(select(func.count()).select_from(User).where(User.role == "admin")) or 0
    )
    return {"total": total, "active": active, "disabled": total - active, "admins": admins}


async def open_incidents_brief(session: AsyncSession, limit: int = 5) -> tuple[list[SecurityIncident], int]:
    """待办浮窗用：未处置事件按时间倒序取前几条，外加总数。"""
    total = int(
        await session.scalar(
            select(func.count()).select_from(SecurityIncident).where(SecurityIncident.status == "open")
        )
        or 0
    )
    rows = await session.scalars(
        select(SecurityIncident)
        .where(SecurityIncident.status == "open")
        .order_by(SecurityIncident.occurred_at.desc())
        .limit(limit)
    )
    return list(rows), total


async def failed_runs_brief(session: AsyncSession, since: datetime, limit: int = 5) -> tuple[list, int]:
    """待办浮窗用：近 24 小时失败运行，按开始时间倒序取前几条，外加总数。"""
    from app.db.models import WorkflowRun

    total = int(
        await session.scalar(
            select(func.count())
            .select_from(WorkflowRun)
            .where(WorkflowRun.status == "failed", WorkflowRun.started_at >= since)
        )
        or 0
    )
    rows = await session.scalars(
        select(WorkflowRun)
        .where(WorkflowRun.status == "failed", WorkflowRun.started_at >= since)
        .order_by(WorkflowRun.started_at.desc())
        .limit(limit)
    )
    return list(rows), total


async def all_incidents(session: AsyncSession) -> list[tuple]:
    """全部安全事件的（级别、状态、发生时间、类型）。事件量不大，直接取回来在服务层聚合。"""
    rows = await session.execute(
        select(
            SecurityIncident.severity,
            SecurityIncident.status,
            SecurityIncident.occurred_at,
            SecurityIncident.incident_type,
        )
    )
    return [tuple(row) for row in rows]


async def overview_counts(session: AsyncSession, day_start: datetime) -> dict[str, int]:
    user_total = int(await session.scalar(select(func.count()).select_from(User)) or 0)
    admin_total = int(
        await session.scalar(select(func.count()).select_from(User).where(User.role == "admin")) or 0
    )
    open_incidents = int(
        await session.scalar(
            select(func.count()).select_from(SecurityIncident).where(SecurityIncident.status == "open")
        )
        or 0
    )
    login_fail_today = int(
        await session.scalar(
            select(func.count())
            .select_from(SecurityAuditLog)
            .where(
                SecurityAuditLog.action == "login",
                SecurityAuditLog.result == "fail",
                SecurityAuditLog.created_at >= day_start,
            )
        )
        or 0
    )
    new_users_today = int(
        await session.scalar(
            select(func.count()).select_from(User).where(User.created_at >= day_start)
        )
        or 0
    )
    return {
        "user_total": user_total,
        "admin_total": admin_total,
        "open_incidents": open_incidents,
        "login_fail_today": login_fail_today,
        "new_users_today": new_users_today,
    }
