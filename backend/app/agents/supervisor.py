import asyncio
import json
import re
from typing import Any

from app.agents import data_collector
from app.core.logging import get_logger
from app.tools import plan_validator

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
    "report": ("评估报告", "健康报告", "历史报告", "上次评估", "评估结果", "查看报告", "报告"),
    "assessment": ("健康评估", "风险评估", "监控评估", "评估", "体检", "风险"),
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


# 查询个人档案中已记录的单项指标（如「我上次记录的血压是多少？平时要注意什么？」）时，
# 应当走 consult 直接结合个人档案作答，绝不能误跳到健康评估或历史评估报告。
_METRIC_LOOKUP_SUBJECTS = ("血压", "收缩压", "舒张压", "血糖", "空腹血糖", "体重", "心率", "腰围", "睡眠", "bmi", "血脂")
# 「多少」单独不能作为查询个人档案的凭据：「高血压患者每天能吃多少盐」问的是
# 通用知识，不是查自己的记录；只有明确档案/记录线索或第一人称问数值时才命中。
_METRIC_LOOKUP_CUES = ("上次", "记录", "档案", "数值", "读数", "几次", "查一下", "查下", "测的", "测了", "测量值")
_EXPLICIT_ASSESSMENT_OR_REPORT = ("健康评估", "风险评估", "监控评估", "评估报告", "健康报告", "上次评估", "评估结果", "做评估", "做一次评估", "重新评估", "体检报告", "报告")


# 带问句或求建议的说法是在问健康知识，不是在向档案里陈述病史。
# 「脂肪肝饮食要注意什么？」曾因命中病名被送去 collect 弹既往史确认卡，
# 用户问的是饮食建议却收到一张「要不要记录脂肪肝」的卡片。
_ADVICE_QUESTION_CUES = (
    "怎么吃", "怎么注意", "要注意什么", "注意什么", "怎么回事",
    "是什么原因", "为什么", "能不能吃", "可以吃", "能吃吗", "能吃", "饮食",
    "怎么调理", "如何调理", "怎么改善", "怎么预防", "如何预防", "要注意",
    "有什么注意", "怎么控制", "怎么管理", "正常吗", "严重吗", "吃什么", "吃啥",
    "喝什么", "喝多少",
)
_RECORD_COMMAND_CUES = ("帮我记", "记录一下", "登记", "写入", "保存", "更新档案", "修改档案")


def _is_advice_question(text: str) -> bool:
    lowered = (text or "").lower()
    if any(cue in lowered for cue in _RECORD_COMMAND_CUES):
        return False
    if any(cue in lowered for cue in _ADVICE_QUESTION_CUES):
        return True
    return any(mark in lowered for mark in ("？", "?", "吗", "呢")) and any(
        word in lowered for word in ("注意", "饮食", "怎么办", "怎么", "如何")
    )


def _is_metric_lookup_question(text: str) -> bool:
    """用户只是在查个人档案里记录过的某项指标（且没明确要健康评估/评估报告）。"""
    lowered = (text or "").lower()
    if any(word in lowered for word in _EXPLICIT_ASSESSMENT_OR_REPORT):
        return False
    # 如果用户同时报出 >=2 项新数值（例如「血压150/95，体重88」），那是提交新数据做评估，不是查询旧记录
    if len(data_collector.extract(text)) >= 2:
        return False
    if not any(word in lowered for word in _METRIC_LOOKUP_SUBJECTS):
        return False
    if any(cue in lowered for cue in _METRIC_LOOKUP_CUES):
        return True
    return "我" in lowered and ("多少" in lowered or "测" in lowered)


def detect(text: str) -> str:
    # 查询个人档案中某项已记录指标（「我上次记录的血压是多少？平时要注意什么？」）优先归咨询，
    # 由 consult 结合个人档案指标记录与健康知识库回答，不误入健康评估或历史报告。
    if _is_metric_lookup_question(text):
        return "consult"
    # 明确的行为意图优先：用户说「健康评估/调整计划/打卡/评估报告」时不必再猜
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
    # 但「高血压患者每天能吃多少盐」「糖尿病患者能吃水果吗」是在问某类人群的通用知识，
    # 第三人称人群称呼（患者/病人/人群）不能当成用户自述病史送去评估
    if any(word in text for word in ("患者", "病人", "人群")) and any(
        mark in text for mark in ("吗", "呢", "？", "?", "怎么", "如何", "多少", "能吃", "可以吃", "注意", "建议")
    ):
        return "consult"
    history = data_collector.extract_histories(text)
    if history["add"] or history["remove"]:
        # 问「脂肪肝饮食要注意什么」「没有糖尿病史，心慌手抖是怎么回事」是在求建议，
        # 不是陈述病史；只有非问句的病史陈述才进评估链路。
        if _is_advice_question(text):
            return "consult"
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
    '输出格式：{"intent":"意图键","duration_days":null或7到1095之间的整数,"goal":"简短目标词或空字符串"}\n'
    "intent 必须是以下 8 个之一：\n"
    "- plan_create：用户想从零生成、制定、安排、出一个健康/增肌/减脂/控糖/控压/饮食/运动计划或方案\n"
    "- plan_adjust：用户想修改或调整已有计划的菜品、口味、运动时间、任务量或周期\n"
    "- assessment：仅当用户明确要求做「健康评估/风险评估/监控评估/体检评估」，或直接报出一组新的身体指标/病史数据要求评估时才选它\n"
    "- tracking：用户查询今日任务、打卡情况或执行进度\n"
    "- report：仅当用户明确要求查看「历史健康评估报告」「上次评估结果」「评估报告摘要」时选它\n"
    "- profile_update：用户单纯陈述要更新个人档案或过敏原（不是在提问「怎么办」）\n"
    "- small_talk：纯打招呼、道谢、询问助手身份或用法，不含具体健康诉求\n"
    "- consult：一般健康知识咨询、日常注意事项问答，以及查询个人档案中已记录的血压/血糖/体重/心率等具体指标（例如「我上次记录的血压是多少？平时要注意什么？」必须选 consult，不要选 report 或 assessment）\n"
    "duration_days：用户明确提到几天、几周、几个月或几年时换算为天数（支持 7 天倍数或按月 30 天/按年 365 天，最多 1095 天；如 1个月=30、3个月=90、半年=180、1年=365），没提就填 null。\n"
    "goal：用户提到的计划目标（如 增肌、减脂、控糖、控压 等），没提就填 \"\"。"
)


# 模型常把「健康计划」里的「健康」当成目标词返回，这类泛化词不是可执行目标，
# 放进确认卡只会显示「目标 健康」。收敛为空串，由下游回落到综合健康管理。
_GENERIC_GOALS = {"健康", "健康计划", "健康管理", "计划", "管理", "综合", "综合健康管理", "身体", "改善", "调理"}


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
        if 1 <= val <= plan_validator.MAX_DURATION:
            duration = plan_validator.normalize_duration(val)
    goal = str(data.get("goal") or "").strip()[:30]
    if goal in _GENERIC_GOALS:
        goal = ""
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
                # 兜底纠偏：用户只是查询个人档案里已记录的血压/血糖等指标且未明确要求健康评估或评估报告时，
                # 不允许模型把对话拉进健康评估或历史报告节点
                if intent in ("assessment", "report") and _is_metric_lookup_question(raw):
                    return "consult", None, ""
                return intent, duration, goal
        except Exception as exc:  # noqa: BLE001  模型不可用或超时时平滑回落
            log.warning("supervisor llm intent failed, falling back: %s", exc)
    return detect(raw), None, ""


def describe(intent: str) -> str:
    return INTENT_STAGE.get(intent, "consult")


# 中文数字到阿拉伯数字。周期表达里「七天」「两周」「三个月」「一年」比阿拉伯数字还常见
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
    "十六": 16,
    "十八": 18,
    "二十": 20,
    "二十一": 21,
    "二十四": 24,
    "二十八": 28,
    "三十": 30,
    "三十六": 36,
}

_CN_PATTERN = "|".join(sorted(_CN_NUMERALS, key=len, reverse=True))


def _parse_int_token(token: str) -> int | None:
    token = token.strip()
    if token.isdigit():
        return int(token)
    return _CN_NUMERALS.get(token)


def _parse_duration_token(token: str) -> int | None:
    """把天数片段换成合法周期。支持 1..1095 天，非合法天数自动向上对齐到 7 天倍数。"""
    value = _parse_int_token(token)
    if value is None or not 1 <= value <= plan_validator.MAX_DURATION:
        return None
    return plan_validator.normalize_duration(value)


def has_explicit_duration(text: str) -> bool:
    """用户这句话里有没有明确说出周期（天 / 周 / 月 / 半年 / 年）。"""
    raw = text or ""
    if "半年" in raw:
        return True
    if re.search(rf"(?:\d{{1,4}}|{_CN_PATTERN})\s*天", raw):
        return True
    if re.search(rf"(?:\d{{1,3}}|{_CN_PATTERN})\s*(?:个)?\s*(?:周|星期)", raw):
        return True
    if re.search(rf"(?:\d{{1,2}}|{_CN_PATTERN})\s*个?\s*月", raw):
        return True
    if re.search(rf"(?:\d{{1,2}}|{_CN_PATTERN})\s*年", raw):
        return True
    return False


def raw_day_mention(text: str) -> int | None:
    """提取用户原话里明确写出的原始天数（未对齐），用于确认卡说明为何自动对齐。"""
    raw = text or ""
    for match in re.findall(r"(\d{1,4})\s*天", raw):
        val = int(match)
        if 1 <= val <= plan_validator.MAX_DURATION:
            return val
    for match in re.findall(rf"({_CN_PATTERN})\s*天", raw):
        val = _CN_NUMERALS.get(match)
        if val and 1 <= val <= plan_validator.MAX_DURATION:
            return val
    return None


def plan_duration_from(text: str, default: int = 14) -> int:
    """从用户原话里读计划周期。

    支持：
    1. 年 / 半年：半年=180、1年=365、2年=730、3年=1095
    2. 月：1个月=30、2个月=60、3个月=90、6个月=180…（最多 36 个月）
    3. 周 / 星期：一周=7、两周=14、三个星期=21…（按 7 天折算）
    4. 天：7天、14天、30天、90天、365天；非 7 天倍数（如 5天、10天）向上对齐到 7 天倍数

    只认明确写了周期的表达，避免把年龄、体重里的数字当周期。
    """
    raw = text or ""
    if "半年" in raw:
        return 180
    # 1. 年（排除「今年/明年/去年/前年/去年底」等非周期字样，只匹配数字+年）
    for match in re.findall(rf"(\d{{1,2}}|{_CN_PATTERN})\s*年", raw):
        years = _parse_int_token(match)
        if years and 1 <= years <= 3:
            return years * 365
    # 2. 月：一个月 / 3 个月 / 12个月
    for match in re.findall(rf"(\d{{1,2}}|{_CN_PATTERN})\s*个\s*月", raw):
        months = _parse_int_token(match)
        if months and 1 <= months <= 36:
            return min(months * 30, plan_validator.MAX_DURATION)
    # 3. 周 / 星期：一周 / 1 周 / 两个星期
    for match in re.findall(rf"(\d{{1,3}}|{_CN_PATTERN})\s*(?:个)?\s*(?:周|星期)", raw):
        weeks = _parse_int_token(match)
        if weeks and 1 <= weeks <= 156:
            return min(weeks * 7, plan_validator.MAX_DURATION)
    # 4. 阿拉伯数字 + 天
    for match in re.findall(r"(\d{1,4})\s*天", raw):
        value = _parse_duration_token(match)
        if value is not None:
            return value
    # 5. 中文数字 + 天（长词优先）
    for match in re.findall(rf"({_CN_PATTERN})\s*天", raw):
        value = _parse_duration_token(match)
        if value is not None:
            return value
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
