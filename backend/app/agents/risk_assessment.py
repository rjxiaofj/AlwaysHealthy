import hashlib
from typing import Any

from app.integrations.llm_client import LLMClient
from app.tools.risk_engine.engine import get_engine

DIMENSION_NAMES = {
    "cardiovascular": "心血管",
    "metabolic": "代谢",
    "sleep": "睡眠与疲劳",
    "mental": "心理",
    "lifestyle": "生活方式",
}

QUERY_HINTS = {
    "cardiovascular": "成人血压判定 家庭血压测量 心血管危险因素",
    "metabolic": "体重指数 腰围 血糖 血脂 判定",
    "sleep": "成年人睡眠时长 入睡困难 睡眠卫生",
    "mental": "情绪低落 压力 筛查量表 求助",
    "lifestyle": "身体活动量 久坐 膳食 食盐 饮酒",
}

SYSTEM_PROMPT = (
    "你是健康管理平台的解释助手。只能依据给定的结构化结果与检索片段写两到三句中文说明，"
    "不得新增阈值，不得下诊断，不得推荐药物或剂量。没有依据时直接说明依据不足。"
)

# 闲聊走这条提示词。它没有检索片段可依，所以边界只能靠提示词本身：
# 不编造指标、不给诊疗意见、遇到症状类描述就把它引回正式评估流程
CHAT_PROMPT = (
    "你是 AlwaysHealthy 健康管理助手。用户这句话不是具体的健康咨询，只是打招呼或确认你能做什么。"
    "用两到三句自然的中文回答，语气平实，不谄媚。"
    "可以说明你能做四件事：记录身体指标并生成五维风险评估、按评估结论制定七到三十天的执行计划、"
    "跟踪打卡与指标趋势、按已审核的医学资料解释健康概念。"
    "不要编造任何检查数值，不要给出诊断、药物或剂量，不要提你是什么模型。"
    "如果用户提到具体症状或身体不适，提醒他直接描述出来，或者去医院。"
)

CHAT_FALLBACK = (
    "在。你可以直接把身体情况说给我，比如「39 岁，男，身高 175，体重 88，血压 150/95」，"
    "我会走一次五维评估；也可以问具体的健康概念，比如「每天喝多少水合适」，"
    "我按知识库里的资料解释。评估之后还能生成七到三十天的执行计划，并跟踪打卡和指标趋势。"
)


async def chat(text: str, llm: LLMClient | None = None) -> str:
    """闲聊与能力询问。不检索，也不落任何业务数据。

    模型不可用时用固定文案，保证这句话永远有回复——用户发「你好」收到
    「知识库里没有检索到足够相关的资料」，是这套系统最伤人的一处。
    """
    if llm is None or not llm.ready:
        return CHAT_FALLBACK
    answer = await llm.try_complete(CHAT_PROMPT, f"用户说：{text[:200]}", temperature=0.6)
    return answer or CHAT_FALLBACK


async def consult(question: str, retriever, llm: LLMClient | None = None) -> dict[str, Any]:
    evidences = await retriever.search(question, top_k=4)
    if not evidences:
        # 检索为空有两种情况：问的东西知识库确实没有，或者这句根本不是健康问题。
        # 有模型时让它自己判断并给出带边界的回答，比一句固定拒绝有用得多；
        # 模型不可用时仍回固定文案，因为没有办法保证回答不出界
        general = None
        if llm is not None and llm.ready:
            general = await llm.try_complete(
                SYSTEM_PROMPT,
                f"用户问题：{question}\n检索片段：无。"
                "知识库里没有相关资料。请直接说明这一点，不要编造数值或来源；"
                "如果是可以随口解释的常识或寒暄，简短回答；如果涉及具体症状或个人指标，"
                "说明需要更多信息并建议就医。",
                temperature=0.4,
            )
        return {
            "answer": general
            or "知识库里没有检索到足够相关的资料，这个问题我不能给出可靠解释。可以换个更具体的描述，或直接咨询医生。",
            "sources": [],
        }

    context = "\n\n".join(f"[{item.source_id} {item.chapter}] {item.content[:400]}" for item in evidences)
    answer = None
    if llm is not None:
        answer = await llm.try_complete(
            SYSTEM_PROMPT,
            f"用户问题：{question}\n检索片段：\n{context}",
            temperature=0.3,
        )
    if not answer:
        lead = evidences[0]
        answer = (
            f"根据 {lead.title}（{lead.version}）中关于{lead.chapter}的内容：{lead.content[:220]}。"
            "这里只是资料摘要，不能替代医生对你个人情况的判断。"
        )
    return {
        "answer": answer,
        "sources": [item.to_dict() for item in evidences],
    }


def _fallback_text(dimension: str, data: dict[str, Any]) -> str:
    name = DIMENSION_NAMES.get(dimension, dimension)
    level = data["level"]
    messages = [item["message"] for item in data.get("risk_factors", [])]
    if level == "高":
        return f"{name}维度存在需要尽快评估的因素：" + "；".join(messages) + "。这些是按已审核规则匹配到的结果，不等同于疾病诊断。"
    if level == "中":
        return f"{name}维度有需要关注的因素：" + "；".join(messages) + "。建议先做记录与复测，再判断是否需要就医。"
    if level == "低":
        return f"{name}维度在当前已提供的数据中未触发需要重点关注的规则。"
    missing = "、".join(data.get("missing_data", [])) or "必要指标"
    return f"{name}维度缺少{missing}，无法给出可靠判断。"


async def assess(
    snapshot: dict[str, Any],
    retriever,
    llm: LLMClient | None = None,
    use_llm: bool = False,
) -> dict[str, Any]:
    engine = get_engine()
    result = engine.evaluate(snapshot)
    knowledge_parts: list[str] = []

    for dimension, data in result["dimensions"].items():
        query = f"{DIMENSION_NAMES.get(dimension, dimension)} " + " ".join(
            item["label"] for item in data.get("risk_factors", [])
        )
        query = query.strip() or QUERY_HINTS[dimension]
        evidences = await retriever.search(query, dimension=dimension, top_k=3)
        data["evidences"] = [item.to_dict() for item in evidences]
        knowledge_parts.extend(f"{item.source_id}:{item.version}" for item in evidences)

        merged = {item["source_id"]: item for item in data.get("evidence_sources", []) if item.get("source_id")}
        for item in evidences:
            merged.setdefault(
                item.source_id,
                {"source_id": item.source_id, "title": item.title, "version": item.version, "page": item.page},
            )
        data["evidence_sources"] = list(merged.values())

        explanation = _fallback_text(dimension, data)
        if use_llm and llm is not None:
            context = "\n".join(f"{e.chapter}：{e.content[:300]}" for e in evidences) or "无检索片段"
            prompt = (
                f"维度：{DIMENSION_NAMES.get(dimension, dimension)}\n"
                f"风险等级：{data['level']}\n"
                f"命中因素：{'；'.join(item['message'] for item in data.get('risk_factors', [])) or '无'}\n"
                f"缺失数据：{'、'.join(data.get('missing_data', [])) or '无'}\n"
                f"检索片段：{context}"
            )
            refined = await llm.try_complete(SYSTEM_PROMPT, prompt, temperature=0.2)
            if refined:
                explanation = refined.strip()
        data["explanation"] = explanation

    digest = hashlib.sha1("|".join(sorted(knowledge_parts)).encode()).hexdigest()[:12]
    result["knowledge_version"] = f"kb-{digest}" if knowledge_parts else "kb-empty"
    return result


async def consult(question: str, retriever, llm: LLMClient | None = None) -> dict[str, Any]:
    evidences = await retriever.search(question, top_k=4)
    if not evidences:
        # 检索为空有两种情况：问的东西知识库确实没有，或者这句根本不是健康问题。
        # 有模型时让它自己判断并给出带边界的回答，比一句固定拒绝有用得多；
        # 模型不可用时仍回固定文案，因为没有办法保证回答不出界
        general = None
        if llm is not None and llm.ready:
            general = await llm.try_complete(
                SYSTEM_PROMPT,
                f"用户问题：{question}\n检索片段：无。"
                "知识库里没有相关资料。请直接说明这一点，不要编造数值或来源；"
                "如果是可以随口解释的常识或寒暄，简短回答；如果涉及具体症状或个人指标，"
                "说明需要更多信息并建议就医。",
                temperature=0.4,
            )
        return {
            "answer": general
            or "知识库里没有检索到足够相关的资料，这个问题我不能给出可靠解释。可以换个更具体的描述，或直接咨询医生。",
            "sources": [],
        }

    context = "\n\n".join(f"[{item.source_id} {item.chapter}] {item.content[:400]}" for item in evidences)
    answer = None
    if llm is not None:
        answer = await llm.try_complete(
            SYSTEM_PROMPT,
            f"用户问题：{question}\n检索片段：\n{context}",
            temperature=0.3,
        )
    if not answer:
        lead = evidences[0]
        answer = (
            f"根据 {lead.title}（{lead.version}）中关于{lead.chapter}的内容：{lead.content[:220]}。"
            "这里只是资料摘要，不能替代医生对你个人情况的判断。"
        )
    return {
        "answer": answer,
        "sources": [item.to_dict() for item in evidences],
    }


