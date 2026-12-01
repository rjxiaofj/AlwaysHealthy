from datetime import UTC, datetime, time as dtime, timedelta
from typing import NoReturn
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import runtime_config
from app.core.exceptions import AppError, Conflict, NotFound
from app.core.timeutil import BUSINESS_TZ, as_utc
from app.db.models import User
from app.repositories import admin as admin_repo
from app.repositories import chat as chat_repo
from app.repositories import knowledge as knowledge_repo
from app.repositories import security as security_repo
from app.schemas.admin import AdminUserOut

# 后台可管理的 Agent 清单：名字取自 app/agents/ 与 app/graph/main_graph.py 的节点注册，
# 这里只做状态展示，不加载或执行任何 agent 逻辑
AGENT_NAMES = [
    "supervisor",
    "emergency_router",
    "emergency_response",
    "data_collector",
    "profile_validator",
    "risk_assessment",
    "intervention",
    "plan",
    "health_tracking",
    "report",
]


def _audit_dict(row) -> dict:
    return {
        "id": str(row.id),
        "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
        "action": row.action,
        "resource_type": row.resource_type,
        "resource_id": row.resource_id,
        "result": row.result,
        "request_id": row.request_id,
        "created_at": as_utc(row.created_at).isoformat(),
    }


async def list_users(
    session: AsyncSession,
    page: int,
    page_size: int,
    *,
    keyword: str | None = None,
    role: str | None = None,
    status: str | None = None,
) -> tuple[list[dict], int]:
    rows, total = await admin_repo.list_users(
        session, page, page_size, keyword=keyword, role=role, status=status
    )
    return [AdminUserOut.model_validate(row).model_dump(mode="json") for row in rows], total


async def _reject(
    session: AsyncSession,
    *,
    actor: User,
    action: str,
    resource_type: str,
    resource_id: str,
    request_id: str,
    error: AppError,
) -> NoReturn:
    """拒绝也要留痕。异常抛出后事务会被丢弃，所以审计必须先自己提交。"""
    chat_repo.audit(
        session,
        actor_user_id=actor.id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        result="fail",
        request_id=request_id,
    )
    await session.commit()
    raise error


async def set_role(
    session: AsyncSession,
    *,
    actor: User,
    target_id: UUID,
    role: str,
    request_id: str,
) -> dict:
    target = await admin_repo.user_of(session, target_id)
    action, resource_type, resource_id = "update_user_role", "user", str(target_id)
    if target is None:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=NotFound("账号不存在"))
    if target.id == actor.id:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=Conflict("不能修改自己的角色"))
    if target.role == role:
        return AdminUserOut.model_validate(target).model_dump(mode="json")
    if target.role == "admin" and role == "user" and await admin_repo.count_admins(session) <= 1:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=Conflict("至少需要保留一个管理员"))

    target.role = role
    payload = AdminUserOut.model_validate(target).model_dump(mode="json")
    chat_repo.audit(
        session,
        actor_user_id=actor.id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        result="success",
        request_id=request_id,
    )
    await session.commit()
    return payload


async def set_status(
    session: AsyncSession,
    *,
    actor: User,
    target_id: UUID,
    status: str,
    request_id: str,
) -> dict:
    target = await admin_repo.user_of(session, target_id)
    action, resource_type, resource_id = "update_user_status", "user", str(target_id)
    if target is None:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=NotFound("账号不存在"))
    if target.id == actor.id:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=Conflict("不能停用自己的账号"))
    if target.status == status:
        return AdminUserOut.model_validate(target).model_dump(mode="json")

    target.status = status
    payload = AdminUserOut.model_validate(target).model_dump(mode="json")
    chat_repo.audit(
        session,
        actor_user_id=actor.id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        result="success",
        request_id=request_id,
    )
    await session.commit()
    return payload


async def delete_user(
    session: AsyncSession,
    *,
    actor: User,
    target_id: UUID,
    confirm_username: str,
    request_id: str,
) -> None:
    target = await admin_repo.user_of(session, target_id)
    action, resource_type, resource_id = "delete_user", "user", str(target_id)
    if target is None:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=NotFound("账号不存在"))
    if target.id == actor.id:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=Conflict("不能删除自己的账号"))
    if target.role == "admin" and await admin_repo.count_admins(session) <= 1:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=Conflict("至少需要保留一个管理员"))
    if confirm_username != target.username:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=Conflict("确认用户名不匹配，未删除"))

    # 硬删除：级联删掉该用户所有数据（外键 ondelete=CASCADE 已在模型里定义）
    await session.execute(delete(User).where(User.id == target_id))
    chat_repo.audit(
        session,
        actor_user_id=actor.id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        result="success",
        request_id=request_id,
    )
    await session.commit()


async def list_audits(
    session: AsyncSession,
    page: int,
    page_size: int,
    *,
    action: str | None = None,
    actor_user_id: UUID | None = None,
    result: str | None = None,
) -> tuple[list[dict], int]:
    rows, total = await admin_repo.list_audits(
        session, page, page_size, action=action, actor_user_id=actor_user_id, result=result
    )
    return [_audit_dict(row) for row in rows], total


async def list_incidents(
    session: AsyncSession,
    limit: int,
    *,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict]:
    rows = await security_repo.incidents_of(session, limit, status=status, severity=severity)
    return [security_repo.as_dict(row) for row in rows]


async def overview(session: AsyncSession) -> dict:
    now = datetime.now(UTC)
    day_start_utc = datetime.combine(
        as_utc(now).astimezone(BUSINESS_TZ).date(), dtime.min
    ).astimezone(UTC)
    return await admin_repo.overview_counts(session, day_start_utc)


# 可视化看板的时间窗口。7 天足够看出「昨天开始有人注册」这类变化，
# 又不会把横轴挤成一堆点
ANALYTICS_DAYS = 7

# 审计折线窗口。审计动作密度比新增账号高，14 天更能看出「某类操作本周异常放大」；
# 只画 Top 6 动作，其余并成「其它」，线太多反而糊成一团
AUDIT_TREND_DAYS = 14
AUDIT_TREND_TOP = 6
AUDIT_FAILURE_LIMIT = 30

_ROLE_LABELS = {"admin": "管理员", "user": "普通用户"}
_STATUS_LABELS = {"active": "启用", "disabled": "停用"}
_LEVEL_LABELS = {"critical": "严重", "high": "高", "medium": "中", "low": "低", "unknown": "未分级"}
_WORKFLOW_LABELS = {
    "running": "运行中",
    "waiting_user": "等待确认",
    "cancelled": "已取消",
    "failed": "失败",
    "completed": "已完成",
}


def _count_by_day(times, days) -> list[dict]:
    """把时间戳按业务时区归到天。缺的那天补 0，否则折线的 x 轴会跳日。"""
    bucket = {day: 0 for day in days}
    for value in times:
        if value is None:
            continue
        day = as_utc(value).astimezone(BUSINESS_TZ).date()
        if day in bucket:
            bucket[day] += 1
    return [{"date": day.isoformat(), "count": bucket[day]} for day in days]


async def analytics(session: AsyncSession) -> dict:
    now = as_utc(datetime.now(UTC))
    today = now.astimezone(BUSINESS_TZ).date()
    start = today - timedelta(days=ANALYTICS_DAYS - 1)
    since = datetime.combine(start, dtime.min, tzinfo=BUSINESS_TZ).astimezone(UTC)
    raw = await admin_repo.analytics_counts(session, since)
    days = [start + timedelta(days=offset) for offset in range(ANALYTICS_DAYS)]

    new_users = _count_by_day(raw["new_user_times"], days)
    login_fails = _count_by_day(raw["login_fail_times"], days)

    return {
        "range": {
            "start": days[0].isoformat(),
            "end": days[-1].isoformat(),
            "days": ANALYTICS_DAYS,
        },
        "users_by_role": [
            {"key": key, "label": _ROLE_LABELS.get(key, key), "value": value}
            for key, value in sorted(raw["by_role"].items())
        ],
        "users_by_status": [
            {"key": key, "label": _STATUS_LABELS.get(key, key), "value": value}
            for key, value in sorted(raw["by_status"].items())
        ],
        "new_users_trend": new_users,
        "audit_top_actions": raw["top_actions"],
        "incidents_by_severity": [
            {"key": key, "label": _LEVEL_LABELS.get(key, key), "value": value}
            for key, value in sorted(raw["by_severity"].items())
        ],
        "workflow": [
            {"key": key, "label": _WORKFLOW_LABELS.get(key, key), "value": value}
            for key, value in sorted(raw["workflow"].items())
        ],
        "totals": {
            "new_users": sum(item["count"] for item in new_users),
            "login_fails": sum(item["count"] for item in login_fails),
        },
    }


async def audit_timeline(session: AsyncSession) -> dict:
    """审计折线：近 AUDIT_TREND_DAYS 天每个动作一条线，按业务日归日补 0。

    管理员要的是「每类操作这几天各发生在什么时候、哪条线突然掉了 0 或冲高」，
    一串平铺的行看不出来，折线才看得出来。动作数可能很多，只给 Top 6 画线，其余归「其它」。
    失败明细单独返回，供折线下方当可点击的日志列表。
    """
    now = as_utc(datetime.now(UTC))
    today = now.astimezone(BUSINESS_TZ).date()
    start = today - timedelta(days=AUDIT_TREND_DAYS - 1)
    since = datetime.combine(start, dtime.min, tzinfo=BUSINESS_TZ).astimezone(UTC)
    days = [start + timedelta(days=offset) for offset in range(AUDIT_TREND_DAYS)]

    rows = await admin_repo.audit_window(session, since)
    # 动作计数排序，决定哪些进折线、哪些归「其它」
    action_counts: dict[str, int] = {}
    for action, _result, _created in rows:
        action_counts[str(action)] = action_counts.get(str(action), 0) + 1
    ranked = [name for name, _ in sorted(action_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    top_actions = ranked[:AUDIT_TREND_TOP]
    has_other = len(ranked) > AUDIT_TREND_TOP

    def bucket() -> dict[str, int]:
        return {day.isoformat(): 0 for day in days}

    series_map: dict[str, dict[str, int]] = {name: bucket() for name in top_actions}
    if has_other:
        series_map["其它"] = bucket()

    for action, _result, created in rows:
        if created is None:
            continue
        day = as_utc(created).astimezone(BUSINESS_TZ).date().isoformat()
        name = str(action) if str(action) in series_map else "其它"
        if name in series_map:
            series_map[name][day] += 1

    series = [
        {
            "name": name,
            "points": [{"date": day, "count": counts[day]} for day in (d.isoformat() for d in days)],
        }
        for name, counts in series_map.items()
    ]

    failures = await admin_repo.recent_failures(session, AUDIT_FAILURE_LIMIT)
    failure_items = [
        {
            "id": str(row.id),
            "action": row.action,
            "result": row.result,
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
            "request_id": row.request_id,
            "created_at": as_utc(row.created_at).isoformat(),
        }
        for row in failures
    ]

    return {
        "range": {"start": days[0].isoformat(), "end": days[-1].isoformat(), "days": AUDIT_TREND_DAYS},
        "series": series,
        "total": sum(action_counts.values()),
        "failure_total": len(failure_items),
        "failures": failure_items,
    }


async def incident_overview(session: AsyncSession) -> dict:
    """安全事件可视化：分级分布、处置进度、近 7 天发生趋势。

    事件页原来只堆事件卡片，管理员看不出「哪个级别最多、处置了多少、这两天是不是在变多」。
    这里给三个直接能读的图：分级条形、处置环形（open/resolved）、发生时间折线。
    """
    now = as_utc(datetime.now(UTC))
    today = now.astimezone(BUSINESS_TZ).date()
    start = today - timedelta(days=ANALYTICS_DAYS - 1)
    days = [start + timedelta(days=offset) for offset in range(ANALYTICS_DAYS)]

    rows = await admin_repo.all_incidents(session)
    by_severity: dict[str, int] = {}
    status_counts = {"open": 0, "resolved": 0}
    day_bucket = {day.isoformat(): 0 for day in days}
    for severity, status, occurred_at, _type in rows:
        key = str(severity or "unknown")
        by_severity[key] = by_severity.get(key, 0) + 1
        if status in status_counts:
            status_counts[str(status)] += 1
        if occurred_at is not None:
            day = as_utc(occurred_at).astimezone(BUSINESS_TZ).date().isoformat()
            if day in day_bucket:
                day_bucket[day] += 1

    total = len(rows)
    resolved = status_counts["resolved"]
    return {
        "range": {"start": days[0].isoformat(), "end": days[-1].isoformat(), "days": ANALYTICS_DAYS},
        "total": total,
        "open_total": status_counts["open"],
        "resolved_total": resolved,
        "resolution_rate": round(resolved / total, 3) if total else 0.0,
        "by_severity": [
            {"key": key, "label": _LEVEL_LABELS.get(key, key), "value": value}
            for key, value in sorted(by_severity.items())
        ],
        "occurred_trend": [{"date": day, "count": day_bucket[day]} for day in day_bucket],
    }


async def resolve_incident(
    session: AsyncSession,
    *,
    actor: User,
    incident_id: UUID,
    request_id: str,
) -> dict:
    incident = await security_repo.incident_of(session, incident_id)
    action, resource_type, resource_id = "resolve_incident", "security_incident", str(incident_id)
    if incident is None:
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=NotFound("安全事件不存在"))
    if incident.status == "resolved":
        return security_repo.as_dict(incident)
    if incident.status != "open":
        await _reject(session, actor=actor, action=action, resource_type=resource_type,
                      resource_id=resource_id, request_id=request_id, error=Conflict("该事件状态不能处置"))

    incident.status = "resolved"
    incident.resolved_at = datetime.now(UTC)
    payload = security_repo.as_dict(incident)
    chat_repo.audit(
        session,
        actor_user_id=actor.id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        result="success",
        request_id=request_id,
    )
    await session.commit()
    return payload


def get_runtime() -> dict:
    return runtime_config.snapshot()


def set_runtime(*, actor: User, session: AsyncSession, payload, request_id: str) -> dict:
    changes: list[str] = []
    pending = {
        field: getattr(payload, field)
        for field in ("llm_model", "llm_api_key", "embedding_backend")
        if getattr(payload, field) is not None
    }
    # 先整体校验再写：一次提交里改了模型又切 bge，bge 不可用不能留下前半截配置
    for field, value in pending.items():
        try:
            runtime_config.validate_value(field, value)
        except ValueError as exc:
            raise Conflict(str(exc)) from exc
    for field, value in pending.items():
        runtime_config.set_and_persist(field, value)
        changes.append(field)
    if changes:
        # 模型参数是敏感配置，审计只记「改了哪些字段」，绝不记 key 明文
        chat_repo.audit(
            session,
            actor_user_id=actor.id,
            action="update_runtime_config",
            resource_type="runtime_config",
            resource_id=",".join(changes),
            result="success",
            request_id=request_id,
        )
    return runtime_config.snapshot()


def agent_status(graph_service) -> list[dict]:
    """返回 Agent 清单的加载状态。graph_service 是运行时实例，存在即视为工作流已加载。"""
    loaded = graph_service is not None
    return [
        {"name": name, "loaded": loaded}
        for name in AGENT_NAMES
    ]


async def workflow_stats(session: AsyncSession) -> dict:
    from app.db.models import WorkflowRun

    rows = await session.execute(select(WorkflowRun.status))
    statuses = [row[0] for row in rows]
    return {s: statuses.count(s) for s in ("running", "waiting_user", "cancelled", "failed", "completed")}


async def knowledge_status(session: AsyncSession, retriever) -> dict:
    rows = await knowledge_repo.all_sources(session)
    # 规则要求「知识源数量、同步状态、chunk 数」三项都在。同步状态取最近一次入库时间，
    # 因为台账就是启动同步写出来的，它比进程内布尔更能说明资料是什么时候被扫进来的。
    synced_at = max((row.import_date for row in rows), default=None)
    return {
        "chunks": getattr(retriever, "size", 0),
        "sources": len(rows),
        "synced_at": synced_at,
    }
