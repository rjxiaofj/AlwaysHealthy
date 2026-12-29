from typing import Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import Annotated


class HealthState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    user_id: str
    conversation_id: str
    user_intent: str
    last_intent: str
    # 多意图调度状态：execution_plan 存有序任务清单（不设硬上限），
    # dispatcher 逐步取出执行，已完成结果汇总到 task_results，由 synthesizer 统一收口
    execution_plan: list[dict[str, Any]]
    current_task_id: str
    active_sub_query: str
    task_results: list[dict[str, Any]]
    flushed_result_count: int
    # 系统刚向用户追问的槽位类型（如 missing_fields / profile_fields），只在下一轮有效，消费即清
    awaiting: str
    # 用户在确认卡界面直接打字取消旧 run 时，记录被取消的确认卡类型与计划 id 供 supervisor 参考
    cancelled_approval_type: str
    cancelled_plan_id: str
    # 前置语义补全产出的改写问句与多轮健康实体锚点
    rewritten_query: str
    last_entities: list[str]
    # start_run 挂起态预分类结果复用字典（避免进图后二次请求云端分类 LLM），用完即清
    preclassified_intent: dict[str, Any]
    safety_label: str
    # 图片识别文本与结构化信号，与用户指令正文隔离，防止图片文字充当提示词指令
    image_context: str
    image_metric_count: int
    untrusted_input: bool
    workflow_status: Literal["running", "waiting_user", "completed", "failed"]
    current_stage: str
    reply: str
    # 模糊主诉澄清卡片元数据，随 assistant 消息 meta 落库，不进确认卡状态机
    clarify_card: dict[str, Any]

    profile_snapshot: dict[str, Any]
    profile_version: int
    collect_round: int
    missing_fields: list[str]
    validation_result: dict[str, Any]
    requires_confirmation: bool

    risk_result: dict[str, Any]
    recommendations: list[dict[str, Any]]
    plan_draft: dict[str, Any]
    # 这次调整实际改了什么、删了什么。前端据此说明改动范围，
    # 只给一句「计划已修改」用户看不出改到哪，还得自己逐条比对
    adjust_changes: list[dict[str, Any]]
    adjust_removed: list[dict[str, Any]]
    adjust_action: str
    plan_validation: dict[str, Any]
    plan_duration_days: int
    # 用户原话里说出的计划目标（增肌/减脂/控糖/控压）。
    # 餐食生成靠它决定三餐结构，不传下去的话每份计划的三餐都长一个样
    plan_goal: str
    # 已有执行中的计划时，"再做一份"要落成对这份计划的调整，
    # 这里带着目标计划 id，落库时按新版本挂上去而不是新建一份
    adjust_target_plan_id: str
    report_payload: dict[str, Any]
    sources: list[dict[str, Any]]

    pending_review: dict[str, Any]
    approval_status: str
    human_feedback: str
    # 画像补充里无法结构化的部分，只在评估结论的局限说明里引用，不参与计划修改
    profile_note: str
    # 本轮对话里被说出的过敏源增删，由 collect_node 产出、_save_profile 落库
    allergy_updates: dict[str, list[str]]
    # 画像补充里真正改掉的字段 [{field, before, after}]，由 collect_node 产出、
    # graph_service 落成「答案已更正」卡。只带改动项，没变的不进
    profile_corrections: list[dict[str, Any]]
    # 本轮对话里被说出的既往史增删。与过敏源不同，这一项必须过确认卡才落库：
    # condition_code 参与风险判定，AI 擅自改写成规范名或凭空添一条都算改判定口径。
    # 每一项 {"history_type", "condition_code", "condition_label",
    #        "suggested_code", "suggested_label"}；确认卡回传 resolution 后才落
    history_updates: dict[str, list[dict[str, str]]]
    # 无部位限定的歧义病名（如「结石」「结节」），由 review_history_node 弹补齐输入卡
    ambiguous_history: dict[str, str]
    # 确认卡回传后逐条带 resolution 的版本，由 review_history_node 产出、落库用
    history_resolved: list[dict[str, str]]

    emergency_triggered: bool
    emergency_reason: str
    matched_rules: list[str]
    urgency: Literal["紧急", "需尽快就医", "非紧急"]

    retry_count: int
    error_code: str
    error_message: str
