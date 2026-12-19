from datetime import UTC, datetime, time as dtime, timedelta
from typing import NoReturn
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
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

# 后台可管理的 Agent 清单：名字取自 app/agents/ 与 app/graph/main_graph.py 的节点注册。
# 除了展示加载状态，管理端还允许对单个 Agent 配「独立模型端点」（base_url / model / api_key /
# temperature / timeout）。中文名与职责说明是给管理员看的——「supervisor」这种内部代号
# 对非工程人员没有意义，必须显示成「总调度」并说明它干什么，否则「修改 Agent」无从下手。
#
# 注意：system prompt / 规则引擎不在这里开放编辑。高危识别、规则引擎、计划校验属于
# AGENTS.md 里的大动脉，提示词一旦被在线改坏，安全边界当场失守。这里只放模型接入层参数。
AGENT_CATALOG: list[dict[str, str]] = [
    {"name": "supervisor", "label": "总调度", "group": "编排",
     "description": "识别用户意图，决定这一次请求走哪条链路（评估 / 咨询 / 寒暄 / 计划 / 打卡 / 报告 / 档案维护）。"},
    {"name": "emergency_router", "label": "急症分流", "group": "安全",
     "description": "判断输入是否命中急症信号（胸痛、意识不清、大出血等），命中即转急症应答。"},
    {"name": "emergency_response", "label": "急症应答", "group": "安全",
     "description": "对急症输入给出固定的就医指引，不进入正常评估流程，也不给用药建议。"},
    {"name": "data_collector", "label": "信息采集", "group": "评估",
     "description": "从对话里抽取身体指标与病史，整理成结构化画像供后续评估使用；同时承担档案维护（识别「对某种食物过敏 / 不再过敏」并增删既往史过敏记录）。"},
    {"name": "profile_validator", "label": "画像校验", "group": "评估",
     "description": "检查采集到的画像是否够完整、单位是否合理，缺关键项时追问用户。"},
    {"name": "risk_assessment", "label": "风险评估", "group": "评估",
     "description": "对五个维度（心血管 / 代谢 / 睡眠 / 心理 / 生活方式）做风险等级判定与解释。"},
    {"name": "intervention", "label": "干预建议", "group": "计划",
     "description": "按评估结论生成分维度的干预方向，作为计划生成的输入。"},
    {"name": "plan", "label": "计划生成", "group": "计划",
     "description": "把干预建议拆成可执行的每日任务、周期目标与注意事项。"},
    {"name": "health_tracking", "label": "打卡跟踪", "group": "跟踪",
     "description": "处理打卡记录与指标趋势，统计完成情况并给出进度反馈。"},
    {"name": "report", "label": "报告汇总", "group": "跟踪",
     "description": "把评估、计划、打卡数据汇总成健康报告，供报告页与周期总结使用。"},
]

AGENT_NAMES = [item["name"] for item in AGENT_CATALOG]
_AGENT_BY_NAME = {item["name"]: item for item in AGENT_CATALOG}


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


# 审计页的范围：只看管理员的管理动作。登录、刷新令牌、档案上传这类用户级动作
# 仍然照常写库（总览的登录趋势依赖它们），只是不进这张页面的列表。
AUDIT_CATEGORIES: dict[str, dict] = {
    "account": {
        "label": "账号管理",
        "actions": ["register_admin", "update_user_role", "update_user_status", "delete_user"],
    },
    "incident": {"label": "事件处置", "actions": ["resolve_incident"]},
    "runtime": {
        "label": "模型与 Agent",
        "actions": [
            "update_runtime_config",
            "update_agent_config",
            "create_model",
            "update_model",
            "delete_model",
            "activate_model",
        ],
    },
    "knowledge": {
        "label": "知识库",
        "actions": [
            "import_knowledge_source",
            "create_knowledge_source",
            "update_knowledge_source",
            "delete_knowledge_source",
            "reindex_knowledge",
        ],
    },
}

AUDIT_ACTION_LABELS: dict[str, str] = {
    "register_admin": "创建管理员账号",
    "update_user_role": "修改账号角色",
    "update_user_status": "启用或停用账号",
    "delete_user": "删除账号",
    "resolve_incident": "处置安全事件",
    "update_runtime_config": "修改模型参数",
    "update_agent_config": "修改 Agent 配置",
    "create_model": "新增模型",
    "update_model": "修改模型",
    "delete_model": "删除模型",
    "activate_model": "切换当前模型",
    "import_knowledge_source": "导入知识库资料",
    "create_knowledge_source": "新建知识库资料",
    "update_knowledge_source": "修改知识库资料",
    "delete_knowledge_source": "删除知识库资料",
    "reindex_knowledge": "重建知识库索引",
}

# 所有管理动作的扁平清单，总览「最近操作」与审计页共用
ADMIN_ACTIONS: list[str] = [action for item in AUDIT_CATEGORIES.values() for action in item["actions"]]

# 结果文案。库里的 result 是 success/fail/denied 这类英文枚举，页面与 CSV 都显示中文，
# 统一从这里取，避免前端一套文案、导出又是另一套
AUDIT_RESULT_LABELS: dict[str, str] = {
    "success": "成功",
    "fail": "失败",
    "denied": "拒绝",
    "ignored": "已忽略",
}
_ACTION_CATEGORY = {
    action: key for key, item in AUDIT_CATEGORIES.items() for action in item["actions"]
}


def _decorate_audit(row, actor_username: str | None) -> dict:
    data = _audit_dict(row)
    category = _ACTION_CATEGORY.get(str(row.action), "")
    data["actor_username"] = actor_username
    data["action_label"] = AUDIT_ACTION_LABELS.get(str(row.action), str(row.action))
    data["result_label"] = AUDIT_RESULT_LABELS.get(str(row.result), str(row.result))
    data["category"] = category
    data["category_label"] = AUDIT_CATEGORIES.get(category, {}).get("label", "其它")
    return data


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


def _active_admin_count():
    """返回「启用中的管理员数」标量子查询，条件 UPDATE/DELETE 内原子求值。"""
    return (
        select(func.count())
        .select_from(User)
        .where(User.role == "admin", User.status == "active")
        .scalar_subquery()
    )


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
    if target.role == "admin" and role == "user":
        if await admin_repo.count_admins(session) <= 1:
            await _reject(session, actor=actor, action=action, resource_type=resource_type,
                          resource_id=resource_id, request_id=request_id, error=Conflict("至少需要保留一个管理员"))
        active_admins = _active_admin_count()
        result = await session.execute(
            update(User)
            .where(
                User.id == target_id,
                User.role == "admin",
                or_(User.status != "active", active_admins > 1),
            )
            .values(role=role)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 0:
            await _reject(session, actor=actor, action=action, resource_type=resource_type,
                          resource_id=resource_id, request_id=request_id, error=Conflict("至少需要保留一个管理员"))
        await session.refresh(target)
    else:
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
    if target.role == "admin" and target.status == "active" and status == "disabled":
        active_admins = _active_admin_count()
        result = await session.execute(
            update(User)
            .where(
                User.id == target_id,
                User.role == "admin",
                User.status == "active",
                active_admins > 1,
            )
            .values(status=status)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 0:
            await _reject(session, actor=actor, action=action, resource_type=resource_type,
                          resource_id=resource_id, request_id=request_id, error=Conflict("至少需要保留一个管理员"))
        await session.refresh(target)
    else:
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
    if target.role == "admin":
        # 条件删除把「至少保留一个启用中的管理员」和删除动作放进同一条 SQL，避免并发同时删光
        active_admins = _active_admin_count()
        result = await session.execute(
            delete(User)
            .where(
                User.id == target_id,
                or_(User.status != "active", active_admins > 1),
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 0:
            await _reject(session, actor=actor, action=action, resource_type=resource_type,
                          resource_id=resource_id, request_id=request_id, error=Conflict("至少需要保留一个管理员"))
    else:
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
    category: str | None = None,
    actor_user_id: UUID | None = None,
    result: str | None = None,
    abnormal_only: bool = False,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> tuple[list[dict], int]:
    """审计分页。默认限定在管理动作范围内，传 category 再细分。

    category 与 action 同时传时取交集：动作本身已经决定了它属于哪一类，
    这里不再额外校验，查不到就是空。
    """
    actions = ADMIN_ACTIONS
    if category:
        actions = AUDIT_CATEGORIES.get(category, {}).get("actions", [])
        if not actions:
            return [], 0
    rows, total = await admin_repo.list_audits(
        session,
        page,
        page_size,
        action=action,
        actions=actions,
        actor_user_id=actor_user_id,
        result=result,
        abnormal_only=abnormal_only,
        date_from=date_from,
        date_to=date_to,
    )
    return [_decorate_audit(row, username) for row, username in rows], total


async def audit_actors(session: AsyncSession) -> list[dict]:
    rows = await admin_repo.admin_actors(session)
    return [{"id": str(user_id), "username": username} for user_id, username in rows]


def audit_categories() -> list[dict]:
    return [{"key": key, "label": item["label"]} for key, item in AUDIT_CATEGORIES.items()]


def _csv_cell(value: object) -> str:
    text = "" if value is None else str(value)
    # 逗号、引号、换行都要包起来；以 = + - @ 或制表符/换行开头，
    # 以及去掉前导空白后以公式符号开头的单元格都加单引号，
    # 防止 Excel 把用户可控的字段当成公式执行
    stripped = text.lstrip(" \t\r\n")
    if text.startswith(("=", "+", "-", "@", "\t", "\r", "\n")) or stripped.startswith(("=", "+", "-", "@")):
        text = "'" + text
    if any(token in text for token in (",", '"', "\n", "\r")):
        text = '"' + text.replace('"', '""') + '"'
    return text


async def export_audits_csv(
    session: AsyncSession,
    *,
    action: str | None = None,
    category: str | None = None,
    actor_user_id: UUID | None = None,
    result: str | None = None,
    abnormal_only: bool = False,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> str:
    """CSV 导出，口径与列表完全一致。带 BOM，Excel 直接双击打开不乱码。"""
    actions = ADMIN_ACTIONS
    if category:
        actions = AUDIT_CATEGORIES.get(category, {}).get("actions", [])
        if not actions:
            return "\ufeff时间,分类,操作,结果,操作者,对象类型,对象编号,请求编号\n"
    rows = await admin_repo.audit_rows_for_export(
        session,
        actions=actions,
        action=action,
        actor_user_id=actor_user_id,
        result=result,
        abnormal_only=abnormal_only,
        date_from=date_from,
        date_to=date_to,
    )
    lines = ["时间,分类,操作,结果,操作者,对象类型,对象编号,请求编号"]
    for row, username in rows:
        data = _decorate_audit(row, username)
        lines.append(
            ",".join(
                _csv_cell(value)
                for value in (
                    data["created_at"],
                    data["category_label"],
                    data["action_label"],
                    data["result_label"],
                    data["actor_username"] or "系统",
                    data["resource_type"],
                    data["resource_id"],
                    data["request_id"],
                )
            )
        )
    return "\ufeff" + "\n".join(lines) + "\n"


async def todo_summary(session: AsyncSession) -> dict:
    """管理端待办浮窗：未处置安全事件、近 24 小时失败运行、配置风险。

    三块都是「现在需要动手」的事，不是趋势。数量截断到前 5 条，点进去看全量。
    """
    now = as_utc(datetime.now(UTC))
    yesterday = now - timedelta(hours=24)
    incidents, incident_total = await admin_repo.open_incidents_brief(session, limit=5)
    failed_runs, failed_total = await admin_repo.failed_runs_brief(session, yesterday, limit=5)

    risks: list[dict] = []
    snapshot = runtime_config.snapshot()
    if not snapshot.get("llm_api_key_configured"):
        risks.append(
            {"key": "llm_key", "label": "模型未配置密钥", "detail": "咨询链路会退化成规则回答", "to": "/admin/runtime"}
        )
    overrides = runtime_config.agents_overview()
    if overrides:
        risks.append(
            {
                "key": "agent_override",
                "label": f"{len(overrides)} 个 Agent 使用独立端点",
                "detail": "模型切换后要确认这些覆盖仍然有效",
                "to": "/admin/runtime",
            }
        )
    knowledge_rows = await knowledge_repo.all_sources(session)
    if not knowledge_rows:
        risks.append(
            {"key": "knowledge", "label": "知识库没有资料", "detail": "检索会没有依据", "to": "/admin/knowledge"}
        )

    return {
        "total": incident_total + failed_total + len(risks),
        "incidents": {
            "total": incident_total,
            "items": [
                {
                    "id": str(row.id),
                    "title": row.incident_type,
                    "detail": row.description,
                    "severity": row.severity,
                    "occurred_at": as_utc(row.occurred_at).isoformat() if row.occurred_at else None,
                }
                for row in incidents
            ],
        },
        "failed_runs": {
            "total": failed_total,
            "items": [
                {
                    "id": str(row.id),
                    "title": row.run_type,
                    "detail": row.error_code or "运行失败未记录原因",
                    "occurred_at": as_utc(row.started_at).isoformat() if row.started_at else None,
                }
                for row in failed_runs
            ],
        },
        "config_risks": risks,
    }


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
# 14 天与 30 天给管理员看更长周期的走势，横轴点数再多就挤成一团了。
ANALYTICS_DAYS = 7
ANALYTICS_RANGES = (7, 14, 30)

# 总览四条线的显示顺序与文案。颜色走 CSS 变量，深浅主题自动跟随
TREND_SERIES: list[dict[str, str]] = [
    {"key": "login_success", "label": "登录成功", "color": "var(--color-success)"},
    {"key": "login_fail", "label": "登录失败", "color": "var(--color-danger)"},
    {"key": "new_users", "label": "新增账号", "color": "var(--color-info)"},
    {"key": "runs", "label": "咨询运行", "color": "var(--color-primary)"},
]

_LEVEL_LABELS = {"critical": "严重", "high": "高", "medium": "中", "low": "低", "unknown": "未分级"}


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


def _summarize(points: list[dict], previous_total: int) -> dict:
    """一条线自己的日均、峰值与环比。环比没有上一周期数据时返回 None，不拿 0 除。"""
    total = sum(item["count"] for item in points)
    peak = max(points, key=lambda item: item["count"]) if points else {"date": "", "count": 0}
    change = None
    if previous_total > 0:
        change = round((total - previous_total) / previous_total, 3)
    return {
        "total": total,
        "average": round(total / len(points), 2) if points else 0,
        "peak": peak,
        "change_rate": change,
    }


async def analytics(session: AsyncSession, days: int = ANALYTICS_DAYS) -> dict:
    """总览主图：四线趋势 + 运行质量 + 最近操作 + 账号小块。

    四条线共用一份原始时间戳，服务层按业务日归日；环比窗口取等长的上一周期。
    这里返回的全部是账号与平台运行聚合，不碰任何健康业务数据。
    """
    days = days if days in ANALYTICS_RANGES else ANALYTICS_DAYS
    now = as_utc(datetime.now(UTC))
    today = now.astimezone(BUSINESS_TZ).date()
    start = today - timedelta(days=days - 1)
    previous_start = start - timedelta(days=days)
    since = datetime.combine(start, dtime.min, tzinfo=BUSINESS_TZ).astimezone(UTC)
    previous_since = datetime.combine(previous_start, dtime.min, tzinfo=BUSINESS_TZ).astimezone(UTC)
    day_list = [start + timedelta(days=offset) for offset in range(days)]
    previous_days = [previous_start + timedelta(days=offset) for offset in range(days)]

    # 一次取两个窗口，再按切点分成当前与上一周期，少一趟数据库
    raw = await admin_repo.trend_window(session, previous_since)
    current_buckets = {
        key: [item for item in values if as_utc(item) >= since] for key, values in raw.items()
    }
    previous_buckets = {
        key: [item for item in values if as_utc(item) < since] for key, values in raw.items()
    }

    trend = []
    for item in TREND_SERIES:
        points = _count_by_day(current_buckets[item["key"]], day_list)
        prev_points = _count_by_day(previous_buckets[item["key"]], previous_days)
        trend.append(
            {
                "key": item["key"],
                "label": item["label"],
                "color": item["color"],
                "points": points,
                **_summarize(points, sum(entry["count"] for entry in prev_points)),
            }
        )

    run_rows = await admin_repo.run_quality_window(session, since)
    run_by_day = {day.isoformat(): {"success": 0, "failed": 0} for day in day_list}
    success_total = 0
    failed_total = 0
    for status, started_at in run_rows:
        if started_at is None:
            continue
        if status == "completed":
            success_total += 1
        elif status == "failed":
            failed_total += 1
        else:
            continue
        day = as_utc(started_at).astimezone(BUSINESS_TZ).date().isoformat()
        if day in run_by_day:
            run_by_day[day]["success" if status == "completed" else "failed"] += 1

    duration_rows = await admin_repo.completed_durations(session, since)
    avg_duration = (
        round(sum(duration_rows) / len(duration_rows), 1) if duration_rows else None
    )

    recent = await admin_repo.recent_admin_actions(session, ADMIN_ACTIONS, 8)
    account = await admin_repo.account_summary(session)
    return {
        "range": {"start": day_list[0].isoformat(), "end": day_list[-1].isoformat(), "days": days},
        "trend": trend,
        "run_quality": {
            "total": success_total + failed_total,
            "success": success_total,
            "failed": failed_total,
            "success_rate": (
                round(success_total / (success_total + failed_total), 3)
                if success_total + failed_total
                else 0.0
            ),
            "avg_duration_seconds": avg_duration,
            "by_day": [
                {"date": day, "success": value["success"], "failed": value["failed"]}
                for day, value in run_by_day.items()
            ],
        },
        "recent_actions": [_decorate_audit(row, username) for row, username in recent],
        "account": account,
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


def _audit_runtime(actor: User, session: AsyncSession, action: str, detail: str, request_id: str) -> None:
    # 模型参数是敏感配置，审计只记「改了哪张卡片」，绝不记 key 明文
    chat_repo.audit(
        session,
        actor_user_id=actor.id,
        action=action,
        resource_type="runtime_config",
        resource_id=detail,
        result="success",
        request_id=request_id,
    )


def set_runtime(*, actor: User, session: AsyncSession, payload, request_id: str) -> dict:
    """兼容旧接口：只改当前激活模型的三个字段。"""
    patch = {
        field: getattr(payload, field)
        for field in ("llm_model", "llm_api_key", "embedding_backend")
        if getattr(payload, field) is not None
    }
    if patch.get("llm_api_key") == "":
        patch.pop("llm_api_key")
    if "llm_model" in patch:
        patch["model"] = patch.pop("llm_model")
    try:
        runtime_config.update_model(runtime_config.active_model_id(), patch)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    _audit_runtime(actor, session, "update_runtime_config", runtime_config.active_model_id(), request_id)
    return runtime_config.snapshot()


def create_model(*, actor: User, session: AsyncSession, payload: dict, request_id: str) -> dict:
    try:
        created = runtime_config.create_model(payload)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    _audit_runtime(actor, session, "create_model", created["id"], request_id)
    return created


def update_model(*, actor: User, session: AsyncSession, model_id: str, payload: dict, request_id: str) -> dict:
    try:
        updated = runtime_config.update_model(model_id, payload)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    _audit_runtime(actor, session, "update_model", model_id, request_id)
    return updated


def delete_model(*, actor: User, session: AsyncSession, model_id: str, request_id: str) -> str:
    try:
        runtime_config.delete_model(model_id)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    _audit_runtime(actor, session, "delete_model", model_id, request_id)
    return model_id


def activate_model(*, actor: User, session: AsyncSession, model_id: str, request_id: str) -> dict:
    try:
        model = runtime_config.activate_model(model_id)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    _audit_runtime(actor, session, "activate_model", model_id, request_id)
    return model


def agent_status(graph_service) -> list[dict]:
    """返回 Agent 清单：中文名、职责、分组、加载状态、以及当前的独立模型端点覆盖。

    graph_service 是运行时实例，存在即视为工作流已加载。模型端点回填的是
    runtime_config 里该 Agent 的原始覆盖（没配的字段不出现），前端据此显示「继承全局」。
    """
    loaded = graph_service is not None
    overrides = runtime_config.agents_overview()
    result = []
    for item in AGENT_CATALOG:
        result.append({
            "name": item["name"],
            "label": item["label"],
            "group": item["group"],
            "description": item["description"],
            "loaded": loaded,
            "model_config": overrides.get(item["name"], {}),
        })
    return result


def set_agent_config(*, actor: User, session: AsyncSession, name: str, payload, request_id: str) -> dict:
    """改单个 Agent 的独立模型端点。校验失败抛 Conflict，成功写审计（不记 key 明文）。"""
    if name not in _AGENT_BY_NAME:
        raise NotFound("Agent 不存在")
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    try:
        runtime_config.set_agent(name, patch)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    chat_repo.audit(
        session,
        actor_user_id=actor.id,
        action="update_agent_config",
        resource_type="agent_config",
        resource_id=name,
        result="success",
        request_id=request_id,
    )
    return {
        "name": name,
        "label": _AGENT_BY_NAME[name]["label"],
        "model_config": runtime_config.agent_override(name),
    }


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
