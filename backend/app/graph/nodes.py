from typing import Any
from uuid import UUID

from langgraph.types import interrupt

from app.core.logging import get_logger
from app.core.timeutil import business_today, to_business_date
from app.agents import (
    data_collector,
    health_tracking,
    intervention,
    meal_plan,
    plan,
    plan_adjust,
    report,
    risk_assessment,
    supervisor,
)
from app.agents.emergency_response import render_emergency
from app.agents.emergency_router import get_router
from app.agents.profile_validator import validate as validate_profile
from app.core.exceptions import NotFound
from app.db.models import HealthPlan
from app.graph.deps import GraphDeps
from app.graph.state import HealthState
from app.repositories import health as health_repo
from app.repositories import plan as plan_repo
from app.services import (
    assessment_service,
    plan_service,
    profile_service,
    taste_service,
    tracking_service,
)
from app.tools import histories as history_tools
from app.tools import plan_validator
from app.tools.metrics import METRIC_DEFS, SNAPSHOT_METRICS

log = get_logger(__name__)


def _last_text(state: HealthState) -> str:
    messages = state.get("messages") or []
    if not messages:
        return ""
    content = getattr(messages[-1], "content", "")
    return content if isinstance(content, str) else str(content)


def _recent_history(state: HealthState, limit: int = 4) -> str:
    """提取最近几轮对话摘要，供意图识别与咨询节点理解指代与追问。

    过滤历史里触发过急救规则的消息与急救模板回复：否则用户前一轮说过急症词，
    下一轮正常查血压时模型会把旧急症又拿出来告警一遍。
    """
    messages = state.get("messages") or []
    if len(messages) <= 1:
        return ""
    router = get_router()
    lines: list[str] = []
    for msg in messages[-(limit + 1) : -1]:
        role = getattr(msg, "type", "") or getattr(msg, "role", "")
        label = "用户" if role in ("human", "user") else "助手"
        content = getattr(msg, "content", "")
        text = (content if isinstance(content, str) else str(content)).strip()
        if not text:
            continue
        if router.check(text) or "心理援助热线 12356" in text or "紧急安全提示" in text or "紧急提示：" in text:
            continue
        lines.append(f"{label}：{text[:180]}")
    return "\n".join(lines)


def _fmt_metric_value(value: float) -> str:
    return f"{int(value)}" if float(value).is_integer() else f"{value:g}"


async def _build_user_context(
    deps: GraphDeps,
    user_id_raw: str,
    *,
    include_assessment: bool = True,
) -> str:
    """按当前 user_id 读取只读个人档案与已确认指标，供咨询切题回答使用。"""
    if not user_id_raw or getattr(deps, "session_factory", None) is None:
        return ""
    try:
        user_id = UUID(user_id_raw)
    except ValueError:
        return ""
    parts: list[str] = []
    latest_records: dict[str, Any] = {}
    histories: list[Any] = []
    latest = None
    try:
        async with deps.session_factory() as session:
            snapshot, _ = await profile_service.build_snapshot(session, user_id)
            latest_records = await health_repo.latest_metrics(
                session, user_id, (*SNAPSHOT_METRICS, "heart_rate")
            )
            histories = await health_repo.histories_of(session, user_id)
            if include_assessment:
                latest = await assessment_service.latest_full(session, user_id)
            active = await plan_repo.active_plan(session, user_id)
    except Exception as exc:  # noqa: BLE001  背景读取失败不阻塞主咨询
        log.warning("build user context failed user=%s err=%s", user_id_raw, exc)
        return ""

    if isinstance(snapshot, dict):
        basics: list[str] = []
        if snapshot.get("sex"):
            basics.append(f"性别:{'男' if snapshot['sex'] == 'male' else '女'}")
        age = snapshot.get("age") or snapshot.get("age_years")
        if age:
            basics.append(f"年龄:{age}岁")
        if snapshot.get("height_cm"):
            basics.append(f"身高:{_fmt_metric_value(snapshot['height_cm'])}cm")
        if snapshot.get("weight_kg"):
            weight_rec = latest_records.get("weight_kg")
            weight_date = (
                f"（记录于 {to_business_date(weight_rec.measured_at)}）"
                if weight_rec and getattr(weight_rec, "measured_at", None)
                else ""
            )
            basics.append(f"体重:{_fmt_metric_value(snapshot['weight_kg'])}kg{weight_date}")
        if snapshot.get("bmi"):
            basics.append(f"BMI:{snapshot['bmi']}")
        if basics:
            parts.append("基础档案：" + "，".join(basics))

        # 优先读带测量日期的已确认指标记录，同时兼容 build_snapshot 顶层字段（不含未确认设备读数）
        m_items: list[str] = []
        sbp_rec = latest_records.get("systolic_bp")
        dbp_rec = latest_records.get("diastolic_bp")
        sbp_val = float(sbp_rec.value) if sbp_rec is not None else snapshot.get("systolic_bp")
        dbp_val = float(dbp_rec.value) if dbp_rec is not None else snapshot.get("diastolic_bp")
        if sbp_val is not None and dbp_val is not None:
            bp_rec = sbp_rec or dbp_rec
            date_note = f"（记录于 {to_business_date(bp_rec.measured_at)}）" if bp_rec and getattr(bp_rec, "measured_at", None) else ""
            m_items.append(f"血压:{_fmt_metric_value(sbp_val)}/{_fmt_metric_value(dbp_val)}mmHg{date_note}")
        elif sbp_val is not None:
            date_note = f"（记录于 {to_business_date(sbp_rec.measured_at)}）" if sbp_rec and getattr(sbp_rec, "measured_at", None) else ""
            m_items.append(f"收缩压:{_fmt_metric_value(sbp_val)}mmHg{date_note}")
        elif dbp_val is not None:
            date_note = f"（记录于 {to_business_date(dbp_rec.measured_at)}）" if dbp_rec and getattr(dbp_rec, "measured_at", None) else ""
            m_items.append(f"舒张压:{_fmt_metric_value(dbp_val)}mmHg{date_note}")

        other_codes = (
            "fasting_glucose",
            "hba1c",
            "heart_rate",
            "ldl_c",
            "hdl_c",
            "triglycerides",
            "sleep_hours",
            "waist_cm",
        )
        for code in other_codes:
            rec = latest_records.get(code)
            val = float(rec.value) if rec is not None else snapshot.get(code)
            if val is None:
                continue
            mdef = METRIC_DEFS.get(code)
            label = mdef.label if mdef else code
            unit = mdef.unit if mdef else ""
            date_note = f"（记录于 {to_business_date(rec.measured_at)}）" if rec and getattr(rec, "measured_at", None) else ""
            m_items.append(f"{label}:{_fmt_metric_value(val)}{unit}{date_note}")
        if m_items:
            parts.append("最近已确认指标（来源：个人档案与指标记录）：" + "，".join(m_items))

        personal_hist = [
            history_tools.display_name(h.condition_code, getattr(h, "condition_label", None))
            for h in histories
            if getattr(h, "history_type", "") == "personal" and getattr(h, "condition_code", "")
        ]
        if personal_hist:
            parts.append("个人既往史：" + "、".join(dict.fromkeys(personal_hist)))
        family_hist = [
            history_tools.display_name(h.condition_code, getattr(h, "condition_label", None))
            for h in histories
            if getattr(h, "history_type", "") == "family" and getattr(h, "condition_code", "")
        ]
        if family_hist:
            parts.append("家族史：" + "、".join(dict.fromkeys(family_hist)))

        allergies = snapshot.get("allergies") or []
        if allergies:
            parts.append("过敏史：" + "、".join(str(a) for a in allergies))

    if latest:
        dims = [
            f"{risk_assessment.DIMENSION_NAMES.get(d['dimension'], d['dimension'])}({d['level']})"
            for d in latest.get("dimensions", [])
        ]
        parts.append(f"最近评估（总体{latest.get('overall_level', '信息不足')}）：" + "、".join(dims))

    if active is not None:
        goal_text = f"（目标：{active.goal}）" if getattr(active, "goal", None) else ""
        parts.append(f"当前执行中计划：{active.title}{goal_text}")

    return "\n".join(parts)


async def safety_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    hits = get_router().check(_last_text(state))
    if hits:
        return {
            "emergency_triggered": True,
            "emergency_reason": get_router().trigger_reason(hits),
            "matched_rules": [hit.rule_id for hit in hits],
            "urgency": "紧急",
            "workflow_status": "completed",
            "current_stage": "emergency",
            "reply": render_emergency(hits),
        }
    return {"emergency_triggered": False, "current_stage": "supervisor", "urgency": "非紧急"}


async def supervisor_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    text = _last_text(state)
    intent, llm_duration, llm_goal = await supervisor.detect_with_llm(
        text,
        llm=getattr(deps, "llm", None),
        history_context=_recent_history(state),
    )
    update: dict[str, Any] = {
        "user_intent": supervisor.describe(intent),
        "current_stage": "supervisor",
    }
    if intent in ("assessment", "plan_create", "plan_adjust"):
        # 调整时只有用户明确说了新周期才改。用户说「每天晚上7点去健身」，
        # 这句话里没有天数，直接取默认值会把 7 天的计划悄悄改成 14 天，
        # 标题也跟着变成「14天健康管理计划」——用户根本没要求改周期
        if intent != "plan_adjust" or llm_duration is not None or supervisor.has_explicit_duration(text):
            update["plan_duration_days"] = llm_duration or supervisor.plan_duration_from(text)
        # 用户原话里的目标（增肌/减脂）要一路带到餐食生成，不能只写在计划卡上
        goal = llm_goal or supervisor.plan_goal_from(text)
        if goal:
            update["plan_goal"] = goal

    # 要生成计划但一次评估都没做过：先走评估链路，别凭空造计划。
    # plan_create 是旁路，不经过 assess 和 intervene，拿不到任何风险维度，
    # 生成出来只有三餐。这里改判成评估，走完 collect → assess → plan 的完整链路，
    # 用户下一轮的计划才会真的按他的风险项排
    if intent == "plan_create":
        try:
            user_id = UUID(state["user_id"])
            async with deps.session_factory() as session:
                has_assessment = await assessment_service.latest_full(session, user_id) is not None
        except Exception:  # 查不到就按原意图走，不因为一次查询失败挡住流程
            has_assessment = True
        if not has_assessment:
            # 必须写路由表的键（health_assessment），不能写 detect() 的原始意图名。
            # 写错会落到 route_intent 的默认分支，直接变成咨询
            update["user_intent"] = supervisor.describe("assessment")
            update["current_stage"] = "supervisor"
            return update

    # 已经有执行中的计划时，"再做一份计划"要落成对这份计划的调整，而不是新建。
    # 新建会把旧计划顶成 superseded 藏进历史区，用户看到的就是「多了一份空计划、
    # 原来那份不见了」，打卡记录也跟着断开
    # 明确要走调整时，同样要找到「调整哪一份」。
    # 原先只有 plan_create 才查当前计划，plan_adjust 这条路上
    # adjust_target_plan_id 一直是空的，adjust_node 拿不到原任务，
    # 于是只能当成「从零生成」，用户说改时间却被新增了一条重复任务
    if intent in ("plan_create", "plan_adjust"):
        try:
            user_id = UUID(state["user_id"])
            async with deps.session_factory() as session:
                existing = await plan_repo.plans_of(session, user_id, status="active")
        except Exception:  # 查不到就按新建走，不能因为一次查询失败挡住主流程
            existing = []
        if existing:
            if intent == "plan_create":
                update["user_intent"] = "plan_adjust"
            update["adjust_target_plan_id"] = str(existing[0].id)
            update["current_stage"] = "supervisor"
    return update


async def collect_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    user_id = UUID(state["user_id"])
    async with deps.session_factory() as session:
        snapshot, version = await profile_service.build_snapshot(session, user_id)

    # 画像确认点选「需要补充」时，补充的文字就是这一轮唯一的新输入。它与原始描述
    # 走同一套抽取，否则用户填的纠错值只进 human_feedback、碰不到快照，评估还是旧数据。
    # 两段分开抽再让补充覆盖原文：原文里「体重88」在补充「体重其实是92」前面，
    # 合在一起检索只会取到第一个匹配，纠错值永远盖不过旧值
    extracted = data_collector.extract(_last_text(state))
    supplement = state.get("human_feedback") or ""
    corrected: dict[str, Any] = {}
    corrections: list[dict[str, Any]] = []
    if supplement:
        corrected = data_collector.extract(supplement)
        extracted = {**extracted, **corrected}
        # 记下补充里真正改掉的字段：对话里要有一张「答案已更正」的卡片，
        # 让用户看见这次纠正改了哪几项、从多少变成多少。
        # 只算补充文字抽出来的值，原文重抽出来的不算改动
        for field, after in corrected.items():
            before = snapshot.get(field)
            if before is None or before == after:
                continue
            corrections.append({"field": field, "before": before, "after": after})
        reply = data_collector.describe_captured(corrected) if corrected else "这段补充没有识别出可结构化的数值，已按原描述继续。"
    else:
        reply = data_collector.describe_captured(extracted)

    merged = data_collector.merge_into(snapshot, extracted)

    # 过敏源走独立的抽取口径：它既不是数值指标也不进快照，而是既往史的一条记录。
    # 「我对花生过敏」新增、「我现在对花生不过敏了」移除，两者按句序合并，后说的算。
    # 补充文本一并扫描，用户在画像确认点补一句过敏也能落库。
    allergy_text = _last_text(state) + "。" + (supplement or "")
    allergy_updates = data_collector.extract_allergens(allergy_text)

    # 既往史的抽取走另一条口径。它与过敏源的关键差别：condition_code 会被
    # 规则引擎的 cvd_history 直接消费，AI 擅自把「血压高」改写成 hypertension
    # 就等于改判定结果。所以这一项只产出候选，必须过确认卡才落库。
    history_updates = data_collector.extract_histories(allergy_text)

    # 档案维护轮（比如只说了「我对花生过敏」）：只落过敏源，不追问问卷，也不进评估。
    maintenance = state.get("user_intent") == "profile_maintenance"
    if maintenance:
        lines: list[str] = []
        if allergy_updates["add"]:
            lines.append("已记录过敏源：" + "、".join(allergy_updates["add"]) + "。")
        if allergy_updates["remove"]:
            lines.append("已移除过敏源：" + "、".join(allergy_updates["remove"]) + "。")
        reply = "".join(lines) or "没有识别到需要更新的档案内容，可以告诉我具体要改什么。"
        return {
            "profile_snapshot": merged,
            "profile_version": version,
            "collect_round": int(state.get("collect_round", 0)) + 1,
            "human_feedback": "",
            "profile_note": "",
            "allergy_updates": allergy_updates,
            # 维护轮里说了病史也要过确认卡，不因为是维护轮就直接落库
            "history_updates": history_updates,
            "reply": reply,
            "current_stage": "data_collector",
        }

    questions = data_collector.follow_up_questions(merged)
    if questions:
        reply += "还需要确认：" + "；".join(f"{q}" for q in questions) + "。"

    if allergy_updates["add"]:
        reply += "已记录过敏源：" + "、".join(allergy_updates["add"]) + "。"
    if allergy_updates["remove"]:
        reply += "已移除过敏源：" + "、".join(allergy_updates["remove"]) + "。"

    return {
        "profile_snapshot": merged,
        "profile_version": version,
        "collect_round": int(state.get("collect_round", 0)) + 1,
        # 补充值已经吃进快照，再留着会让下一次 plan_node 误以为是计划修改意见
        "human_feedback": "",
        # 抽不出字段的补充仍要在评估局限里留一句，不能因为结构化为空就整段丢掉
        "profile_note": supplement if supplement and not corrected else "",
        # 本次纠正真正改掉的字段，由 graph_service 落成「答案已更正」卡
        "profile_corrections": corrections,
        "allergy_updates": allergy_updates,
        "history_updates": history_updates,
        "reply": reply,
        "current_stage": "data_collector",
    }


def _history_candidates(state: HealthState) -> list[dict[str, str]]:
    """把本轮抽到的既往史候选摊平成一串，每项带一个稳定 id。

    id 用「类型-序号」，不用编码本身：同一句里可能同时出现「我爸有高血压」和
    「我本人没有高血压」，编码相同但这是两条完全不同的事，拿编码当 id 会撞。
    """
    updates = state.get("history_updates") or {}
    items: list[dict[str, str]] = []
    index = 0
    for action in ("add", "remove"):
        for item in updates.get(action) or []:
            items.append({**item, "id": f"h{index}", "action": action})
            index += 1
    return items


async def review_history_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    """既往史确认点。

    AI 可以从对话里认出病名，但不能替用户决定记成什么。用户说了「血压高」，
    规范名「高血压」只作为建议摆出来，改不改、记不记都由用户点。
    被拒绝（verbatim）时按原话保留，不丢条目——用户说过的事实不该被 AI 的
    规范化建议顺手抹掉。
    """
    items = _history_candidates(state)
    if not items:
        return {"approval_status": "skip", "current_stage": "history_review"}

    decision = interrupt(
        {
            "approval_type": "history",
            "summary": {"items": items},
            "message": "识别到你在描述自己的或家族的病史，请逐条确认怎么记录",
        }
    )
    payload = decision if isinstance(decision, dict) else {}
    # 整卡「都不记」：直接丢掉全部候选，不进档案
    if payload.get("decision") == "reject":
        return {"approval_status": "reject", "history_resolved": [], "current_stage": "history_review"}
    choices = {str(item.get("id")): str(item.get("choice") or "") for item in payload.get("choices") or []}
    # 前端漏传的条目一律按原话记：宁可留一条原话，也不要悄悄丢掉用户说过的病
    resolved: list[dict[str, str]] = []
    for item in items:
        choice = choices.get(item["id"]) or "verbatim"
        if choice not in ("normalized", "verbatim", "drop"):
            choice = "verbatim"
        resolved.append({**item, "resolution": choice})
    return {
        "approval_status": "approve",
        "history_resolved": resolved,
        "current_stage": "history_review",
    }


async def validate_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    snapshot = state.get("profile_snapshot", {})
    result = validate_profile(snapshot)

    if not result["ok"]:
        return {
            "validation_result": result,
            "missing_fields": result["missing_fields"],
            "workflow_status": "waiting_user",
            "requires_confirmation": False,
            "reply": "这部分数据暂时不能进入评估：" + "；".join(result["errors"]),
            "current_stage": "profile_validator",
        }

    needs_review = bool(result["assessable_dimensions"])
    reply = state.get("reply", "")
    if result["warnings"]:
        reply += "提醒：" + "；".join(result["warnings"]) + "。"

    return {
        "validation_result": result,
        "missing_fields": result["missing_fields"],
        "requires_confirmation": needs_review,
        "reply": reply,
        "current_stage": "profile_validator",
    }


async def review_profile_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    snapshot = state.get("profile_snapshot", {})
    decision = interrupt(
        {
            "approval_type": "profile",
            "summary": {
                "age": snapshot.get("age"),
                "sex": snapshot.get("sex"),
                "height_cm": snapshot.get("height_cm"),
                "weight_kg": snapshot.get("weight_kg"),
                "waist_cm": snapshot.get("waist_cm"),
                "bmi": snapshot.get("bmi"),
                "systolic_bp": snapshot.get("systolic_bp"),
                "diastolic_bp": snapshot.get("diastolic_bp"),
                "missing_fields": state.get("missing_fields", []),
                "warnings": state.get("validation_result", {}).get("warnings", []),
            },
            "message": "请确认以上健康信息是否准确，确认后才会进入风险评估",
        }
    )
    payload = decision if isinstance(decision, dict) else {"decision": "approve"}
    action = payload.get("decision", "approve")
    if action == "reject":
        return {
            "approval_status": "reject",
            "workflow_status": "completed",
            "current_stage": "human_review",
            "reply": "已取消本次评估，没有生成评估记录。你可以补充信息后重新发起。",
        }
    if action == "modify":
        feedback = (payload.get("feedback") or "").strip()
        if not feedback:
            # 补充为空时留在原地重新弹确认，不能带着旧快照往下跑
            return {
                "approval_status": "modify",
                "human_feedback": "",
                "current_stage": "human_review",
                "reply": "没有收到要补充的内容，请写出要修改的数值，例如「体重其实是92公斤」。",
            }
        # 回采集重抽：这条分支由 route_after_profile_review 送回 collect
        return {
            "approval_status": "modify",
            "human_feedback": feedback,
            "current_stage": "human_review",
        }
    return {
        "approval_status": action,
        "human_feedback": payload.get("feedback", ""),
        "current_stage": "human_review",
    }


async def assess_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    snapshot = dict(state.get("profile_snapshot", {}))
    note = state.get("profile_note") or ""
    result = await risk_assessment.assess(snapshot, deps.retriever, deps.llm, use_llm=deps.llm.ready)
    if note:
        for data in result["dimensions"].values():
            data.setdefault("limitations", []).append(f"用户补充说明：{note}")
    return {
        "risk_result": result,
        "urgency": result["urgency"],
        # 只在本次评估里引用一次，留着会被同 thread 的下一轮评估重复追加
        "profile_note": "",
        "current_stage": "risk_assessment",
    }


async def intervene_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    recommendations = intervention.build(state["risk_result"])
    return {"recommendations": recommendations, "current_stage": "intervention"}


async def plan_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    duration = int(state.get("plan_duration_days", 14))
    feedback = state.get("human_feedback") or ""
    reason = feedback or "首次生成"
    snapshot = state.get("profile_snapshot", {})
    recommendations = state.get("recommendations", [])

    # 确认卡上点「要求修改」且已有草稿任务时，走增量修改：只改用户提到的项，
    # 保留原有三餐与其他每日活动，避免说「每晚7点半健身」把其余计划全部删掉。
    # 例外：明确要求控制每日任务数上限（如「每天只安排两项」）需要按上限重排结构，不走单条增量
    existing_draft = state.get("plan_draft") or {}
    existing_tasks = list(existing_draft.get("tasks") or [])
    if feedback.strip() and existing_tasks and plan.daily_task_limit(feedback) is None:
        non_meal = [t for t in existing_tasks if t.get("category") != "meal"]
        meal_tasks = [t for t in existing_tasks if t.get("category") == "meal"]
        llm = getattr(deps, "llm", None)
        adjustment = None
        if llm is not None and getattr(llm, "ready", False) and non_meal:
            raw = await llm.try_complete(
                "你是计划编辑助手。你只负责定位要修改的那一条任务，不改其他内容。",
                plan_adjust.build_adjust_prompt(feedback, non_meal, int(existing_draft.get("duration_days") or duration)),
                temperature=0.1,
                agent="plan",
            )
            if raw:
                adjustment = plan_adjust.parse_adjust_response(raw)
        if adjustment is None:
            adjustment = plan_adjust.fallback_adjustment(feedback, non_meal)
        adjustment = _normalize_adjustment(feedback, non_meal, adjustment)
        draft_start = existing_draft.get("start_date") or business_today()
        draft_days = int(existing_draft.get("duration_days") or duration)
        adjusted, _changed, _removed = plan_adjust.apply_adjustment(non_meal, adjustment, draft_start, draft_days)
        merged_draft = {
            **existing_draft,
            "tasks": [*adjusted, *meal_tasks],
            "change_reason": feedback[:120],
        }
        return {"plan_draft": merged_draft, "human_feedback": "", "current_stage": "plan"}

    # 逐日三餐：按过敏源、风险维度与用户目标让模型给具体菜名，模型不可用回落到内置轮换。
    # goal 必须传下去：早先只写进计划卡，餐食生成完全不知道用户要增肌还是减脂
    # 原话目标优先：用户说增肌就是这个计划的主目标，风险维度只是要兼顾的方向
    goal = state.get("plan_goal") or state.get("validation_result", {}).get("goal") or feedback
    # 长期口味档案同样要读：新建计划也要贴近用户已经表达过的偏好，
    # 不能每份新计划都从「什么都不知道」开始
    taste_profile, kept_dishes = await _taste_inputs(deps, state.get("user_id") or "")
    meals = await meal_plan.generate_meals(
        duration,
        business_today(),
        allergies=snapshot.get("allergies") or [],
        dimensions=[item["dimension"] for item in recommendations if item.get("dimension")],
        llm=getattr(deps, "llm", None),
        retriever=getattr(deps, "retriever", None),
        goal=goal,
        taste_profile=taste_profile,
        preference=feedback,
        kept_dishes=kept_dishes,
    )
    draft = plan.build(
        recommendations,
        duration,
        start_date=business_today(),
        # 与上面交给餐食生成的 goal 同一口径。这里传 validation_result 的话，
        # 用户明确说的「增肌」就丢了，卡上写的是「保持现有作息」，
        # 跟他自己说的话对不上
        goal=goal,
        change_reason=reason,
        # 修改意见里带明确每日任务上限时才动结构，模糊表述不猜数字
        max_daily_tasks=plan.daily_task_limit(feedback),
        meal_tasks=meals,
    )
    # 反馈已被这一版消费，留着会被同一 thread 的下一次采集当成画像补充
    return {"plan_draft": draft, "human_feedback": "", "current_stage": "plan"}


async def plan_create_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    """从零生成计划：先问清周期与目标，拿到回答再生成草稿。

    用户说「做一份增肌计划」时手里没有可调整的旧计划，不能走 adjust。
    第一轮发确认卡（waiting_user），用户回传后本节点再落草稿，之后接
    validate_plan → review_plan 的既有链路。

    已经有一份执行中的计划时，这里必须转成对它的调整：新建会把旧计划顶成
    superseded 藏进历史区，用户看到的是「多出来一份空计划、原来那份不见了」，
    前几天的打卡记录也跟着断开。
    """
    duration = int(state.get("plan_duration_days", 14))
    feedback = state.get("human_feedback") or ""
    # 确认卡补答里说了新目标时用它覆盖原话目标
    goal_override = ""

    # 已有执行中的计划时不再问「要不要新建」：用户说的其实是「改一下」，
    # 多问一轮周期只会让他以为又要从头做一份
    existing_plan = await _active_plan_id(state, deps)

    if not feedback and not existing_plan:
        raw_text = _last_text(state)
        duration_note = ""
        # 如果用户口头提了一个非合法天数（如「5天」「10天」），在确认卡明说已按规则对齐
        raw_day = supervisor.raw_day_mention(raw_text)
        if raw_day is not None and raw_day != duration:
            duration_note = f"说明：计划仅支持 7 天倍数或按月/年定制，已将「{raw_day}天」自动对齐为 {duration} 天"
        decision = interrupt(
            {
                "approval_type": "plan_draft",
                "summary": {
                    "title": "新建健康计划",
                    "duration_days": duration,
                    "duration_label": plan_validator.format_duration_label(duration),
                    "duration_note": duration_note,
                    "goal": state.get("plan_goal") or state.get("validation_result", {}).get("goal") or "综合健康管理",
                    "tasks": [],
                    "task_count": 0,
                },
                "message": "需要先确认计划周期与目标，确认后会生成草稿供你检查",
            }
        )
        payload = decision if isinstance(decision, dict) else {"decision": "approve"}
        action = payload.get("decision", "approve")
        if action == "reject":
            return {
                "approval_status": "reject",
                "workflow_status": "completed",
                "current_stage": "plan_create",
                "reply": "已取消这次计划生成。",
            }
        user_note = (payload.get("feedback") or "").strip()
        if user_note:
            feedback = user_note
            # 卡上补的「7天」改的是周期，不是目标。duration 在进节点时就从
            # state 定死了，这里不重新解析的话，用户明明写了 7 天，生成的还是 14 天。
            # default=0 表示「这句话里没写周期」，没写就沿用原值，不能被默认 14 盖掉
            parsed = supervisor.plan_duration_from(user_note, default=0)
            if parsed:
                duration = parsed
            # 同理，卡上补「要增肌的」也改目标。不重新解析的话，
            # 用户在第一轮没说目标、补答时才说，餐食还是按通用三餐生成
            retry_goal = supervisor.plan_goal_from(user_note)
            if retry_goal:
                goal_override = retry_goal

    snapshot = state.get("profile_snapshot", {})
    recommendations = state.get("recommendations", [])
    # plan_create 是 supervisor 的旁路，不经过 assess → intervene，state 里没有
    # recommendations，也没有 profile_snapshot。不兜这一层，生成出来的计划只有三餐，
    # 没有任何监测与运动任务——用户看到「7天健康管理计划」，点开全是吃什么，一次血压都不用测。
    # 回落取最近一次评估的结论；一次评估都没有就明说先评估，不拿三餐冒充健康计划。
    if not recommendations:
        async with deps.session_factory() as session:
            latest = await assessment_service.latest_full(session, UUID(state["user_id"]))
            allergies = await profile_service.allergy_names(session, UUID(state["user_id"]))
        recommendations = [
            {**item, "evidence_sources": item.get("evidence_sources", [])}
            for item in (latest or {}).get("recommendations", [])
        ]
        snapshot = {**snapshot, "allergies": allergies}
        if not recommendations:
            return {
                "reply": "还没有可用的评估结论。先完成一次健康评估，我再按你的风险维度生成计划。",
                "workflow_status": "completed",
                "current_stage": "plan_create",
            }

    # 目标先算出来，餐食与计划卡用同一个口径。之前餐食这层完全收不到 goal：
    # 「增肌」只写进了计划卡的 goal 字段，三餐还是通用清淡模板
    plan_goal = (
        goal_override
        or state.get("plan_goal")
        or feedback
        or state.get("validation_result", {}).get("goal")
    )
    # 新建计划同样要读长期口味档案：用户上次说「红烧太咸」，
    # 这次新建计划不该又排一堆红烧
    taste_profile, kept_dishes = await _taste_inputs(deps, state.get("user_id") or "")
    meals = await meal_plan.generate_meals(
        duration,
        business_today(),
        allergies=snapshot.get("allergies") or [],
        dimensions=[item["dimension"] for item in recommendations if item.get("dimension")],
        llm=getattr(deps, "llm", None),
        retriever=getattr(deps, "retriever", None),
        goal=plan_goal,
        taste_profile=taste_profile,
        preference=feedback,
        kept_dishes=kept_dishes,
    )
    draft = plan.build(
        recommendations,
        duration,
        start_date=business_today(),
        goal=plan_goal,
        change_reason=feedback[:120] or "用户要求生成",
        # 用户在这条路上说「每天只安排两项」也要真的收任务，与 plan_node / adjust_node 同口径
        max_daily_tasks=plan.daily_task_limit(feedback),
        meal_tasks=meals,
    )
    return {
        "plan_draft": draft,
        "plan_validation": {},
        "approval_status": "",
        "human_feedback": "",
        "current_stage": "plan_create",
        # 目标计划 id 自己查一次，不依赖 state 传递：supervisor 那次 rewrite
        # 受 route_intent 与 checkpoint 时序影响，实测拿不到，这里兜住才算数
        "adjust_target_plan_id": existing_plan,
    }


async def _active_plan_id(state: HealthState, deps: GraphDeps) -> str:
    """当前是否有执行中的计划，有就返回它的 id（用于在原计划上出新版本）。"""
    hint = state.get("adjust_target_plan_id")
    if hint:
        return hint
    try:
        user_id = UUID(state["user_id"])
        async with deps.session_factory() as session:
            existing = await plan_repo.plans_of(session, user_id, status="active")
        return str(existing[0].id) if existing else ""
    except Exception:
        return ""


async def validate_plan_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    result = plan_validator.validate(state.get("plan_draft", {}))
    if not result["ok"]:
        return {
            "plan_validation": result,
            "workflow_status": "failed",
            "error_code": "INVALID_PLAN",
            "error_message": "；".join(result["errors"]),
            "reply": "计划没有通过校验，未生效：" + "；".join(result["errors"]),
            "current_stage": "plan_validator",
        }
    return {"plan_validation": result, "current_stage": "plan_validator"}


async def review_plan_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    draft = state.get("plan_draft", {})
    decision = interrupt(
        {
            "approval_type": "plan",
            "summary": {
                "title": draft.get("title"),
                "duration_days": draft.get("duration_days"),
                "goal": draft.get("goal"),
                "task_count": len(draft.get("tasks", [])),
                "warnings": state.get("plan_validation", {}).get("warnings", []),
            },
            "message": "计划需要你确认后才会生效，确认前可以要求修改",
        }
    )
    payload = decision if isinstance(decision, dict) else {"decision": "approve"}
    action = payload.get("decision", "approve")
    if action == "reject":
        return {
            "approval_status": "reject",
            "workflow_status": "completed",
            "current_stage": "human_review",
            "reply": "已放弃这份计划，没有写入生效版本。",
        }
    if action == "modify":
        return {
            "approval_status": "modify",
            "human_feedback": payload.get("feedback", "用户要求调整"),
            "retry_count": int(state.get("retry_count", 0)) + 1,
            "current_stage": "human_review",
        }
    return {"approval_status": "approve", "current_stage": "human_review"}


async def report_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    risk = state.get("risk_result", {})
    payload = report.build_assessment_report(
        state.get("profile_snapshot", {}),
        risk,
        state.get("recommendations", []),
        state.get("plan_draft"),
    )
    level = risk.get("overall_level", "信息不足")
    dims = risk.get("dimensions") or {}
    focus = [
        f"**{risk_assessment.DIMENSION_NAMES.get(k, k)}（{v.get('level')}）**"
        for k, v in dims.items()
        if isinstance(v, dict) and v.get("level") in ("高", "中")
    ]
    lines: list[str] = []
    if risk.get("urgency") == "需尽快就医":
        lines.append("**高危提示：本次评估存在需尽快就医项，请优先查看对应风险维度，暂不直接执行普通计划。**")
    lines.append(f"**健康评估已完成**｜总体风险：**{level}**")
    if focus:
        lines.append("需重点关注：" + "、".join(focus))
    lines.append("详细五维依据与完整报告请前往 **「健康评估」** 或 **「报告中心」** 查看；计划草稿可在 **「健康管理」** 页确认。")
    reply = "\n".join(lines)

    return {
        "report_payload": payload,
        "reply": reply,
        "workflow_status": "completed",
        "current_stage": "report",
    }


async def consult_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    question = _last_text(state)
    # 查询个人档案指标时（如「我上次记录的血压是多少？平时要注意什么？」）不注入最近健康评估摘要，
    # 避免模型把五维评估总结当成回答塞给用户。
    include_assessment = not supervisor._is_metric_lookup_question(question)
    user_context = await _build_user_context(
        deps,
        state.get("user_id") or "",
        include_assessment=include_assessment,
    )
    history_context = _recent_history(state)
    result = await risk_assessment.consult(
        question,
        deps.retriever,
        deps.llm,
        user_context=user_context,
        history_context=history_context,
    )
    return {
        "reply": result["answer"],
        "sources": result["sources"],
        "workflow_status": "completed",
        "current_stage": "consult",
    }


async def chat_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    """寒暄与能力询问。不检索、不落业务数据，也不进入任何评估链路。"""
    reply = await risk_assessment.chat(_last_text(state), deps.llm)
    return {
        "reply": reply,
        "sources": [],
        "workflow_status": "completed",
        "current_stage": "small_talk",
    }


async def track_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    user_id = UUID(state["user_id"])
    async with deps.session_factory() as session:
        active = await plan_repo.active_plan(session, user_id)
        if active is None:
            return {
                "reply": "当前没有生效中的计划。可以先完成一次评估，再到计划页生成计划。",
                "workflow_status": "completed",
                "current_stage": "health_tracking",
            }
        summary = await tracking_service.summary(session, user_id, active.id)

    return {
        "reply": health_tracking.narrate(summary),
        "workflow_status": "completed",
        "current_stage": "health_tracking",
    }


async def report_query_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    user_id = UUID(state["user_id"])
    async with deps.session_factory() as session:
        latest = await assessment_service.latest_full(session, user_id)

    if not latest:
        reply = "你还没有健康评估记录。需要评估时请直接说 **「帮我做一次健康评估」**，或前往 **「健康评估」** 页发起。"
    else:
        lines = [
            f"**最近一次健康评估**（{latest['created_at']:%Y-%m-%d %H:%M}）｜总体风险：**{latest['overall_level']}**",
        ]
        dims = latest.get("dimensions") or []
        focus_dims = [d for d in dims if d.get("level") in ("高", "中")]
        low_names = [
            risk_assessment.DIMENSION_NAMES.get(d["dimension"], d["dimension"])
            for d in dims
            if d.get("level") == "低"
        ]
        missing_notes = [
            f"{risk_assessment.DIMENSION_NAMES.get(d['dimension'], d['dimension'])}缺{'、'.join(d.get('missing_data') or [])}"
            for d in dims
            if d.get("level") == "信息不足" and d.get("missing_data")
        ]
        if focus_dims:
            for dim in focus_dims:
                name = risk_assessment.DIMENSION_NAMES.get(dim["dimension"], dim["dimension"])
                detail = (dim.get("explanation") or "").strip().replace("**", "")
                snippet = detail[:48] + ("…" if len(detail) > 48 else "")
                lines.append(f"- **{name}（{dim['level']}）**：{snippet or '需重点关注'}")
        elif low_names:
            lines.append(f"- **风险较低**：{'、'.join(low_names)}维度当前无重点风险项。")
        if missing_notes:
            lines.append(f"- **待补信息**：{'；'.join(missing_notes)}")

        recs = latest.get("recommendations") or []
        if recs:
            top = recs[0]
            first_action = (top.get("action_items") or [""])[0]
            tip = f"（{first_action}）" if first_action else ""
            lines.append(f"- **首要建议**：**{top.get('title', '健康建议')}**{tip}")

        lines.append("查看完整五维分析与详细依据，请前往 **「健康评估」** 或 **「报告中心」** 页面。")
        reply = "\n".join(lines)
    return {"reply": reply, "workflow_status": "completed", "current_stage": "report_query"}


async def _taste_inputs(deps: GraphDeps, user_id: str) -> tuple[dict[str, Any], list[str]]:
    """读长期口味档案，失败时按「没有偏好」继续。

    口味是优化项，不是生成计划的前提。数据库读不到时宁可少一层个性化，
    也不能让整份计划生不出来。
    """
    if not user_id:
        return {}, []
    factory = getattr(deps, "session_factory", None)
    if factory is None:
        return {}, []
    try:
        async with factory() as session:
            return await taste_service.build_generation_inputs(session, UUID(user_id))
    except Exception as exc:  # noqa: BLE001
        log.warning("taste profile unavailable user=%s err=%s", user_id, exc)
        return {}, []


async def _existing_meal_names(session, plan_id) -> list[str]:
    """取目标计划当前版本里已经用过的菜名。

    重新生成时把这些带进提示词，模型才不会端出同一批菜。
    用户说「怎么又是这些」时，光靠换目标措辞压不住。
    """
    if not plan_id:
        return []
    plan = await plan_service.detail(session, plan_id)
    version = plan.get("pending_version") or {}
    names: list[str] = []
    for task in version.get("tasks") or plan.get("tasks") or []:
        if task.get("category") != "meal":
            continue
        title = str(task.get("title") or "")
        # 「早餐 · 燕麦牛奶配水煮蛋」只留菜名部分，去掉槽位前缀
        dish = title.split("·", 1)[-1].strip() if "·" in title else title
        if dish and dish not in names:
            names.append(dish)
    return names


def _normalize_adjustment(
    feedback: str,
    non_meal: list[dict[str, Any]],
    adjustment: dict[str, Any],
) -> dict[str, Any]:
    """统一收敛模型或兜底产出的增量调整指令。

    1. 已有同类任务却返回 add 时，保留用户要求的新标题转成 update，不再用 retime 丢掉标题；
    2. 兜底只给分类没给 id 时，按分类补出稳定 task_id（草稿无 UUID 时用 title: 前缀），
       避免空 task_id 误伤其他任务。
    """
    if adjustment.get("action") == "add":
        want_task = adjustment.get("task") or {}
        want_category = want_task.get("category")
        same_kind = [task for task in non_meal if task.get("category") == want_category]
        if same_kind:
            target = same_kind[0]
            ref = str(target.get("id") or "") or f"title:{target.get('title') or ''}"
            want_title = str(want_task.get("title") or "").strip()
            if want_title and want_title != target.get("title"):
                log.info(
                    "plan adjust downgraded add->update category=%s existing=%s new=%s",
                    want_category,
                    target.get("title"),
                    want_title,
                )
                return {
                    "action": "update",
                    "task_id": ref,
                    "target_title": target.get("title"),
                    "title": want_title,
                    "description": want_task.get("description"),
                    "completion_criteria": want_task.get("completion_criteria"),
                    "duration_minutes": want_task.get("duration_minutes"),
                    "scheduled_time": want_task.get("scheduled_time"),
                    "frequency": want_task.get("frequency"),
                }
            log.info(
                "plan adjust downgraded add->retime category=%s existing=%s",
                want_category,
                target.get("title"),
            )
            return {
                "action": "retime",
                "task_id": ref,
                "target_title": target.get("title"),
                "scheduled_time": want_task.get("scheduled_time"),
                "frequency": want_task.get("frequency"),
            }

    if adjustment.get("action") in ("retime", "update") and not adjustment.get("task_id"):
        target_category = adjustment.get("target_category")
        candidate = next(
            (task for task in non_meal if task.get("category") == target_category),
            None,
        )
        if candidate is not None:
            adjustment = {
                **adjustment,
                "task_id": str(candidate.get("id") or "") or f"title:{candidate.get('title') or ''}",
                "target_title": candidate.get("title"),
            }
        else:
            adjustment = plan_adjust.fallback_adjustment(feedback, [])
    return adjustment


async def adjust_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    """按用户那句话做增量修改，保留没被点到的任务。

    原先这里无论用户说什么都拿评估结论把整份计划重建一遍。用户只说
    「每天晚上 7 点要去健身」，结果快走和饮食记录都被重排掉——因为整条
    链路根本没有「只改一处」的能力，不是识别不出来。
    """
    user_id = UUID(state["user_id"])
    feedback = _last_text(state)
    target_plan_id = state.get("adjust_target_plan_id")

    async with deps.session_factory() as session:
        latest = await assessment_service.latest_full(session, user_id)
        allergies = await profile_service.allergy_names(session, user_id)
        taste_profile, kept_dishes = await taste_service.build_generation_inputs(session, user_id)
        # 用户这次说「加点辣」要沉淀成档案
        await taste_service.update_spice_preference(session, user_id, feedback)
        # 读原计划的任务。增量修改必须基于原任务，否则无从判断「保留什么」
        existing = (
            await plan_service.detail(session, user_id, target_plan_id) if target_plan_id else None
        )

    if not latest or not latest.get("recommendations"):
        return {
            "reply": "还没有可用的评估结论。先做一次评估，再调整计划。",
            "workflow_status": "completed",
            "current_stage": "plan_adjust",
        }

    recommendations = [
        {**item, "evidence_sources": [], "cautions": item.get("cautions", [])}
        for item in latest["recommendations"]
    ]
    # 周期优先取原计划的真实周期。用户只说改时间时，state 里没有周期，
    # 取默认 14 天会把 7 天的计划改成 14 天，标题也跟着变
    original_duration = (existing or {}).get("duration_days")
    duration = int(state.get("plan_duration_days") or original_duration or 14)

    # 拿当前版本的任务（优先待确认版本：连续调整时应该基于上一次的编辑结果累加，
    # 而不是每次都从已生效的旧版重来，否则前一次改动会被抹掉）
    tasks: list[dict[str, Any]] = []
    if existing:
        version = existing.get("pending_version") or {}
        tasks = list(version.get("tasks") or existing.get("tasks") or [])
    # 只把非三餐任务交给调整逻辑：三餐是另一条链路，混进来会被误改
    non_meal = [task for task in tasks if task.get("category") != "meal"]
    meal_tasks = [task for task in tasks if task.get("category") == "meal"]

    # 调模型读懂意图。模型只返回「改哪个任务」，不返回整份计划——
    # 让它重写整份计划，它一定会顺手改动别的任务
    adjustment = None
    llm = getattr(deps, "llm", None)
    if llm is not None and getattr(llm, "ready", False) and non_meal:
        raw = await llm.try_complete(
            "你是计划编辑助手。你只负责定位要修改的那一条任务，不改其他内容。",
            plan_adjust.build_adjust_prompt(feedback, non_meal, duration),
            temperature=0.1,
            agent="plan",
        )
        if raw:
            adjustment = plan_adjust.parse_adjust_response(raw)
            if adjustment is None:
                log.warning("plan adjust llm output unusable raw_len=%s", len(raw))

    if adjustment is None:
        adjustment = plan_adjust.fallback_adjustment(feedback, non_meal)
        log.info("plan adjust fell back to rules action=%s", adjustment.get("action"))

    adjustment = _normalize_adjustment(feedback, non_meal, adjustment)

    start = business_today()
    adjusted, changed, removed = plan_adjust.apply_adjustment(non_meal, adjustment, start, duration)

    # 三餐保持原样。用户没说要改菜单，就不该因为调时间而把菜全换一遍
    meals = [task for task in meal_tasks if task.get("scheduled_date") is not None]

    draft = plan.build(
        recommendations,
        duration,
        start_date=start,
        change_reason=feedback[:120] or "用户要求调整",
        max_daily_tasks=plan.daily_task_limit(feedback),
        meal_tasks=meals,
    )
    # 用增量结果替换掉 plan.build 重新铺的那批任务。
    # plan.build 是按模板重建的，这里必须覆盖回去，否则模板任务会盖掉用户的改动
    draft["tasks"] = adjusted + meals

    return {
        "recommendations": recommendations,
        "plan_draft": draft,
        "adjust_changes": changed,
        "adjust_removed": removed,
        "adjust_action": adjustment.get("action"),
        "current_stage": "plan_adjust",
    }


async def emergency_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    return {"workflow_status": "completed", "current_stage": "emergency"}


async def finish_plan_node(state: HealthState, deps: GraphDeps) -> dict[str, Any]:
    """计划确认之后的收口节点。两种入口的结论不同，不能写同一句。

    approve 进来时 resume_run 已经落库生效了版本；modify 进来时是修改轮次用尽，
    版本还停在待确认，不能写「已确认」。
    """
    if state.get("approval_status") == "modify":
        return {
            "reply": "已按最近一版生成计划，还需要你在计划页确认后才会生效。也可以在计划页逐条删掉不想做的任务再确认。",
            "workflow_status": "waiting_user",
            "current_stage": "plan_pending_review",
        }
    return {
        "reply": "计划已生效，可以在计划页查看每日任务并打卡。",
        "workflow_status": "completed",
        "current_stage": "plan_confirmed",
    }
