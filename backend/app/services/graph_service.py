import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from langchain_core.messages import HumanMessage
from langgraph.types import Command

from app.agents.emergency_router import get_router

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import Conversation, EmergencyEvent, WorkflowRun
from app.db.session import SessionLocal
from app.graph.deps import GraphDeps
from app.graph.main_graph import build_main_graph
from app.repositories import chat as chat_repo
from app.repositories import plan as plan_repo
from app.services import (
    assessment_service,
    change_card_service,
    conversation_service,
    plan_service,
    profile_service,
    report_service,
    taste_service,
)
from app.agents import data_collector, preprocessor, supervisor
from app.agents.emergency_response import render_emergency
from app.integrations.vision_client import get_vision

log = get_logger(__name__)

_IMAGE_PROMPT = (
    "请把这张图片里的健康相关信息完整读出来：如果是体检单/化验单，逐项列出指标名、数值、单位、"
    "参考范围；如果是身体部位或药盒照片，描述能看到的客观信息；如果与健康无关，简短说明图片内容。"
    "只描述你看得到的，不要推测或编造看不到的数值。"
)


async def _describe_images(image_paths: list[tuple[str, str]]) -> str:
    """把若干张图读成一段文字，拼进用户正文。

    识别通道未配置或失败时，返回「有图但没读出」的说明，让模型和用户都知道这里缺了东西，
    而不是静默当成纯文本继续。
    """
    if not image_paths:
        return ""
    vision = get_vision()
    if not vision.ready:
        return f"（用户附带 {len(image_paths)} 张图片，但当前未配置图片识别通道，无法读取图片内容）"
    lines: list[str] = []
    for index, (path, mime) in enumerate(image_paths, start=1):
        try:
            with open(path, "rb") as fh:
                image_bytes = fh.read()
        except OSError as exc:
            log.warning("chat image read failed path=%s err=%s", path, exc)
            lines.append(f"第 {index} 张图片读取失败。")
            continue
        text = await vision.try_read_image(image_bytes, mime, _IMAGE_PROMPT)
        if text:
            lines.append(f"第 {index} 张图片内容：{text}")
        else:
            lines.append(f"第 {index} 张图片未能识别。")
    if not lines:
        return ""
    return "（用户附带的图片识别结果如下）\n" + "\n".join(lines)

NODE_LABELS = {
    "safety": "正在进行安全检查",
    "supervisor": "正在识别你的意图",
    "dispatcher": "正在调度执行步骤",
    "read_batch": "正在并行查询与检索",
    "synthesizer": "正在整理回复",
    "collect": "正在采集健康信息",
    "validate": "正在校验健康数据",
    "review_profile": "等待你确认健康信息",
    "assess": "正在进行健康风险评估",
    "intervene": "正在生成个性化建议",
    "plan": "正在制定健康管理计划",
    "plan_create": "正在生成计划草稿",
    "validate_plan": "正在校验计划",
    "review_plan": "等待你确认计划",
    "final_check": "输出前安全复核",
    "report": "正在生成健康报告",
    "consult": "正在检索健康资料",
    "chat": "正在回复",
    "track": "正在分析执行情况",
    "report_query": "正在查询历史评估",
    "adjust": "正在调整计划",
    "finish_plan": "计划处理完成",
    "emergency": "紧急响应",
}


@dataclass
class RunContext:
    run_id: UUID
    conversation: Conversation
    assessment_id: UUID | None = None
    plan_id: UUID | None = None
    plan_version_id: UUID | None = None
    report_id: UUID | None = None
    thread_id_override: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def active_thread_id(self) -> str:
        return self.thread_id_override or self.conversation.thread_id


# 长链 intent：要走 collect→assess→plan→report 多个 LLM 节点，预算给足
_LONG_INTENTS = {"assessment", "plan_create", "plan_adjust"}
_SHORT_INTENTS = {"small_talk", "tracking", "report"}


def _budget_for(settings, content: str | None) -> float:
    """按用户这句话预判的运行类型选超时预算。

    进图前用 L1 规则预判：命中长链强/弱信号或多意图冲突时给足长预算；
    其余明确短链与纯咨询给短预算。
    """
    if not content:
        return settings.workflow_timeout_seconds
    l1 = supervisor.detect_l1(content)
    if l1.intent in _SHORT_INTENTS:
        return settings.workflow_timeout_short
    if l1.intent in _LONG_INTENTS or l1.multi_intent or supervisor.detect(content) in _LONG_INTENTS:
        return settings.workflow_timeout_long
    return settings.workflow_timeout_short


class GraphService:
    def __init__(self, deps: GraphDeps, checkpointer=None):
        self.deps = deps
        self.graph = build_main_graph(deps, checkpointer)
        self.checkpointer = checkpointer
        self.settings = get_settings()

    async def drop_thread(self, thread_id: str) -> None:
        """删除某个 thread 的 checkpointer 断点。删会话后清理孤儿断点用，失败不影响主流程。

        checkpointer 的断点不在业务库里，删掉会话行不会带走它们；不清就会一直累加。
        不同版本方法名不一，探测着来，没有就算了——孤儿断点只是占空间，不会串数据。
        """
        if self.checkpointer is None:
            return
        try:
            deleter = getattr(self.checkpointer, "adelete_thread", None) or getattr(
                self.checkpointer, "delete_thread", None
            )
            if deleter is not None:
                result = deleter(thread_id)
                if asyncio.iscoroutine(result):
                    await result
        except Exception as exc:  # noqa: BLE001 清理是尽力而为，不因它挡住用户操作
            log.warning("drop thread checkpoint failed thread_id=%s err=%s", thread_id, exc)


    def _config(self, thread_id: str) -> dict[str, Any]:
        # 多意图不设硬上限，按意图逐步执行，适当放宽递归保护上限
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": 60}

    @staticmethod
    def _serialize_preclassified(res: supervisor.IntentResult) -> dict[str, Any]:
        return {
            "intent": res.intent,
            "duration_days": res.duration_days,
            "goal": res.goal,
            "source": res.source,
            "confidence": res.confidence,
            "untrusted": res.untrusted,
            "safety_label": res.safety_label,
            "tasks": [t.to_dict() for t in res.tasks],
        }

    async def _evaluate_waiting_isolation(
        self,
        user_text: str,
        *,
        has_images: bool,
        image_metric_count: int,
        pending_approval_type: str = "",
        session_state: dict[str, Any] | None = None,
        history_context: str = "",
    ) -> tuple[bool, dict[str, Any]]:
        """存在挂起确认卡时，单次完成意图判定并返回 (是否走只读旁路隔离, 可复用的预分类字典)。

        明确取消确认卡（「不用了」「取消」「算了」）绝不走只读旁路，必须收口挂起确认卡；
        非只读场景下把本次分类结果透传给 supervisor_node，消除进图后的重复 LLM 调用。
        """
        if has_images or image_metric_count > 0 or not user_text:
            return False, {}
        if get_router().check(user_text):
            return False, {}
        if supervisor.is_confirm_cancel_reply(user_text):
            pre_cancel = await supervisor.classify_intent(
                user_text,
                llm=None,
                cancelled_approval_type=pending_approval_type or "interrupted_card",
            )
            return False, self._serialize_preclassified(pre_cancel)
        pre = await supervisor.classify_intent(
            user_text,
            llm=getattr(getattr(self, "deps", None), "llm", None),
            cancelled_approval_type=pending_approval_type or "interrupted_card",
            session_state=session_state,
            history_context=history_context,
        )
        isolate = supervisor.is_pure_read_only_tasks(pre.tasks) and not pre.untrusted
        return isolate, self._serialize_preclassified(pre)

    async def _should_isolate_read_only(
        self,
        user_text: str,
        *,
        has_images: bool,
        image_metric_count: int,
        pending_approval_type: str = "",
    ) -> bool:
        """兼容旧调用签名：判断存在挂起确认卡时新消息是否纯只读。"""
        isolate, _ = await self._evaluate_waiting_isolation(
            user_text,
            has_images=has_images,
            image_metric_count=image_metric_count,
            pending_approval_type=pending_approval_type,
        )
        return isolate

    async def start_run(
        self,
        user_id: UUID,
        conversation_id: UUID,
        content: str,
        image_paths: list[tuple[str, str]] | None = None,
    ):
        # 图片识别文本与用户指令正文隔离，防止图片内文字被当作提示词指令执行；
        # 同时抽出合法指标数作为结构化信号传给路由层，保证纯图片体检单仍能走评估采集。
        image_note = await _describe_images(image_paths or [])
        image_metric_count = len(data_collector.extract(image_note)) if image_note else 0
        raw_input = (content or "").strip()
        user_text = preprocessor.clean_text(raw_input) if raw_input else ""
        effective_content = user_text or (image_note if image_note else "")
        isolated_thread = ""
        superseded = 0
        pending_approval_type = ""
        pending_plan_id = ""
        preclassified_payload: dict[str, Any] = {}
        async with SessionLocal() as session:
            conversation = await conversation_service.get_conversation(session, user_id, conversation_id)
            # 第一轮就用用户原话给会话命名，避免列表里全是「新的健康对话」
            await conversation_service.ensure_auto_title(session, conversation, user_text or image_note)
            current_msg = await conversation_service.add_message(
                session, conversation, "user", effective_content
            )
            waiting_run = await chat_repo.waiting_run_of(session, user_id, conversation.id)
            if waiting_run is not None:
                w_meta = dict(waiting_run.meta or {})
                pending_approval_type = str(w_meta.get("approval_type") or "interrupted_card")
                pending_plan_id = str(w_meta.get("plan_id") or "")
                has_assessment = True
                active_plan_summary: dict[str, Any] | None = None
                try:
                    has_assessment = await assessment_service.latest_full(session, user_id) is not None
                    active_plan = await plan_repo.active_plan(session, user_id)
                    if active_plan is not None:
                        active_plan_summary = {
                            "id": str(active_plan.id),
                            "title": active_plan.title,
                            "goal": active_plan.goal,
                        }
                except Exception:  # 查询失败沿用 supervisor_node 既有默认，不阻塞本轮消息
                    has_assessment = True
                    active_plan_summary = None
                recent_rows = [
                    row
                    for row in await chat_repo.last_messages(session, conversation.id, 9)
                    if row.id != current_msg.id
                ][-6:]
                last_entities: list[str] = []
                history_lines: list[str] = []
                for row in recent_rows:
                    speaker = "用户" if row.role == "user" else "助手"
                    history_lines.append(f"{speaker}：{(row.content or '')[:200]}")
                    if row.role == "user":
                        for ent in preprocessor.extract_health_entities(row.content or ""):
                            if ent not in last_entities:
                                last_entities.append(ent)
                waiting_session_state = {
                    "has_assessment": has_assessment,
                    "active_plan": active_plan_summary,
                    "awaiting_slot": None,
                    "interrupted_card": pending_approval_type or None,
                    "last_entities": last_entities[-5:],
                }
                isolate_ro, preclassified_payload = await self._evaluate_waiting_isolation(
                    user_text,
                    has_images=bool(image_paths),
                    image_metric_count=image_metric_count,
                    pending_approval_type=pending_approval_type,
                    session_state=waiting_session_state,
                    history_context="\n".join(history_lines),
                )
            else:
                isolate_ro = False
            if isolate_ro:
                # 纯只读旁路提问走隔离临时 thread_id，不取消挂起的确认卡和旧 plan_draft，
                # 避免覆盖 conversation.thread_id 上的 checkpointer 断点。
                isolated_thread = f"{conversation.thread_id}:ro:{uuid4().hex[:12]}"
                run_thread = isolated_thread
                run_type = "read_only"
            else:
                # 新写操作/评估/急症/明确取消确认卡消息：同会话所有活 run 作废，防止 checkpointer 断点接错
                superseded = await chat_repo.cancel_live_runs(session, conversation.id)
                if superseded:
                    log.info("cancelled live runs conversation_id=%s count=%s", conversation.id, superseded)
                run_thread = conversation.thread_id
                run_type = "message"
            run = WorkflowRun(
                conversation_id=conversation.id,
                thread_id=run_thread,
                user_id=user_id,
                run_type=run_type,
                status="running",
            )
            session.add(run)
            conversation.updated_at = datetime.now(UTC)
            await session.commit()
            ctx = RunContext(run_id=run.id, conversation=conversation, thread_id_override=isolated_thread)

        state_in = {
            "messages": [HumanMessage(content=user_text)],
            "user_id": str(user_id),
            "conversation_id": str(conversation_id),
            "workflow_status": "running",
            "retry_count": 0,
            "emergency_triggered": False,
            "clarify_card": {},
            # 同一 thread 的 state 会被下一轮复用，每轮清掉上一轮残留
            "execution_plan": [],
            "current_task_id": "",
            "active_sub_query": "",
            "rewritten_query": "",
            "preclassified_intent": preclassified_payload,
            "task_results": [],
            "flushed_result_count": 0,
            "human_feedback": "",
            "profile_note": "",
            "approval_status": "",
            "plan_goal": "",
            "plan_duration_days": 0,
            "adjust_target_plan_id": "",
            "plan_draft": {},
            "plan_validation": {},
            "adjust_changes": [],
            "adjust_removed": [],
            "adjust_action": "",
            "ambiguous_history": {},
            "image_context": image_note,
            "image_metric_count": image_metric_count,
            "cancelled_approval_type": (pending_approval_type or "interrupted_card") if superseded else "",
            "cancelled_plan_id": pending_plan_id if superseded else "",
            "untrusted_input": False,
            "safety_label": "",
            "pending_safety_text": "",
            "pending_spice_feedback": "",
        }
        yield ("run_started", {"run_id": str(ctx.run_id), "conversation_id": str(conversation_id)})
        try:
            async for event in self._stream(state_in, ctx, resume=False, budget=_budget_for(self.settings, content)):
                yield event
        finally:
            if isolated_thread:
                await self.drop_thread(isolated_thread)

    @staticmethod
    def _resume_mismatch(payload, meta: dict[str, Any]) -> str:
        """确认载荷必须与挂起断点记录的确认类型、计划与版本一致。"""
        expected_type = meta.get("approval_type")
        if expected_type and payload.approval_type != expected_type:
            return "这次确认与当前挂起的确认类型不一致，请刷新后重试"
        if payload.business_id is not None and meta.get("plan_id"):
            if str(payload.business_id) != str(meta["plan_id"]):
                return "这次确认指向的计划与挂起记录不一致，请刷新后重试"
        if payload.version_id is not None and meta.get("plan_version_id"):
            if str(payload.version_id) != str(meta["plan_version_id"]):
                return "这次确认指向的计划版本与挂起记录不一致，请刷新后重试"
        return ""

    async def resume_run(self, user_id: UUID, run_id: UUID, payload):
        ctx: RunContext | None = None
        emergency_ctx: RunContext | None = None
        emergency_reply = ""
        emergency_update: dict[str, Any] = {}
        async with SessionLocal() as session:
            run = await chat_repo.run_of(session, user_id, run_id)
            if run is None:
                # 之前直接 return，前端只收到一条空的 SSE 流：转圈停了却什么也没说
                yield (
                    "run_error",
                    {"run_id": str(run_id), "code": "RUN_NOT_FOUND", "message": "这次确认的记录不存在"},
                )
                return
            if run.status != "waiting_user":
                # checkpointer 里的断点可能已经属于同一会话的新一轮了，硬恢复会把
                # 新状态接在旧 run 上，旧 run 又被改回 running。failed/completed/
                # cancelled 一律不许复活
                log.warning("resume rejected run_id=%s status=%s", run_id, run.status)
                yield (
                    "run_error",
                    {
                        "run_id": str(run_id),
                        "code": "RUN_NOT_RESUMABLE",
                        "message": "这次确认已经过期，请重新发起对话",
                    },
                )
                return
            raw_feedback = payload.feedback or ""
            feedback_hits = get_router().check(raw_feedback) if raw_feedback.strip() else []
            # 计划草稿确认卡没有 business_id：草稿还没落库，走 approve 时才生成
            if (
                not feedback_hits
                and payload.approval_type == "plan"
                and payload.decision == "approve"
            ):
                if not payload.business_id or not payload.version_id:
                    yield (
                        "run_error",
                        {"run_id": str(run_id), "code": "RUN_NOT_RESUMABLE", "message": "缺少要确认的计划版本，请重新发起对话"},
                    )
                    return

            # 原子抢占确认权：两个标签页同时点同一张卡片时，两边 SELECT 看到的都是
            # waiting_user，Python 层的判断挡不住，只有先落库的那条 UPDATE 能抢到
            if not await chat_repo.claim_resume(session, run_id):
                yield (
                    "run_error",
                    {
                        "run_id": str(run_id),
                        "code": "RUN_NOT_RESUMABLE",
                        "message": "这次确认已被处理，请刷新后重试",
                    },
                )
                return
            # 抢占立刻落库，另一个标签的 claim 才不会也看到 waiting_user
            await session.commit()

            meta = dict(run.meta or {})
            mismatch = self._resume_mismatch(payload, meta)
            if mismatch:
                # 已抢占的 run 必须收口，不能留成没人跑的 running
                await chat_repo.cancel_run(session, run_id, "RESUME_PRECHECK_FAILED")
                await session.commit()
                yield (
                    "run_error",
                    {"run_id": str(run_id), "code": "RUN_NOT_RESUMABLE", "message": mismatch},
                )
                return

            if feedback_hits:
                # 确认卡补答里出现高危信号：不执行确认/修改，直接走紧急响应收口
                conversation = await conversation_service.get_conversation(
                    session, user_id, run.conversation_id
                )
                ctx = RunContext(
                    run_id=run.id,
                    conversation=conversation,
                    assessment_id=UUID(meta["assessment_id"]) if meta.get("assessment_id") else None,
                    plan_id=UUID(meta["plan_id"]) if meta.get("plan_id") else None,
                    plan_version_id=UUID(meta["plan_version_id"]) if meta.get("plan_version_id") else None,
                )
                emergency_update = {
                    "emergency_reason": get_router().trigger_reason(feedback_hits),
                    "matched_rules": [hit.rule_id for hit in feedback_hits],
                }
                await self._save_emergency(session, ctx, emergency_update)
                await session.commit()
                emergency_ctx = ctx
                emergency_reply = render_emergency(feedback_hits)
            else:
                try:
                    conversation = await conversation_service.get_conversation(session, user_id, run.conversation_id)
                    if payload.approval_type == "plan" and payload.decision == "approve":
                        await plan_service.approve(session, user_id, payload.business_id, payload.version_id)
                        # 确认后把对应的改动卡标成已生效，用户回看时才知道那一版最后怎么了。
                        # 卡片是消息不是 run，这一步漏了会永远停在「等待确认」
                        await change_card_service.update_plan_change_status(
                            session, conversation.id, payload.version_id, "approved"
                        )
                    elif payload.approval_type == "plan" and payload.decision == "reject":
                        if payload.business_id and payload.version_id:
                            await plan_service.reject_version(session, user_id, payload.business_id, payload.version_id)
                            await change_card_service.update_plan_change_status(
                                session, conversation.id, payload.version_id, "rejected"
                            )
                except Exception as exc:
                    # 抢占已落库，前置校验失败要把 run 收口，不能留一条没人跑的 running
                    log.warning("resume precheck failed run_id=%s err=%s", run_id, exc)
                    await session.rollback()
                    await chat_repo.cancel_run(session, run_id, "RESUME_PRECHECK_FAILED")
                    await session.commit()
                    yield (
                        "run_error",
                        {
                            "run_id": str(run_id),
                            "code": "RUN_NOT_RESUMABLE",
                            "message": "这次确认无法继续，请重新发起对话",
                        },
                    )
                    return
                ctx = RunContext(
                    run_id=run.id,
                    conversation=conversation,
                    assessment_id=UUID(meta["assessment_id"]) if meta.get("assessment_id") else None,
                    plan_id=UUID(meta["plan_id"]) if meta.get("plan_id") else None,
                    plan_version_id=UUID(meta["plan_version_id"]) if meta.get("plan_version_id") else None,
                )
                await session.commit()

        if emergency_ctx is not None:
            yield ("run_started", {"run_id": str(run_id), "conversation_id": str(emergency_ctx.conversation.id)})
            values = {
                "workflow_status": "completed",
                "emergency_triggered": True,
                "current_stage": "emergency",
                **emergency_update,
            }
            await self._finish(emergency_ctx, values, emergency_reply)
            yield ("token", {"content": emergency_reply})
            yield ("run_completed", {"run_id": str(run_id), "status": "completed"})
            return

        decision = {
            "decision": payload.decision,
            "feedback": payload.feedback or "",
            "start_date": payload.start_date.isoformat() if payload.start_date else "",
            # 既往史确认卡按条目回传选择。这一项只在 approval_type=history 时有值，
            # 缺项由 review_history_node 兜底成 verbatim
            "choices": [item.model_dump() for item in (payload.history_choices or [])],
        }
        yield ("run_started", {"run_id": str(run_id), "conversation_id": str(ctx.conversation.id)})
        # 确认卡片补答后继续的是评估/计划长链，按长预算收口
        async for event in self._stream(Command(resume=decision), ctx, resume=True, budget=self.settings.workflow_timeout_long):
            yield event

    async def _stream(self, graph_input, ctx: RunContext, resume: bool, budget: float | None = None):
        config = self._config(getattr(ctx, "active_thread_id", "") or ctx.conversation.thread_id)
        interrupted: dict[str, Any] | None = None
        reply = ""
        if budget is None:
            budget = self.settings.workflow_timeout_seconds
        try:
            # 单个节点卡住（模型不返回、检索挂起）时 astream 会一直等。空闲与总时长
            # 两道闸在前端，但前端断连不会让这里停下，run 会一直挂在 running
            async with asyncio.timeout(budget):
                async for chunk in self.graph.astream(graph_input, config=config, stream_mode="updates"):
                    for node, update in chunk.items():
                        if node == "__interrupt__":
                            payload = update[0].value if isinstance(update, (list, tuple)) else getattr(update, "value", {})
                            interrupted = payload if isinstance(payload, dict) else {"raw": str(payload)}
                            continue
                        if node.startswith("__"):
                            continue
                        await self._persist_node(ctx, node, update or {})
                        if isinstance(update, dict) and update.get("reply"):
                            reply = update["reply"]
                        yield (
                            "node_progress",
                            {
                                "run_id": str(ctx.run_id),
                                "node": node,
                                "status": "completed",
                                "message": NODE_LABELS.get(node, node),
                            },
                        )
        except TimeoutError:
            log.warning("graph run timeout run_id=%s budget=%ss", ctx.run_id, budget)
            await self._fail(ctx, f"超时 {budget:.0f} 秒未完成", code="WORKFLOW_TIMEOUT")
            yield (
                "run_error",
                {
                    "run_id": str(ctx.run_id),
                    "code": "WORKFLOW_TIMEOUT",
                    "message": "这次分析没有在预期时间内完成，请稍后重试或把问题拆小一点",
                },
            )
            return
        except (asyncio.CancelledError, GeneratorExit):
            # 前端 abort / 关标签页时 Starlette 取消 StreamingResponse 的生成器，抛的是
            # CancelledError 或 GeneratorExit，两者都是 BaseException，下面的
            # except Exception 接不住。不收口的话这条 run 会永远挂在 running
            log.info("graph run cancelled run_id=%s", ctx.run_id)
            await self._cancel(ctx, "CLIENT_DISCONNECTED")
            raise
        except Exception as exc:
            log.exception("graph run failed run_id=%s", ctx.run_id)
            await self._fail(ctx, str(exc))
            yield ("run_error", {"run_id": str(ctx.run_id), "code": "GRAPH_EXECUTION_ERROR", "message": "工作流执行失败，请稍后重试"})
            return

        snapshot = await self.graph.aget_state(config)
        values = dict(snapshot.values or {})
        # 这一段里有没有节点产出新 reply。state 里的 reply 是整条链上最后一次写进去的值，
        # 恢复运行后如果这一段没有新 reply，它就是上一步的旧文案
        fresh_reply = reply
        reply = values.get("reply") or reply

        if interrupted is not None:
            # 多意图前置只读/档案任务已在 interrupt 之前完成时，先输出这部分结果再弹确认卡，
            # 并推进 flushed_result_count，避免确认卡恢复后 synthesizer 重复输出。
            results = list(values.get("task_results") or [])
            flushed = int(values.get("flushed_result_count") or 0)
            unflushed = [r for r in results[flushed:] if (r.get("reply") or "").strip()]
            preflush_text = "\n\n".join(r["reply"] for r in unflushed) if unflushed else ""
            if preflush_text:
                yield ("token", {"content": preflush_text})
                if hasattr(self.graph, "aupdate_state"):
                    try:
                        await self.graph.aupdate_state(config, {"flushed_result_count": len(results)})
                    except Exception as exc:  # noqa: BLE001
                        log.warning("update flushed_result_count failed run_id=%s err=%s", ctx.run_id, exc)

            payload = await self._enrich_interrupt(ctx, interrupted)
            yield ("confirmation_required", payload)
            # 计划确认这一段（assess → intervene → plan → plan_validator）没有任何节点写 reply，
            # 沿用 state 里的旧值会把 data_collector 那句「已记录：年龄 39…」再存一条，
            # 聊天里就出现两条一模一样的消息。没有新 reply 时用这次 interrupt 自带的阶段提示
            base_text = fresh_reply or payload.get("message") or ""
            if preflush_text and base_text and base_text not in preflush_text:
                text = f"{preflush_text}\n\n{base_text}"
            else:
                text = preflush_text or base_text
            await self._mark_waiting(ctx, values, text, payload)
            return

        if reply:
            yield ("token", {"content": reply})
        await self._finish(ctx, values, reply)
        yield ("run_completed", {"run_id": str(ctx.run_id), "status": values.get("workflow_status", "completed")})

    async def _persist_node(self, ctx: RunContext, node: str, update: dict[str, Any]) -> None:
        if node == "intervene" or node == "assess":
            return
        async with SessionLocal() as session:
            if node == "collect":
                await self._save_profile(session, ctx, update)
            elif node == "review_history":
                await self._save_history(session, ctx, update)
            elif node == "validate_plan":
                # 草稿先留在 state，校验通过后再落库，避免拦截的脏草稿留在库里
                if update.get("plan_validation", {}).get("ok") and update.get("plan_draft"):
                    await self._save_plan(
                        session,
                        ctx,
                        update.get("plan_draft") or {},
                        update.get("adjust_target_plan_id") or "",
                    )
            elif node == "report":
                await self._save_report(session, ctx, update.get("report_payload") or {})
            elif node == "adjust":
                spice_feedback = update.get("pending_spice_feedback") or ""
                if spice_feedback:
                    await taste_service.update_spice_preference(
                        session, ctx.conversation.user_id, spice_feedback
                    )
            if update.get("emergency_triggered"):
                await self._save_emergency(session, ctx, update)
            await session.commit()

    async def _save_profile(self, session, ctx: RunContext, update: dict[str, Any]) -> None:
        from app.db.models import HealthProfile
        from app.repositories import health as health_repo

        snapshot = update.get("profile_snapshot") or {}
        if not snapshot:
            return
        # 落库入口统一范围校验：无论哪个节点产出 snapshot，越界数据（如 17 岁、500 斤）一律拒写档案表
        from app.agents.profile_validator import validate as validate_profile

        if not validate_profile(snapshot)["ok"]:
            log.warning("skip saving invalid profile_snapshot user_id=%s", ctx.conversation.user_id)
            return

        profile = await health_repo.profile_of(session, ctx.conversation.user_id)
        if profile is None:
            profile = HealthProfile(user_id=ctx.conversation.user_id, lifestyle={})
            session.add(profile)
            await session.flush()

        # 补丁里带了纠正字段时，才按「前后值」逐个记账；日常采集不逐字段比对，
        # 否则画像本来就一直在补，每轮都会冒一张「已更正」卡
        corrections_requested = bool(update.get("profile_corrections"))

        changed = False
        applied: dict[str, tuple[Any, Any]] = {}
        for field in ("sex", "height_cm", "weight_kg", "waist_cm"):
            value = snapshot.get(field)
            if value is not None and getattr(profile, field) != value:
                if corrections_requested:
                    applied[field] = (getattr(profile, field), value)
                setattr(profile, field, value)
                changed = True
        if snapshot.get("age") and not profile.birth_date and profile.age_years != int(snapshot["age"]):
            if corrections_requested:
                applied["age"] = (profile.age_years, int(snapshot["age"]))
            profile.age_years = int(snapshot["age"])
            changed = True

        lifestyle = dict(profile.lifestyle or {})
        for key in (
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
        ):
            if snapshot.get(key) is not None and lifestyle.get(key) != snapshot[key]:
                if corrections_requested:
                    applied[key] = (lifestyle.get(key), snapshot[key])
                lifestyle[key] = snapshot[key]
                changed = True
        profile.lifestyle = lifestyle
        if changed:
            profile.profile_version = (profile.profile_version or 1) + 1

        # 用户在画像确认卡上点「需要补充」并写了纠正值：对话里补一张「答案已更正」卡。
        # 字段以这里实际落库的为准——nodes 侧抽出来的字段可能只进评估快照、不进档案表
        if corrections_requested:
            corrections = [
                {"field": field, "before": before, "after": after}
                for field, (before, after) in applied.items()
                if before is not None and before != after
            ]
            if corrections:
                await change_card_service.record_answer_revision(session, ctx.conversation, corrections)

        # 过敏源：collect_node 抽出的增删在这里落成既往史 allergy 记录。
        # 先删后加，保证「对花生过敏，现在不过敏了」这种同句翻转最终只留移除。
        allergy_updates = update.get("allergy_updates") or {}
        for name in allergy_updates.get("remove", []):
            await profile_service.remove_allergy(session, ctx.conversation.user_id, name)
        for name in allergy_updates.get("add", []):
            await profile_service.add_allergy(session, ctx.conversation.user_id, name)

    async def _save_history(self, session, ctx: RunContext, update: dict[str, Any]) -> None:
        """把既往史确认结果落库。

        只有走过确认卡的条目才在这里落；collect 轮产出的只是候选，不落库。
        add 与 remove 分开走：同一句里「我爸有高血压，我本人没有高血压」两边都有。
        """
        resolved = update.get("history_resolved") or []
        if not resolved:
            return
        # 增删方向由候选本身带（action），不靠落库时反推：同一句里
        # 「我爸有高血压，我本人没有高血压」两条编码相同，反推一定判错
        adds = [item for item in resolved if item.get("action") == "add"]
        removals = [item for item in resolved if item.get("action") == "remove"]
        if adds:
            await profile_service.add_histories(session, ctx.conversation.user_id, adds)
        if removals:
            await profile_service.remove_histories(session, ctx.conversation.user_id, removals)

    async def _save_plan(self, session, ctx: RunContext, draft: dict[str, Any], target_raw: str = "") -> None:
        if not draft:
            return
        if ctx.plan_id is None:
            # 目标计划 id 三处来源：节点带出来的、state 里的、或这里直接查一次。
            # 最后一层兜底最关键：ctx 一定拿得到 user_id，不依赖 state 传参时机
            target = UUID(target_raw) if target_raw else await self._adjust_target(ctx)
            if target is None:
                target = await self._active_plan_of(ctx.conversation.user_id)
            if target is not None:
                ctx.plan_id = target
                old_version_id = await self._current_version_of(session, target)
                version = await plan_service.revise_draft(
                    session,
                    ctx.conversation.user_id,
                    target,
                    draft,
                    draft.get("change_reason") or "用户要求调整",
                )
                ctx.plan_version_id = version.id
                await change_card_service.record_plan_change(
                    session,
                    ctx.conversation,
                    target,
                    old_version_id,
                    version.id,
                    draft.get("change_reason") or "用户要求调整",
                )
                return
            plan = await plan_service.persist_draft(session, ctx.conversation.user_id, draft, ctx.assessment_id)
            ctx.plan_id = plan.id
            ctx.plan_version_id = plan.current_version_id
            await change_card_service.record_plan_change(
                session,
                ctx.conversation,
                plan.id,
                None,
                plan.current_version_id,
                "首次生成",
            )
            return
        # 已存在计划时是用户要求修改，生成新版本而不是再建一份计划
        old_version_id = await self._current_version_of(session, ctx.plan_id)
        version = await plan_service.revise_draft(
            session,
            ctx.conversation.user_id,
            ctx.plan_id,
            draft,
            draft.get("change_reason") or "用户要求调整",
        )
        ctx.plan_version_id = version.id
        await change_card_service.record_plan_change(
            session,
            ctx.conversation,
            ctx.plan_id,
            old_version_id,
            version.id,
            draft.get("change_reason") or "用户要求调整",
        )

    async def _active_plan_of(self, user_id: UUID) -> UUID | None:
        """这个账号当前有没有执行中的计划。

        「再做一份计划」在已有计划时应当落成调整：新建会把旧计划顶成 superseded
        藏进历史区，用户看到的是凭空多一份空计划、原来那份不见了。
        """
        from sqlalchemy import select

        from app.db.models import HealthPlan
        from app.db.session import SessionLocal as _Session

        try:
            async with _Session() as session:
                row = await session.scalar(
                    select(HealthPlan)
                    .where(HealthPlan.user_id == user_id, HealthPlan.status == "active")
                    .order_by(HealthPlan.created_at.desc())
                )
            return row.id if row else None
        except Exception:
            return None

    async def _adjust_target(self, ctx: RunContext) -> UUID | None:
        """state 里有没有「调这份计划」的目标 id。

        supervisor 发现用户已有执行中的计划时会写进 state，这里读回来。
        读不到就返回 None，按新建走。
        """
        try:
            snapshot = await self.graph.aget_state(self._config(ctx.conversation.thread_id))
            raw = (snapshot.values or {}).get("adjust_target_plan_id")
            return UUID(raw) if raw else None
        except Exception:
            return None

    async def _save_report(self, session, ctx: RunContext, payload: dict[str, Any]) -> None:
        if not payload or ctx.report_id is not None:
            return
        report = await report_service.save_report(
            session,
            ctx.conversation.user_id,
            payload=payload,
            assessment_id=ctx.assessment_id,
        )
        ctx.report_id = report.id

    async def _save_emergency(self, session, ctx: RunContext, update: dict[str, Any]) -> None:
        from sqlalchemy import select

        if ctx.run_id is not None:
            existing = await session.scalar(
                select(EmergencyEvent.id).where(EmergencyEvent.run_id == ctx.run_id)
            )
            if existing is not None:
                return
        session.add(
            EmergencyEvent(
                user_id=ctx.conversation.user_id,
                conversation_id=ctx.conversation.id,
                run_id=ctx.run_id,
                trigger_reason=(update.get("emergency_reason") or "")[:255],
                matched_rules=update.get("matched_rules", []),
                urgency="紧急",
            )
        )

    async def _save_assessment(self, session, ctx: RunContext, values: dict[str, Any]) -> None:
        if ctx.assessment_id or not values.get("risk_result"):
            return
        assessment = await assessment_service.save_assessment(
            session,
            ctx.conversation.user_id,
            snapshot=values.get("profile_snapshot", {}),
            profile_version=int(values.get("profile_version", 1)),
            risk_result=values["risk_result"],
            recommendations=values.get("recommendations", []),
        )
        ctx.assessment_id = assessment.id

    async def _enrich_interrupt(self, ctx: RunContext, payload: dict[str, Any]) -> dict[str, Any]:
        async with SessionLocal() as session:
            current = await self.graph.aget_state(self._config(ctx.conversation.thread_id))
            values = dict(current.values or {})
            await self._save_assessment(session, ctx, values)
            if values.get("plan_draft") and ctx.plan_id is None:
                # 「已有执行中的计划」时在这里就分叉：弹确认卡前先把草稿落成
                # 原计划的新版本，而不是新建一份。这是确认卡真正的落库入口，
                # 之前只改 _save_plan 没用，因为 plan_create 走的是这条路
                target_raw = values.get("adjust_target_plan_id") or ""
                target = UUID(target_raw) if target_raw else await self._active_plan_of(ctx.conversation.user_id)
                if target is not None:
                    ctx.plan_id = target
                    old_version_id = await self._current_version_of(session, target)
                    version = await plan_service.revise_draft(
                        session,
                        ctx.conversation.user_id,
                        target,
                        values["plan_draft"],
                        values["plan_draft"].get("change_reason") or "用户要求调整",
                    )
                    ctx.plan_version_id = version.id
                    await change_card_service.record_plan_change(
                        session,
                        ctx.conversation,
                        target,
                        old_version_id,
                        version.id,
                        values["plan_draft"].get("change_reason") or "用户要求调整",
                    )
                else:
                    ctx.plan_id, ctx.plan_version_id = await self._persist_plan_for_interrupt(session, ctx, values)
                    await change_card_service.record_plan_change(
                        session,
                        ctx.conversation,
                        ctx.plan_id,
                        None,
                        ctx.plan_version_id,
                        "首次生成",
                    )
            elif ctx.plan_id and ctx.assessment_id:
                plan = await plan_repo.plan_of(session, ctx.conversation.user_id, ctx.plan_id)
                if plan and plan.assessment_id is None:
                    plan.assessment_id = ctx.assessment_id
            await session.commit()

        enriched = {
            "run_id": str(ctx.run_id),
            "approval_type": payload.get("approval_type"),
            "message": payload.get("message", ""),
            "summary": payload.get("summary", {}),
            "assessment_id": str(ctx.assessment_id) if ctx.assessment_id else None,
            "plan_id": str(ctx.plan_id) if ctx.plan_id else None,
            "plan_version_id": str(ctx.plan_version_id) if ctx.plan_version_id else None,
            # 这次调整改了什么。没有这几项，聊天里只能写「计划已修改」，
            # 用户看不出改了哪条，还得自己逐条比对
            "adjust_changes": values.get("adjust_changes") or [],
            "adjust_removed": values.get("adjust_removed") or [],
            "adjust_action": values.get("adjust_action") or "",
        }
        return enriched

    async def _current_version_of(self, session, plan_id: UUID) -> UUID | None:
        """计划当前指向的版本。新草稿生成前先记下来，用来算改动前后差异。"""
        from app.db.models import HealthPlan

        row = await session.get(HealthPlan, plan_id)
        return row.current_version_id if row else None

    async def _persist_plan_for_interrupt(self, session, ctx: RunContext, values: dict[str, Any]):
        plan = await plan_service.persist_draft(
            session,
            ctx.conversation.user_id,
            values["plan_draft"],
            ctx.assessment_id,
        )
        return plan.id, plan.current_version_id

    async def _mark_waiting(
        self,
        ctx: RunContext,
        values: dict[str, Any],
        reply: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        async with SessionLocal() as session:
            run = await session.get(WorkflowRun, ctx.run_id)
            # cancelled 是终态：新一轮已经开跑、或客户端已经断连，这条流迟到的收尾
            # 不能把状态改回 waiting_user，也不能再往会话里塞一张没人该点的确认卡片
            if run is not None and run.status == "cancelled":
                return
            if run:
                run.status = "waiting_user"
                # 把确认卡片本身也存进 meta：刷新页面后前端只能靠它恢复「确认/修改/放弃」，
                # 只存 stage 与几个 id 时，卡片消失后用户没有任何入口继续这条链路
                run.meta = {
                    **(run.meta or {}),
                    "stage": values.get("current_stage", ""),
                    "approval_type": payload.get("approval_type") if payload else None,
                    "message": payload.get("message", "") if payload else "",
                    "summary": payload.get("summary", {}) if payload else {},
                    "assessment_id": str(ctx.assessment_id) if ctx.assessment_id else None,
                    "plan_id": str(ctx.plan_id) if ctx.plan_id else None,
                    "plan_version_id": str(ctx.plan_version_id) if ctx.plan_version_id else None,
                }
            if reply:
                await conversation_service.add_message(
                    session,
                    ctx.conversation,
                    "assistant",
                    reply,
                    message_type="confirm",
                    meta={"stage": values.get("current_stage", "")},
                )
            await session.commit()

    async def _finish(self, ctx: RunContext, values: dict[str, Any], reply: str) -> None:
        async with SessionLocal() as session:
            run = await session.get(WorkflowRun, ctx.run_id)
            # 用户已经发新消息或断连，这条流的迟到回复不该再出现，更不能把它改成 completed
            if run is not None and run.status == "cancelled":
                return
            await self._save_assessment(session, ctx, values)
            if run:
                run.status = "completed" if values.get("workflow_status") != "failed" else "failed"
                run.completed_at = datetime.now(UTC)
                run.error_code = values.get("error_code")
                run.meta = {
                    **(run.meta or {}),
                    "stage": values.get("current_stage", ""),
                    "intent": values.get("user_intent", ""),
                    "assessment_id": str(ctx.assessment_id) if ctx.assessment_id else None,
                    "plan_id": str(ctx.plan_id) if ctx.plan_id else None,
                }
            conversation = await session.get(Conversation, ctx.conversation.id)
            if conversation:
                conversation.updated_at = datetime.now(UTC)
            if reply:
                message_meta: dict[str, Any] = {
                    "stage": values.get("current_stage", ""),
                    "sources": values.get("sources", []),
                    "overall_level": (values.get("risk_result") or {}).get("overall_level"),
                }
                if values.get("clarify_card"):
                    message_meta["clarify_card"] = values["clarify_card"]
                await conversation_service.add_message(
                    session,
                    ctx.conversation,
                    "assistant",
                    reply,
                    message_type="emergency" if values.get("emergency_triggered") else "text",
                    meta=message_meta,
                )
            await session.commit()

    async def _fail(self, ctx: RunContext, message: str, code: str = "GRAPH_EXECUTION_ERROR") -> None:
        async with SessionLocal() as session:
            run = await session.get(WorkflowRun, ctx.run_id)
            # 取消原因比这条流的失败原因更该留档，failed 不能盖掉 cancelled
            if run is not None and run.status == "cancelled":
                return
            if run:
                run.status = "failed"
                run.error_code = code
                run.completed_at = datetime.now(UTC)
                # 原始异常可能带内部路径或 SQL 片段，详细内容只进服务端日志
                safe_message = {
                    "WORKFLOW_TIMEOUT": "工作流执行超时，请稍后重试",
                    "GRAPH_EXECUTION_ERROR": "工作流执行失败，请稍后重试",
                }.get(code, "工作流执行失败，请稍后重试")
                run.meta = {**(run.meta or {}), "error_code": code, "error": safe_message}
            await session.commit()

    async def _cancel(self, ctx: RunContext, code: str) -> None:
        """客户端断连后收口：只把还在 running 的 run 改成 cancelled。

        这里特意走条件 UPDATE 而不是 session.get 后再赋值——断连那一刻可能
        已经有新一轮把这条 run 收掉了，不能把别人的终态覆盖成 cancelled。
        """
        async with SessionLocal() as session:
            cancelled = await chat_repo.cancel_run(session, ctx.run_id, code)
            await session.commit()
            if cancelled:
                log.info("run closed after disconnect run_id=%s code=%s", ctx.run_id, code)
