from functools import partial
from typing import Any

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from app.agents.emergency_response import render_emergency
from app.agents.emergency_router import get_router
from app.graph import nodes
from app.graph.deps import GraphDeps
from app.graph.state import HealthState


class GraphState(HealthState, total=False):
    # 本轮收集到的待安全复核文本：确认卡补答、画像补充、计划修改意见等
    pending_safety_text: str
    # adjust_node 不直接写库，把口味反馈交给 GraphService 统一落库
    pending_spice_feedback: str


async def final_check_node(state: GraphState, deps: GraphDeps) -> dict[str, Any]:
    """输出前安全复核。

    只扫描当前轮的 HumanMessage 与本轮收集到的补答文本；上一轮的 AIMessage
    已经被确认过，再扫一遍会把历史里的急救模板误当成当前输入反复熔断。
    """
    texts: list[str] = []
    messages = state.get("messages") or []
    for item in reversed(messages):
        role = getattr(item, "type", "") or getattr(item, "role", "")
        if isinstance(item, HumanMessage) or role in ("human", "user"):
            content = getattr(item, "content", "")
            texts.append(content if isinstance(content, str) else str(content))
            break
    pending = (state.get("pending_safety_text") or "").strip()
    if pending:
        texts.append(pending)
    feedback = (state.get("human_feedback") or "").strip()
    if feedback and feedback not in pending:
        texts.append(feedback)
    hits = get_router().check("\n".join(texts))
    if hits:
        return {
            "emergency_triggered": True,
            "emergency_reason": get_router().trigger_reason(hits),
            "matched_rules": [hit.rule_id for hit in hits],
            "urgency": "紧急",
            "reply": render_emergency(hits),
            "workflow_status": "completed",
            "current_stage": "final_safety_check",
        }
    return {"current_stage": "final_safety_check"}


def route_after_safety(state: GraphState) -> str:
    return "emergency" if state.get("emergency_triggered") else "supervisor"


def route_dispatch(state: GraphState) -> str:
    intent = state.get("user_intent")
    mapping = {
        "read_batch": "read_batch",
        "health_assessment": "collect",
        "profile_maintenance": "collect",
        "consult": "consult",
        "health_tracking": "track",
        "report_query": "report_query",
        "plan_create": "plan_create",
        "plan_adjust": "adjust",
        "small_talk": "chat",
        "synthesize": "synthesizer",
    }
    return mapping.get(intent, "synthesizer")


def route_intent(state: GraphState) -> str:
    """兼容旧单测/外部引用：映射到具体执行节点名。"""
    intent = state.get("user_intent")
    mapping = {
        "health_assessment": "collect",
        "profile_maintenance": "collect",
        "consult": "consult",
        "health_tracking": "track",
        "report_query": "report_query",
        "plan_create": "plan_create",
        "plan_adjust": "adjust",
        "small_talk": "chat",
    }
    return mapping.get(intent, "consult")


def route_after_collect(state: GraphState) -> str:
    if state.get("emergency_triggered"):
        return "emergency"
    # 抽到了既往史候选就先去确认卡：condition_code 参与风险判定，AI 不能代用户改口径。
    # 确认完再回到原来的下一步，所以这里只插入一个前置节点，不改主线。
    updates = state.get("history_updates") or {}
    if updates.get("add") or updates.get("remove") or state.get("ambiguous_history"):
        return "review_history"
    # 采集阶段已拦截越界值（如 age=17、weight=250）时直接收口，不进 validate
    if state.get("workflow_status") == "waiting_user":
        return "end"
    # 档案维护轮（改过敏源、更正资料）落库后直接收口，不追问问卷也不进评估。
    if state.get("user_intent") == "profile_maintenance":
        return "end"
    return "validate"


def route_after_history(state: GraphState) -> str:
    # 确认完回到原主线：维护轮直接收口，其余进校验
    if state.get("user_intent") == "profile_maintenance":
        return "end"
    return "validate"


def route_after_validate(state: GraphState) -> str:
    if state.get("workflow_status") == "waiting_user":
        return "blocked"
    if state.get("requires_confirmation"):
        return "review"
    return "assess"


def route_after_profile_review(state: GraphState) -> str:
    if state.get("emergency_triggered"):
        return "emergency"
    status = state.get("approval_status")
    if status == "reject":
        return "blocked"
    if status == "modify":
        # 补充内容为空时留在原确认点重新弹卡片；有内容才回采集重抽
        return "collect" if (state.get("human_feedback") or "").strip() else "review_profile"
    return "assess"


def route_after_plan(state: GraphState) -> str:
    if state.get("emergency_triggered"):
        return "emergency"
    if state.get("workflow_status") == "failed":
        return "blocked"
    if state.get("plan_draft"):
        return "validate_plan"
    return "blocked"


def route_after_plan_create(state: GraphState) -> str:
    if state.get("emergency_triggered"):
        return "emergency"
    # 第一轮只发确认卡，没有草稿就结束；拿到周期与目标后才有 plan_draft 往下走
    return "validate_plan" if state.get("plan_draft") else "blocked"


def route_after_adjust(state: GraphState) -> str:
    if state.get("emergency_triggered"):
        return "emergency"
    if state.get("workflow_status") in ("completed", "failed"):
        return "blocked"
    return "validate_plan" if state.get("plan_draft") else "blocked"


def route_after_plan_validation(state: GraphState) -> str:
    return "blocked" if state.get("workflow_status") == "failed" else "review_plan"


def route_after_plan_review(state: GraphState) -> str:
    if state.get("emergency_triggered"):
        return "emergency"
    status = state.get("approval_status")
    if status == "reject":
        return "blocked"
    if status == "modify":
        # 修改轮次上限 2：第一次、第二次都重新生成，第三次才收口到待确认
        return "plan" if int(state.get("retry_count", 0)) <= 2 else "finish_plan"
    if not state.get("risk_result"):
        return "finish_plan"
    return "final_check"


def route_after_final_check(state: GraphState) -> str:
    return "emergency" if state.get("emergency_triggered") else "report"


def build_main_graph(deps: GraphDeps, checkpointer=None):
    graph = StateGraph(GraphState)

    graph.add_node("safety", partial(nodes.safety_node, deps=deps))
    graph.add_node("supervisor", partial(nodes.supervisor_node, deps=deps))
    graph.add_node("dispatcher", partial(nodes.dispatcher_node, deps=deps))
    graph.add_node("read_batch", partial(nodes.read_batch_node, deps=deps))
    graph.add_node("synthesizer", partial(nodes.synthesizer_node, deps=deps))
    graph.add_node("emergency", partial(nodes.emergency_node, deps=deps))
    graph.add_node("collect", partial(nodes.collect_node, deps=deps))
    graph.add_node("review_history", partial(nodes.review_history_node, deps=deps))
    graph.add_node("validate", partial(nodes.validate_node, deps=deps))
    graph.add_node("review_profile", partial(nodes.review_profile_node, deps=deps))
    graph.add_node("assess", partial(nodes.assess_node, deps=deps))
    graph.add_node("intervene", partial(nodes.intervene_node, deps=deps))
    graph.add_node("plan", partial(nodes.plan_node, deps=deps))
    graph.add_node("plan_create", partial(nodes.plan_create_node, deps=deps))
    graph.add_node("validate_plan", partial(nodes.validate_plan_node, deps=deps))
    graph.add_node("review_plan", partial(nodes.review_plan_node, deps=deps))
    graph.add_node("final_check", partial(final_check_node, deps=deps))
    graph.add_node("report", partial(nodes.report_node, deps=deps))
    graph.add_node("consult", partial(nodes.consult_node, deps=deps))
    graph.add_node("chat", partial(nodes.chat_node, deps=deps))
    graph.add_node("track", partial(nodes.track_node, deps=deps))
    graph.add_node("report_query", partial(nodes.report_query_node, deps=deps))
    graph.add_node("adjust", partial(nodes.adjust_node, deps=deps))
    graph.add_node("finish_plan", partial(nodes.finish_plan_node, deps=deps))

    graph.add_edge(START, "safety")
    graph.add_conditional_edges("safety", route_after_safety, {"emergency": "emergency", "supervisor": "supervisor"})
    graph.add_edge("supervisor", "dispatcher")
    graph.add_conditional_edges(
        "dispatcher",
        route_dispatch,
        {
            "read_batch": "read_batch",
            "collect": "collect",
            "consult": "consult",
            "chat": "chat",
            "track": "track",
            "report_query": "report_query",
            "adjust": "adjust",
            "plan_create": "plan_create",
            "synthesizer": "synthesizer",
        },
    )
    graph.add_edge("read_batch", "dispatcher")
    graph.add_conditional_edges(
        "collect",
        route_after_collect,
        {"end": "dispatcher", "emergency": "emergency", "validate": "validate", "review_history": "review_history"},
    )
    graph.add_conditional_edges(
        "review_history",
        route_after_history,
        {"end": "dispatcher", "validate": "validate"},
    )
    graph.add_conditional_edges(
        "validate",
        route_after_validate,
        {"blocked": "dispatcher", "review": "review_profile", "assess": "assess"},
    )
    graph.add_conditional_edges(
        "review_profile",
        route_after_profile_review,
        {
            "blocked": "dispatcher",
            "emergency": "emergency",
            "collect": "collect",
            "review_profile": "review_profile",
            "assess": "assess",
        },
    )
    graph.add_edge("assess", "intervene")
    graph.add_edge("intervene", "plan")
    graph.add_conditional_edges(
        "plan",
        route_after_plan,
        {"blocked": "dispatcher", "emergency": "emergency", "validate_plan": "validate_plan"},
    )
    graph.add_conditional_edges(
        "validate_plan",
        route_after_plan_validation,
        {"blocked": "dispatcher", "review_plan": "review_plan"},
    )
    graph.add_conditional_edges(
        "review_plan",
        route_after_plan_review,
        {
            "blocked": "dispatcher",
            "emergency": "emergency",
            "plan": "plan",
            "final_check": "final_check",
            "finish_plan": "finish_plan",
        },
    )
    graph.add_conditional_edges(
        "final_check",
        route_after_final_check,
        {"emergency": "emergency", "report": "report"},
    )
    graph.add_conditional_edges(
        "plan_create",
        route_after_plan_create,
        {"emergency": "emergency", "validate_plan": "validate_plan", "blocked": "dispatcher"},
    )
    graph.add_conditional_edges(
        "adjust",
        route_after_adjust,
        {"emergency": "emergency", "validate_plan": "validate_plan", "blocked": "dispatcher"},
    )
    graph.add_edge("finish_plan", "dispatcher")
    graph.add_edge("report", "dispatcher")
    graph.add_edge("consult", "dispatcher")
    graph.add_edge("chat", "dispatcher")
    graph.add_edge("track", "dispatcher")
    graph.add_edge("report_query", "dispatcher")
    graph.add_edge("synthesizer", END)
    graph.add_edge("emergency", END)

    return graph.compile(checkpointer=checkpointer)
