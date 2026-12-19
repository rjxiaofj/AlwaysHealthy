from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import business_today
from app.agents import meal_plan, plan as plan_agent
from app.api.deps import current_user, db_session
from app.core.exceptions import Conflict, IllegalPlan, InvalidHealthData, NotFound
from app.core.response import ok
from app.db.models import User
from app.schemas.plan import (
    TasteFeedbackIn,
    AdjustmentFeedbackIn,
    CheckinIn,
    PlanAdjustIn,
    PlanApproveIn,
    PlanGenerateIn,
    PlanRenameIn,
    PlanShiftIn,
    TaskPatchIn,
    DayMealsIn,
)
from app.services import (
    assessment_service,
    change_card_service,
    plan_service,
    profile_service,
    taste_service,
    tracking_service,
)
from app.tools import plan_validator

router = APIRouter(tags=["plan"])


@router.post("/plans/generate")
async def generate_plan(
    request: Request,
    payload: PlanGenerateIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    latest = await assessment_service.latest_full(session, user.id)
    if latest is None:
        raise Conflict("没有可用的评估记录，先完成一次评估")
    if not plan_validator.is_valid_duration(payload.duration_days):
        raise IllegalPlan(plan_validator.DURATION_RULE_MSG)

    start = payload.start_date or business_today()
    allergies = await profile_service.allergy_names(session, user.id)
    meals = await meal_plan.generate_meals(
        payload.duration_days,
        start,
        allergies=allergies,
        dimensions=[item["dimension"] for item in latest["recommendations"] if item.get("dimension")],
        llm=request.app.state.llm,
        # 菜谱要跟知识库里的膳食依据对齐，不是让模型凭空编
        retriever=request.app.state.retriever,
        # 目标决定三餐结构：增肌和减脂不该拿到同一份菜谱
        goal=payload.goal,
    )
    draft = plan_agent.build(
        latest["recommendations"],
        payload.duration_days,
        start_date=start,
        goal=payload.goal,
        meal_tasks=meals,
    )
    validation = plan_validator.validate(draft)
    if not validation["ok"]:
        raise IllegalPlan("；".join(validation["errors"]))

    plan = await plan_service.persist_draft(session, user.id, draft, latest["id"])
    detail = await plan_service.detail(session, user.id, plan.id)
    return ok(request, detail)


@router.get("/plans")
async def list_plans(
    request: Request,
    include_cancelled: bool = Query(default=False, description="连已取消计划一起返回，用于折叠的历史区"),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(request, await plan_service.list_plans(session, user.id, include_cancelled))


@router.patch("/plans/{plan_id}/title")
async def rename_plan(
    plan_id: UUID,
    payload: PlanRenameIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """改计划名称。只动标题，不建新版本、不碰任务与打卡记录。"""
    plan = await plan_service.rename_plan(session, user.id, plan_id, payload.title)
    return ok(request, {"id": str(plan.id), "title": plan.title}, "计划名称已更新")


@router.get("/plans/{plan_id}")
async def plan_detail(
    plan_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    return ok(request, await plan_service.detail(session, user.id, plan_id))


@router.post("/plans/{plan_id}/approve")
async def approve_plan(
    plan_id: UUID,
    payload: PlanApproveIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    await plan_service.approve(session, user.id, plan_id, payload.version_id)
    # 对话里的修改记录卡跟着改状态。计划页的确认不走聊天流，服务层拿不到会话，
    # 只能按版本反查。漏了这一步卡会永远停在「待确认」
    await change_card_service.update_status_by_version(session, user.id, payload.version_id, "approved")
    await session.commit()
    return ok(request, await plan_service.detail(session, user.id, plan_id))


@router.post("/plans/{plan_id}/versions/{version_id}/reject")
async def reject_version(
    plan_id: UUID,
    version_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    message = await plan_service.reject_version(session, user.id, plan_id, version_id)
    await change_card_service.update_status_by_version(session, user.id, version_id, "rejected")
    await session.commit()
    return ok(request, await plan_service.detail(session, user.id, plan_id), message)


@router.delete("/plans/{plan_id}/versions/{version_id}/tasks/{task_id}")
async def remove_draft_task(
    plan_id: UUID,
    version_id: UUID,
    task_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    await plan_service.remove_draft_task(session, user.id, plan_id, version_id, task_id)
    return ok(request, await plan_service.detail(session, user.id, plan_id))


@router.post("/plans/{plan_id}/adjust")
async def adjust_plan(
    plan_id: UUID,
    payload: PlanAdjustIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    version = await plan_service.adjust(session, user.id, plan_id, payload.reason)
    return ok(request, {"version_id": str(version.id), "version_no": version.version_no})


@router.post("/plans/{plan_id}/shift")
async def shift_plan(
    plan_id: UUID,
    payload: PlanShiftIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    await plan_service.shift(session, user.id, plan_id, payload.start_date, payload.reason or "")
    return ok(request, await plan_service.detail(session, user.id, plan_id))


@router.post("/plans/{plan_id}/adjustment-feedback")
async def adjustment_feedback(
    plan_id: UUID,
    payload: AdjustmentFeedbackIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    data = await plan_service.submit_adjustment_feedback(
        session, user.id, plan_id, payload.version_id, payload.feedback
    )
    return ok(request, data)


@router.post("/plans/{plan_id}/cancel")
async def cancel_plan(
    plan_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    await plan_service.cancel(session, user.id, plan_id)
    return ok(request, None, "计划已取消")


@router.post("/plans/{plan_id}/pause")
async def pause_plan(
    plan_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """暂停：任务变只读、不再生成提醒，打卡数据一条不动。"""
    plan = await plan_service.pause(session, user.id, plan_id)
    return ok(request, await plan_service.detail(session, user.id, plan.id), "计划已暂停")


@router.post("/plans/{plan_id}/resume")
async def resume_plan(
    plan_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    plan = await plan_service.resume(session, user.id, plan_id)
    return ok(request, await plan_service.detail(session, user.id, plan.id), "计划已恢复")


@router.delete("/plans/{plan_id}")
async def delete_plan(
    plan_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """彻底删除。写清后果：连带任务与打卡记录一起消失，不可恢复。"""
    await plan_service.remove(session, user.id, plan_id)
    return ok(request, None, "计划已删除")


@router.post("/plans/{plan_id}/report")
async def plan_tracking_report(
    plan_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    detail = await tracking_service.generate_report(session, user.id, plan_id)
    return ok(request, detail)


@router.get("/plans/{plan_id}/versions")
async def plan_versions(
    plan_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    detail = await plan_service.detail(session, user.id, plan_id)
    return ok(request, detail["versions"])


@router.get("/plans/{plan_id}/tasks")
async def plan_tasks(
    plan_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    detail = await plan_service.detail(session, user.id, plan_id)
    return ok(request, detail["tasks"])


@router.post("/tasks/{task_id}/checkins")
async def submit_checkin(
    task_id: UUID,
    payload: CheckinIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    record = await plan_service.checkin(session, user.id, task_id, payload)

    # 口味反馈与打卡一起提交：打完卡顺手点一下，不填也不影响打卡。
    # 反馈失败不该让打卡失败——用户的核心动作是打卡，口味是附加项
    taste_result = None
    if payload.taste_verdict:
        try:
            taste_result = await taste_service.record_feedback(
                session, user.id, task_id, payload.taste_verdict, payload.feedback
            )
        except ValueError as exc:
            taste_result = {"error": str(exc)}

    return ok(
        request,
        {
            "id": str(record.id),
            "task_id": str(record.task_id),
            "status": record.status,
            "feedback": record.feedback,
            "checkin_date": record.checkin_date,
            "checkin_at": record.checkin_at,
            "taste_feedback": taste_result,
        },
    )


@router.post("/tasks/{task_id}/taste-feedback")
async def submit_taste_feedback(
    task_id: UUID,
    payload: TasteFeedbackIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """单独提交口味反馈，不改打卡状态。

    吃完才评价，此时这一顿往往已经打过卡了。走打卡接口会把状态再写一遍，
    还可能因为重复提交撞上校验；这里只动口味记录。
    """
    try:
        result = await taste_service.record_feedback(session, user.id, task_id, payload.verdict, payload.note)
    except NotFound:
        raise
    except ValueError as exc:
        raise IllegalPlan(str(exc)) from exc
    return ok(request, result)


@router.patch("/plans/{plan_id}/days/{date}/meals")
async def update_day_meals(
    plan_id: UUID,
    # 形参不能叫 date：会把上面 from datetime import date 的模块名遮住，
    # 里面再调 date.fromisoformat 就成了拿字符串调方法，直接 500
    date: str,
    payload: DayMealsIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    """只替换某一天的三餐，不动其他日期。"""
    from datetime import date as date_cls

    try:
        day = date_cls.fromisoformat(date)
    except ValueError as exc:
        raise InvalidHealthData("日期格式不正确") from exc
    plan = await plan_service.detail(session, user.id, plan_id)
    if plan["start_date"] > day or day > plan["end_date"]:
        raise IllegalPlan("日期不在计划周期内")
    allergies = await profile_service.allergy_names(session, user.id)
    # 用户写的那句话必须带进生成器。之前这里收了 note 却没往下传，
    # 改餐等于把三餐重新摇一遍，「想吃辣」这种要求完全落不了地
    meals = await meal_plan.generate_meals_for_day(
        day,
        allergies=allergies,
        dimensions=[item for item in plan.get("dimensions", [])],
        preference=payload.note or "",
        llm=request.app.state.llm,
        retriever=request.app.state.retriever,
        # 改某天的三餐也要守住整份计划的目标
        goal=plan.get("goal"),
    )
    await plan_service.replace_day_meals(session, user.id, plan_id, day, meals)
    return ok(request, await plan_service.detail(session, user.id, plan_id), "这天的饮食已更新")


@router.patch("/tasks/{task_id}")
async def patch_task(
    task_id: UUID,
    payload: TaskPatchIn,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(db_session),
):
    task = await plan_service.patch_task(session, user.id, task_id, payload)
    return ok(
        request,
        {
            "id": str(task.id),
            "scheduled_date": task.scheduled_date,
            "scheduled_time": task.scheduled_time,
            "reminder_enabled": task.reminder_enabled,
        },
    )
