import asyncio
import json
import re
from typing import Any

from app.agents import data_collector
from app.core.logging import get_logger

log = get_logger(__name__)

KEYWORDS = {
    # 从零生成计划：用户说「做一份计划」「增肌计划」这类，没有现成计划可调整
    "plan_create": ("生成计划", "做一份计划", "制定计划", "增肌计划", "减脂计划", "安排计划", "定制计划"),
    # 上面这些是连续短语，实际口语几乎不会一字不差地说出来。
    # 「帮我生成一个7天的计划」「做份7天计划」这类中间插了周期的表达全漏，
    # 被当成咨询回答，用户自然觉得「说了做计划却没做」。这里补一层组合判定
    "plan_create_verbs": (
        "生成",
        "做",
        "制定",
        "安排",
        "定制",
        "创建",
        "想要",
        "要一",
        "来个",
        "来一份",
        "来一个",
        "来份",
        "做份",
        "做个",
        "出个",
        "出一",
        "出份",
        "排个",
        "排一",
        "排份",
        "写个",
        "写一",
        "写份",
        "规划",
    ),
    # 「加点辣」「这个菜太咸」这类是对菜单的具体要求，属于改计划而不是咨询。
    # 不加这一层，「菜品加点辣」会落到 consult，回一句「资料里没有加辣说明」
    # 就结束了，用户说了等于没说
    "plan_adjust": (
        "调整计划",
        "改计划",
        "换计划",
        "计划太长",
        "计划太短",
        "重新制定",
        "换个菜单",
        "换菜",
        "改菜",
        "改一下菜单",
        "调整菜单",
        "菜单改",
        "菜品改",
        "菜咸",
        "菜淡",
        "菜油",
        "加点辣",
        "加辣",
        "少放辣",
        "不要辣",
        "口味改",
        "口味调",
        "太咸",
        "太淡",
        "太油",
        # 改日程的说法：「每天晚上7点要去健身」「改成九点跑步」。
        # 这类话里常带时间与运动词，但没有任何「调整计划」字样，
        # 不单独收进来会落到 consult，回一段泛泛的建议就结束了
        "要去健身",
        "去健身",
        "改成",
        "改到",
        "挪到",
        "提前到",
        "推迟到",
        "调整时间",
        "改时间",
    ),
    "tracking": ("打卡", "任务", "执行情况", "跟踪", "完成情况", "今天要做什么"),
    "report": ("报告", "历史记录", "上次评估"),
    "assessment": ("评估", "体检", "风险", "检查一下", "帮我看看", "分析一下"),
    # 维护档案：改过敏源、更正基本资料。放在最后，命中「评估/风险」时优先评估，
    # 纯说「我对花生过敏」「更新我的档案」才落到这里，由采集节点写库后收口。
    "profile_update": (
        "过敏",
        "过敏源",
        "过敏原",
        "我的档案",
        "修改档案",
        "更新档案",
        "维护档案",
        "更正档案",
        "档案改",
        "改一下档案",
        "改档案",
    ),
}

INTENT_STAGE = {
    "plan_create": "plan_create",
    "assessment": "health_assessment",
    "tracking": "health_tracking",
    "report": "report_query",
    "plan_adjust": "plan_adjust",
    "profile_update": "profile_maintenance",
    "consult": "consult",
    "small_talk": "small_talk",
}

# 打招呼、确认身份、道谢这一类，没有健康问题也没有身体数据。
# 归到 consult 会被「检索不到片段」挡成一句冷冰冰的拒绝，用户感受就是模型不会说话
GREETINGS = (
    "你好",
    "您好",
    "hi",
    "hello",
    "嗨",
    "在吗",
    "在么",
    "早上好",
    "中午好",
    "下午好",
    "晚上好",
    "早安",
    "晚安",
    "谢谢",
    "多谢",
    "感谢",
    "辛苦了",
    "你是谁",
    "你叫什么",
    "你能做什么",
    "你会什么",
    "怎么用",
    "如何使用",
)

# 这些词一出现就说明用户确实在问健康或平台业务，不能当闲聊打发
DOMAIN_WORDS = (
    "血压",
    "血糖",
    "血脂",
    "体重",
    "身高",
    "腰围",
    "睡眠",
    "心率",
    "体温",
    "bmi",
    "运动",
    "饮食",
    "吃饭",
    "减重",
    "减肥",
    "抽烟",
    "吸烟",
    "喝酒",
    "饮酒",
    "压力",
    "焦虑",
    "抑郁",
    "情绪",
    "失眠",
    "头疼",
    "头痛",
    "头晕",
    "胸痛",
    "胸闷",
    "喘",
    "血糖",
    "体检",
    "用药",
    "吃药",
    "计划",
    "打卡",
    "指标",
    "报告",
    "档案",
    "健康",
    "医生",
    "医院",
    "症状",
)


def _is_greeting(text: str) -> bool:
    """整句话只是招呼语时才算闲聊。

    判断方式是「把招呼词全部挖掉，剩下的几乎没有内容」。这样「你好，我血压 150」
    会剩下「我血压150」判为实质问题，「谢谢，那我还想问睡眠」也会剩下内容，
    不会被一句寒暄挡掉。
    """
    normalized = re.sub(r"[\s，。！？、,.!?~～]+", "", text.lower())
    if not normalized:
        return False
    if any(word in normalized for word in DOMAIN_WORDS):
        return False
    if len(re.findall(r"\d", normalized)) >= 2:
        # 报了一串数字，交给 data_collector 走评估
        return False

    residue = normalized
    hit = False
    # 长词先挖，否则「早上好」会被「好」这类短词拆碎
    for word in sorted(GREETINGS, key=len, reverse=True):
        if word in residue:
            hit = True
            residue = residue.replace(word, "")
    return hit and len(residue) <= 2


def detect(text: str) -> str:
    # 明确的行为意图优先：用户说「评估/调整计划/打卡/报告」时不必再猜
    for intent in ("plan_create", "plan_adjust", "tracking", "report", "assessment"):
        if any(word in text for word in KEYWORDS[intent]):
            return intent
    # 计划生成的口语表达：「帮我生成一个7天的计划」「做份7天计划」。
    # 判定要求「动作词 + 计划」同时出现，光说「生成」或光说「计划」都不算。
    # 放在咨询之前：这类句子没有任何健康提问，落到咨询只会被检索口径挡回去
    if "计划" in text and any(word in text for word in KEYWORDS["plan_create_verbs"]):
        return "plan_create"
    # 用户直接报了一串身体数据时按评估处理，不必等他说出评估两个字。
    # 这一步要早于档案维护：一句话里既有完整评估数据又提到「过敏」时，
    # 用户显然是想做评估，顺带一句过敏不能把整轮降级成只改档案。
    if len(data_collector.extract(text)) >= 2:
        return "assessment"
    # 纯病史陈述（「我爸有高血压」「我以前脂肪肝」）：没有成串指标，但用户确实在
    # 提供档案内容。归到 consult 会被检索口径当闲聊，病史一句也落不下来
    history = data_collector.extract_histories(text)
    if history["add"] or history["remove"]:
        return "assessment"
    # 维护档案：纯说「我对花生过敏」「更新我的档案」，没有成串指标。
    # 但如果是在提问（「过敏了怎么办」），那是咨询，不能只悄悄改档案不回答。
    if any(word in text for word in KEYWORDS["profile_update"]):
        if any(mark in text for mark in ("怎么办", "怎么", "如何", "能不能", "可以吗", "吗", "呢", "？", "?")):
            return "consult"
        return "profile_update"
    if _is_greeting(text):
        return "small_talk"
    return "consult"


_INTENT_SYSTEM = (
    "你是健康管理平台的意图路由分类器。根据用户的中文输入，准确判断用户意图并只输出 JSON，不要解释。\n"
    '输出格式：{"intent":"意图键","duration_days":null或7到30之间的整数,"goal":"简短目标词或空字符串"}\n'
    "intent 必须是以下 8 个之一：\n"
    "- plan_create：用户想从零生成、制定、安排、出一个健康/增肌/减脂/控糖/控压/饮食/运动计划或方案（无论措辞如何，只要在要计划就选它）\n"
    "- plan_adjust：用户想修改或调整已有计划的菜品、口味、运动时间、任务量或周期\n"
    "- assessment：用户要求做健康/风险评估、体检分析，或直接提供了一组身体指标/病史数据\n"
    "- tracking：用户查询今日任务、打卡情况或执行进度\n"
    "- report：用户查询历史评估报告或历史记录\n"
    "- profile_update：用户单纯陈述要更新个人档案或过敏原（不是在提问「怎么办」）\n"
    "- small_talk：纯打招呼、道谢、询问助手身份或用法，不含具体健康诉求\n"
    "- consult：一般健康知识咨询或原理问答（没有要求生成或修改计划）\n"
    "duration_days：用户明确提到几天或几周时换算为天数（7-30），没提就填 null。\n"
    "goal：用户提到的计划目标（如 增肌、减脂、控糖、控压 等），没提就填 \"\"。"
)


def _parse_intent_json(raw: str) -> tuple[str | None, int | None, str]:
    cleaned = (raw or "").strip()
    cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
    cleaned = re.sub(r"```$", "", cleaned).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        return None, None, ""
    if not isinstance(data, dict):
        return None, None, ""
    intent = str(data.get("intent") or "").strip()
    if intent not in INTENT_STAGE:
        return None, None, ""
    duration_raw = data.get("duration_days")
    duration: int | None = None
    if isinstance(duration_raw, (int, float)) and not isinstance(duration_raw, bool):
        val = int(duration_raw)
        if 7 <= val <= 30:
            duration = val
    goal = str(data.get("goal") or "").strip()[:30]
    return intent, duration, goal


async def detect_with_llm(text: str, llm: Any = None, history_context: str = "") -> tuple[str, int | None, str]:
    """优先由大模型识别用户意图（结合近期对话上下文，同时抽取周期与目标）；模型未配置或异常时降级到兜底规则。"""
    raw = (text or "").strip()
    if not raw:
        return "consult", None, ""
    if llm is not None and getattr(llm, "ready", False):
        prompt = f"近期对话上下文：\n{history_context}\n\n当前用户输入：{raw}" if history_context else raw
        try:
            reply = await asyncio.wait_for(
                llm.complete(_INTENT_SYSTEM, prompt, temperature=0, agent="supervisor"),
                timeout=8,
            )
            intent, duration, goal = _parse_intent_json(reply)
            if intent is not None:
                return intent, duration, goal
        except Exception as exc:  # noqa: BLE001  模型不可用或超时时平滑回落
            log.warning("supervisor llm intent failed, falling back: %s", exc)
    return detect(raw), None, ""


def describe(intent: str) -> str:
    return INTENT_STAGE.get(intent, "consult")


# 中文数字到阿拉伯数字。周期表达里「七天」「两周」比「7天」还常见，
# 之前只认阿拉伯数字，用户说「七天」必然拿到默认 14 天
_CN_NUMERALS = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十一": 11,
    "十二": 12,
    "十三": 13,
    "十四": 14,
    "十五": 15,
    "二十": 20,
    "二十一": 21,
    "三十": 30,
}


def _parse_duration_token(token: str) -> int | None:
    """把周期片段换成天数。只接受 7 到 30，越界的不是周期。"""
    token = token.strip()
    if token.isdigit():
        value = int(token)
    else:
        value = _CN_NUMERALS.get(token)
    if value is None:
        return None
    return value if 7 <= value <= 30 else None


def has_explicit_duration(text: str) -> bool:
    """用户这句话里有没有明确说出周期。

    调整计划时用它判断要不要改周期：用户说「每天晚上7点去健身」，
    这句话里没有天数，周期必须沿用原计划；直接取 plan_duration_from 的
    默认值会把 7 天的计划悄悄改成 14 天。
    """
    raw = text or ""
    if re.search(r"\d{1,2}\s*天", raw):
        return True
    if re.search(r"[一二两三四五六七八九十]{1,3}\s*天", raw):
        return True
    if re.search(r"\d{1,2}\s*(周|星期)", raw):
        return True
    if re.search(r"[一二两三四五六七八九十]{1,3}\s*(周|星期)", raw):
        return True
    return "两周" in raw or "一个月" in raw


def plan_duration_from(text: str, default: int = 14) -> int:
    """从用户原话里读计划周期。

    认三种表达，按先后顺序取第一个合法值：
    1. 阿拉伯数字 + 天：7天、14 天
    2. 中文数字 + 天：七天、两周（周按 7 天折算）
    3. 周 / 星期：一周、1 周、两个星期

    只认明确写了周期的表达，避免把年龄、体重里的数字当周期。
    """
    # 1. 阿拉伯数字 + 天
    for match in re.findall(r"(\d{1,2})\s*天", text):
        value = _parse_duration_token(match)
        if value is not None:
            return value
    # 2. 中文数字 + 天。用长词优先匹配，「二十一」不能被「一」先吃掉
    cn_pattern = "|".join(sorted(_CN_NUMERALS, key=len, reverse=True))
    for match in re.findall(rf"({cn_pattern})\s*天", text):
        value = _parse_duration_token(match)
        if value is not None:
            return value
    # 3. 周：一周 / 1 周 / 两个星期。周一律按 7 天折算，只接受 1 到 4 周
    for match in re.findall(r"(\d{1,2}|[一二两三四])\s*(?:个)?\s*(?:周|星期)", text):
        weeks = _parse_duration_token(match) if not match.isdigit() else int(match)
        if weeks is None:
            weeks = _CN_NUMERALS.get(match)
        if weeks and 1 <= weeks <= 4:
            return weeks * 7
    return default

# 计划目标词表：用户说「增肌」「减脂」这类，是他真正想要的，必须一路带到餐食生成。
# 词表顺序有意义——一句话里同时出现「增肌」和「减脂」时按先出现的算。
_GOAL_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("增肌", ("增肌", "长肌肉", "增重", "长肉", "力量训练", "练肌肉")),
    ("减脂", ("减脂", "减肥", "瘦身", "掉秤", "减重", "控体重")),
    ("控糖", ("控糖", "降糖", "降血糖")),
    ("控压", ("控压", "降压", "降血压")),
)


def plan_goal_from(text: str, default: str = "") -> str:
    """从用户原话里读计划目标。

    早先这层压根没有：用户说「给我生成一个七天增肌计划」，目标只写进了计划卡的
    goal 字段，餐食生成那一层完全收不到，端上来的还是通用清淡三餐，
    每份计划开头几天长得一模一样。这里把原话里的目标词抓出来往下传。

    认不出就返回 default（通常是空串），让下游按风险维度兜底，
    而不是凭空编一个用户没说过目标。
    """
    lowered = (text or "").strip()
    if not lowered:
        return default
    best_pos = len(lowered)
    best_goal = default
    for goal, words in _GOAL_WORDS:
        for word in words:
            pos = lowered.find(word)
            if pos != -1 and pos < best_pos:
                best_pos = pos
                best_goal = goal
    return best_goal
