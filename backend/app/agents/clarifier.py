"""模糊主诉识别与结构化澄清。

只做确定性模板处理，不让 LLM 猜未提及的诱因：第 1 轮先核对个人档案事实、只问 2 个核心问题并亮明就医边界；
第 2 轮用户补充后迅速收口到线下就医，不再继续追问。急症与药物剂量红线优先于本模块。
"""

from dataclasses import dataclass
import re
from typing import Any

from app.agents.emergency_router import get_router

CARD_PROMPT = "点选符合你的情况，或直接补充细节："
CARD_PLACEHOLDER = "也可以补充持续时间、近期血压/血糖或伴随表现"
CLARIFY_MARKER = "先确认 2 个关键问题"
SAFETY_LINE = "若出现胸痛、剧烈头痛、言语不清、单侧肢体无力、意识模糊或晕厥，请立即拨打 120 或前往急诊。"

_CLARIFY_HISTORY_MARKERS = ("先确认 2 个关键问题", "先确认几个", "补充说明", "就医边界")


@dataclass(frozen=True)
class ClarifyPlan:
    topic: str
    answer: str
    card: dict[str, Any]


@dataclass(frozen=True)
class TriageHandoff:
    topic: str
    prompt_directive: str
    fallback_answer: str


# 顺序即匹配优先级：只会在通过「单一症状群」护栏后匹配，不会一词多主题竞争
_TOPICS: list[dict[str, Any]] = [
    {
        "topic": "头晕",
        "keywords": ("头晕", "眩晕", "头昏", "晕乎乎"),
        "profile_metrics": ("血压", "收缩压", "舒张压", "空腹血糖", "心率", "睡眠时长"),
        "profile_histories": ("高血压", "低血压", "糖尿病", "贫血", "耳石", "前庭", "梅尼埃", "心律失常", "冠心病"),
        "profile_dims": ("心血管", "代谢"),
        "questions": [
            "是天旋地转的旋转感，还是头昏沉、眼前发黑？",
            "发作时有没有耳鸣、恶心呕吐或手脚发麻，最近测过血压和血糖吗？",
        ],
        "options": ["天旋地转的感觉", "头昏沉眼前发黑", "起身时更明显", "伴耳鸣或恶心", "已经持续好几天"],
        "departments": "全科/普通内科；如天旋地转伴耳鸣可看耳鼻喉科，伴血压明显波动或手脚发麻优先神经内科/心血管内科",
        "pre_visit_tips": [
            "发作时先坐下或躺下防跌倒，避免独自驾车或高空活动",
            "记录发作时间、近期血压/血糖数值及正在服用的药物清单，就诊时带给医生",
        ],
        "source_terms": ("眩晕", "头晕", "头昏", "前庭"),
    },
    {
        "topic": "头痛",
        "keywords": ("偏头痛", "头痛", "头疼"),
        "profile_metrics": ("血压", "收缩压", "舒张压", "睡眠时长"),
        "profile_histories": ("高血压", "偏头痛", "颈椎病", "脑血管", "脑卒中", "脑梗"),
        "profile_dims": ("心血管", "睡眠与疲劳"),
        "questions": [
            "是单侧一跳一跳地疼，还是双侧胀痛发紧？",
            "这次持续多久、疼痛程度是否突然加重，有没有发热、呕吐或视物模糊？",
        ],
        "options": ["单侧一跳一跳疼", "双侧胀痛发紧", "突然剧烈加重", "伴恶心呕吐", "伴视物模糊"],
        "departments": "神经内科；突发剧烈头痛或伴肢体无力、言语不清请直接前往急诊",
        "pre_visit_tips": [
            "疼痛明显时先在安静环境休息，避免自行驾车或强撑工作",
            "记录疼痛开始时间、部位与持续时长，带上近期血压记录和常用药清单",
        ],
        "source_terms": ("头痛", "头疼", "偏头痛"),
    },
    {
        "topic": "乏力",
        "keywords": ("乏力", "容易累", "总是累", "没精神", "疲惫", "全身无力"),
        "profile_metrics": ("睡眠时长", "空腹血糖", "糖化血红蛋白", "体重"),
        "profile_histories": ("糖尿病", "贫血", "甲状腺", "甲亢", "甲减", "抑郁", "焦虑", "肾病"),
        "profile_dims": ("代谢", "睡眠与疲劳"),
        "questions": [
            "乏力持续多久了，充分休息后能不能缓解？",
            "近期体重、饭量有没有明显变化，是否伴随心慌气短或情绪持续低落？",
        ],
        "options": ["休息后也不缓解", "持续两周以上", "近期体重下降", "伴心慌气短", "伴情绪低落"],
        "departments": "全科/普通内科；伴明显体重下降或血糖异常可查内分泌科，伴心慌气短优先心血管内科",
        "pre_visit_tips": [
            "乏力明显时避免独自外出、驾驶或进行高强度运动，防止意外跌倒",
            "整理近一两周的睡眠时长、体重变化和空腹血糖数值，就诊时供医生参考",
        ],
        "source_terms": ("乏力", "疲劳", "疲乏", "疲惫", "肌少"),
    },
    {
        "topic": "心慌",
        "keywords": ("心慌", "心悸", "心跳快"),
        "profile_metrics": ("心率", "血压", "收缩压", "舒张压", "空腹血糖"),
        "profile_histories": ("心脏病", "心律失常", "房颤", "冠心病", "高血压", "甲亢", "贫血"),
        "profile_dims": ("心血管", "代谢"),
        "questions": [
            "心慌是突然一阵发作还是持续存在，每次大约持续多久？",
            "发作时有没有胸闷胸痛、气短、手抖或出冷汗，能自测到心率吗？",
        ],
        "options": ["突然一阵心跳快", "持续心跳快", "伴胸闷或气短", "伴手抖出汗", "发作时心率很快"],
        "departments": "心血管内科（可做心电图或动态心电图检查）；伴胸痛胸闷持续不缓解请直接急诊",
        "pre_visit_tips": [
            "发作时立即停下手中活动坐下休息，避免驾驶、登高或剧烈活动",
            "记录发作起止时间和自测心率/血压数值，就诊时带上正在服用的药物清单",
        ],
        "source_terms": ("心慌", "心悸", "心律", "心跳"),
    },
    {
        "topic": "失眠",
        "keywords": ("失眠", "睡不着", "睡不好", "入睡困难", "老醒", "早醒"),
        "profile_metrics": ("睡眠时长",),
        "profile_histories": ("焦虑", "抑郁", "失眠", "睡眠呼吸暂停", "甲亢"),
        "profile_dims": ("睡眠与疲劳", "心理"),
        "questions": [
            "主要是躺下很久睡不着、半夜容易醒，还是天没亮就早醒？",
            "这种情况持续几周了，白天是否明显犯困、情绪烦躁或影响工作？",
        ],
        "options": ["躺下很久睡不着", "半夜频繁醒", "天没亮就早醒", "白天很没精神", "持续一个月以上"],
        "departments": "精神心理科/睡眠医学门诊或神经内科；若伴严重打鼾憋醒可挂呼吸内科",
        "pre_visit_tips": [
            "白天若因缺觉明显困倦，避免驾驶车辆或操作危险器械",
            "连续记录一周的入睡时间、夜醒次数与总睡眠时长，就诊时带给医生",
        ],
        "source_terms": ("失眠", "睡眠", "入睡", "作息"),
    },
    {
        "topic": "胃部不适",
        "keywords": ("胃不舒服", "胃痛", "胃胀", "反酸", "烧心", "肚子不舒服"),
        "profile_metrics": ("体重", "空腹血糖"),
        "profile_histories": ("胃炎", "胃溃疡", "胃食管反流", "反流", "十二指肠", "胆囊", "肠易激"),
        "profile_dims": ("代谢", "生活方式"),
        "questions": [
            "不适主要在上腹部哪个位置，是隐痛、胀痛还是反酸烧灼感？",
            "症状和进食有什么关系，有没有呕吐、黑便或近期体重下降？",
        ],
        "options": ["上腹隐痛或胀痛", "反酸烧心明显", "饭后胀得厉害", "空腹时更明显", "伴体重下降"],
        "departments": "消化内科；若出现呕血、黑便或剧烈腹痛请立即急诊",
        "pre_visit_tips": [
            "症状发作期饮食清淡少量多餐，避免辛辣酒精与浓茶咖啡刺激",
            "记录疼痛与进食的时间关系、排便颜色及近期体重变化，列出正在服用的胃药",
        ],
        "source_terms": ("胃", "反酸", "烧心", "消化", "反流"),
    },
    {
        "topic": "咳嗽",
        "keywords": ("咳嗽", "干咳", "老咳"),
        "profile_metrics": ("心率", "睡眠时长"),
        "profile_histories": ("哮喘", "慢阻肺", "慢性支气管炎", "支气管炎", "鼻炎", "鼻窦炎", "咽炎", "过敏"),
        "profile_dims": ("睡眠与疲劳",),
        "questions": [
            "是干咳还是有痰，有痰的话痰多不多、颜色偏黄绿还是带血？",
            "持续多久了，有没有发热、喘息气短或夜间憋醒？",
        ],
        "options": ["干咳无痰", "有白痰或黄痰", "夜间咳得厉害", "伴发热或气喘", "持续三周以上"],
        "departments": "呼吸内科；若伴呼吸困难、口唇发紫或咳血请立即前往急诊",
        "pre_visit_tips": [
            "咳嗽剧烈时注意坐姿前倾防呛咳，保持室内空气湿润并避免烟雾粉尘刺激",
            "记录咳嗽持续时间、痰液性状与体温变化，就诊时说明是否接触过呼吸道感染者",
        ],
        "source_terms": ("咳嗽", "干咳", "气道", "呼吸道"),
    },
]

_TOPIC_BY_NAME = {item["topic"]: item for item in _TOPICS}

_GENERAL_SCIENCE_CUES = ("患者", "人群", "是什么病", "怎么预防", "指南", "标准", "推荐量")
_SCENE_CUES = (
    "起身", "站起", "卧位", "坐位", "转头", "翻身", "低头", "饭后", "空腹",
    "熬夜", "喝咖啡", "运动后", "吹风", "着凉", "吃辣", "刚吃完",
    "起床", "躺下", "平躺", "蹲起", "体位", "饮酒", "喝酒", "洗澡后",
)
_EXCLUSION_PATTERN = re.compile(r"(?:没有|无|否认|排除)[^。；，]{0,10}(?:病史|史|糖尿病|高血压|心脏病|肾病|肝病|甲亢)")
_NUMBER_OR_DURATION = re.compile(r"\d|(?:[一二三四五六七八九十半]+)\s*(?:小时|分钟|天|周|个月|年|克|毫克|毫升|度)")

# 二轮澄清若用户改问药物剂量，必须让位给剂量拒答红线，不能走就医收口
_HANDOFF_DOSE_CUES = (
    "剂量", "几毫克", "多少毫克", "几mg", "吃几", "几片", "几粒", "多少片", "多少粒",
    "怎么吃", "一次吃", "一天吃", "每日吃", "每次吃", "加量", "减量", "减半", "停药", "换药",
)

# 伴随症状分组计数：同一主题的近义说法只算一组，跨主题出现 2 组及以上视为已给出伴随症状
_EXTRA_SYMPTOM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("手抖", "发抖", "震颤"),
    ("出汗", "冷汗", "盗汗"),
    ("恶心", "呕吐", "想吐"),
    ("耳鸣",),
    ("胸闷", "气短", "气喘"),
    ("视物模糊", "眼花", "看不清"),
    ("发热", "发烧", "低烧", "高烧"),
    ("腹泻", "拉肚子"),
    ("鼻塞", "流涕", "流鼻涕"),
    ("咽痛", "嗓子痛", "喉咙痛"),
)


def _symptom_group_count(text: str) -> int:
    groups = [tuple(item["keywords"]) for item in _TOPICS] + list(_EXTRA_SYMPTOM_GROUPS)
    return sum(1 for keywords in groups if any(word in text for word in keywords))


def _is_clarify_assistant_segment(segment: str) -> bool:
    if any(marker in segment for marker in _CLARIFY_HISTORY_MARKERS):
        return True
    # 节点历史只截取助手消息前 180 字，档案摘要过长时用首段固定话术兜底识别
    return "个人档案" in segment and "无法判断具体原因" in segment


def _segment_user_text(segment: str) -> str:
    return re.sub(r"^(?:用户|human)\s*[：:]\s*", "", segment.strip())


def _history_already_clarified(topic_item: dict[str, Any], history_context: str) -> bool:
    if not history_context or not history_context.strip():
        return False
    segments = re.split(r"(?=(?:用户|助手|human|assistant)\s*[：:])", history_context)
    for segment in segments:
        stripped = segment.strip()
        if not stripped or stripped.startswith(("用户：", "用户:", "human")):
            continue
        if not any(kw in stripped for kw in topic_item["keywords"]) and topic_item["topic"] not in stripped:
            continue
        if _is_clarify_assistant_segment(stripped):
            return True
    # 真实运行中 state["messages"] 只累积用户消息，助手回复落库但不回写图状态；
    # 若紧邻的上一条用户消息本身就是本主题的模糊主诉，则视为已完成第 1 轮澄清，避免重复弹卡。
    user_segments = [
        s for s in segments
        if s.strip().startswith(("用户：", "用户:", "human"))
    ]
    if not user_segments:
        return False
    last_user_text = _segment_user_text(user_segments[-1])
    if not any(kw in last_user_text for kw in topic_item["keywords"]) and topic_item["topic"] not in last_user_text:
        return False
    return detect_vague_symptom(last_user_text, history_context="") is not None


def _parse_context_metrics(user_context: str) -> dict[str, tuple[str, str]]:
    """从基础档案与最近已确认指标两行解析指标值与日期，不读取其它未确认来源。"""
    metrics: dict[str, tuple[str, str]] = {}
    for line in (user_context or "").splitlines():
        line = line.strip()
        if not (line.startswith("基础档案") or line.startswith("最近已确认指标")) or "：" not in line:
            continue
        body = line.split("）：", 1)[1] if "）：" in line else line.split("：", 1)[1]
        for chunk in re.split(r"[，,]", body):
            chunk = chunk.strip()
            if ":" not in chunk:
                continue
            label, raw_val = chunk.split(":", 1)
            label = label.strip()
            raw_val = raw_val.strip()
            date_match = re.search(r"记录于\s*(\d{4}-\d{2}-\d{2})", raw_val)
            date = date_match.group(1) if date_match else ""
            core = re.sub(r"[（(]\s*记录于[^）)]*[）)]", "", raw_val).strip()
            core = re.sub(r"(\d)\s*(mmHg|bpm|mmol/L|cm|kg|%|小时|h)\b", r"\1 \2", core)
            if label and core:
                metrics[label] = (core, date)
    return metrics


def _parse_context_histories(user_context: str) -> list[str]:
    for line in (user_context or "").splitlines():
        line = line.strip()
        if line.startswith("个人既往史") and "：" in line:
            body = line.split("：", 1)[1]
            return [part.strip() for part in re.split(r"[、，,]", body) if part.strip()]
    return []


def _parse_context_dims(user_context: str) -> list[tuple[str, str]]:
    for line in (user_context or "").splitlines():
        line = line.strip()
        if line.startswith("最近评估") and "：" in line:
            body = line.split("：", 1)[1]
            pairs: list[tuple[str, str]] = []
            for chunk in re.split(r"[、，,]", body):
                m = re.match(r"\s*([^()（）]+?)\s*[(（]([^)）]+)[)）]\s*$", chunk)
                if m:
                    pairs.append((m.group(1).strip(), m.group(2).strip()))
            return pairs
    return []


def _profile_clues(topic_item: dict[str, Any], user_context: str) -> tuple[list[str], list[str]]:
    """返回（指标线索列表，其它档案线索列表）。只挑与该症状相关的真实记录，最多 4 条指标。"""
    metrics = _parse_context_metrics(user_context)
    wanted = topic_item["profile_metrics"]
    metric_parts: list[str] = []
    seen_labels: set[str] = set()
    has_combined_bp = "血压" in metrics

    for label in wanted:
        if label in ("收缩压", "舒张压") and has_combined_bp:
            continue
        if label in metrics and label not in seen_labels:
            core, date = metrics[label]
            item = f"**{label} {core}**" + (f"（{date}）" if date else "")
            metric_parts.append(item)
            seen_labels.add(label)

    histories = [
        h for h in _parse_context_histories(user_context)
        if any(kw in h for kw in topic_item["profile_histories"])
    ]
    dims = [
        f"**{name}({level})**"
        for name, level in _parse_context_dims(user_context)
        if name in topic_item["profile_dims"] and level in ("高", "中")
    ]

    metric_parts = metric_parts[:3]
    other_parts: list[str] = []
    if histories:
        other_parts.append("既往史含" + "、".join(f"**{h}**" for h in histories[:3]))
    if dims:
        other_parts.append("最近评估提示" + "、".join(dims[:3]))
    return metric_parts, other_parts


def _metric_hint(topic_item: dict[str, Any]) -> str:
    labels: list[str] = []
    for label in topic_item["profile_metrics"]:
        if label in ("收缩压", "舒张压"):
            label = "血压"
        if label not in labels:
            labels.append(label)
        if len(labels) >= 2:
            break
    return "、".join(labels)


def _profile_summary(topic_item: dict[str, Any], user_context: str) -> str:
    metric_parts, other_parts = _profile_clues(topic_item, user_context)
    topic = topic_item["topic"]
    if metric_parts or other_parts:
        facts: list[str] = []
        if metric_parts:
            facts.append("近期记录" + "、".join(metric_parts))
        facts.extend(other_parts)
        return (
            f"先看了你的个人档案：{'，'.join(facts)}。仅凭「{topic}」无法判断具体原因，"
            "也不能确认是否与这些记录直接相关。"
        )
    return (
        f"先看了你的个人档案，**暂未查到近期{_metric_hint(topic_item)}等相关指标记录**；"
        f"仅凭「{topic}」无法判断具体原因。"
    )


def _topic_item_in_text(text: str) -> dict[str, Any] | None:
    for item in _TOPICS:
        if item["topic"] in text:
            return item
    for item in _TOPICS:
        if any(kw in text for kw in item["keywords"]):
            return item
    return None


def _last_clarified_topic(history_context: str) -> dict[str, Any] | None:
    """定位上一轮刚发生过的模糊主诉澄清，支持带助手段的完整历史与仅含用户段的图状态历史。"""
    if not history_context or not history_context.strip():
        return None
    segments = re.split(r"(?=(?:用户|助手|human|assistant)\s*[：:])", history_context)
    assistant_segments = [
        s.strip() for s in segments
        if s.strip() and s.strip().startswith(("助手", "assistant"))
    ]
    user_segments = [
        s for s in segments
        if s.strip().startswith(("用户：", "用户:", "human"))
    ]
    if assistant_segments and _is_clarify_assistant_segment(assistant_segments[-1]):
        found = _topic_item_in_text(assistant_segments[-1])
        if found is not None:
            return found
    if user_segments:
        prev_plan = detect_vague_symptom(_segment_user_text(user_segments[-1]), history_context="")
        if prev_plan is not None:
            return _TOPIC_BY_NAME.get(prev_plan.topic)
    return None


def detect_vague_symptom(question: str, *, history_context: str = "", user_context: str = "") -> ClarifyPlan | None:
    text = (question or "").strip()
    if not text:
        return None

    # 急症永远最先熔断，模糊澄清绝不吞掉高危信号
    if get_router().check(text):
        return None
    if text.startswith("关于我前面说的"):
        return None
    if any(cue in text for cue in _GENERAL_SCIENCE_CUES) and "我" not in text:
        return None
    if any(cue in text for cue in _SCENE_CUES):
        return None
    if _NUMBER_OR_DURATION.search(text):
        return None
    if _EXCLUSION_PATTERN.search(text) or _symptom_group_count(text) >= 2:
        return None

    topic_item = next((item for item in _TOPICS if any(kw in text for kw in item["keywords"])), None)
    if topic_item is None:
        return None
    if _history_already_clarified(topic_item, history_context):
        return None

    topic = topic_item["topic"]
    question_lines = "\n".join(f"- {q}" for q in topic_item["questions"])
    answer = "\n\n".join([
        _profile_summary(topic_item, user_context),
        f"**{CLARIFY_MARKER}**\n{question_lines}",
        f"**就医边界**：线上无法代替医生面诊排查病因。若{topic}持续、反复或影响日常活动，建议尽快就医（可优先考虑{topic_item['departments']}）。\n"
        f"**安全提醒**：{SAFETY_LINE}",
    ])
    card = {
        "topic": topic,
        "prompt": CARD_PROMPT,
        "options": list(topic_item["options"]),
        "placeholder": CARD_PLACEHOLDER,
    }
    return ClarifyPlan(topic=topic, answer=answer, card=card)


def detect_triage_handoff(question: str, *, history_context: str = "", user_context: str = "") -> TriageHandoff | None:
    text = (question or "").strip()
    if not text:
        return None
    if get_router().check(text):
        return None
    lowered = text.lower()
    if any(cue in lowered for cue in _HANDOFF_DOSE_CUES):
        return None
    if any(cue in text for cue in _GENERAL_SCIENCE_CUES) and "我" not in text:
        return None

    topic_item: dict[str, Any] | None = None
    if text.startswith("关于我前面说的"):
        topic_item = _topic_item_in_text(text)
    if topic_item is None:
        if "我" not in text and "多少" in text and _topic_item_in_text(text) is None:
            return None
        last_clarified = _last_clarified_topic(history_context)
        if last_clarified is None:
            return None
        mentioned = _topic_item_in_text(text)
        topic_item = mentioned if mentioned is not None and _history_already_clarified(mentioned, history_context) else last_clarified

    topic = topic_item["topic"]
    detail = text
    if text.startswith("关于我前面说的"):
        detail = re.sub(r"^关于我前面说的\s*", "", text)
        detail = re.sub(rf"^{re.escape(topic)}\s*[：:]\s*", "", detail).strip() or text
    detail = re.sub(r"\d+\s*(?:mg|毫克|μg|微克|片|粒|单位)", "", detail, flags=re.IGNORECASE)
    detail = detail.replace("？", "").replace("?", "").strip()[:50] or "补充了症状相关情况"

    metric_parts, other_parts = _profile_clues(topic_item, user_context)
    clues: list[str] = []
    for part in metric_parts:
        clues.append(part.replace("**", ""))
    for part in other_parts:
        clues.append(part.replace("**", ""))
    clue_text = "；".join(clues)

    prompt_directive = (
        f"【二轮迅速切割就医指令】用户正在回复上一轮关于「{topic}」的澄清问题。本轮必须客观收口、迅速切割建议及时就医，"
        "严禁继续多轮问诊拉扯：\n"
        f"1. 第一句用加粗客观归纳用户个人档案中的相关线索（如有则如实引用真实数值与日期，没有则明说无相关记录）以及用户刚补充的情况「{detail}」，"
        "并明确说明线上无法确定具体原因、不做疾病诊断、不给任何用药或剂量建议；\n"
        f"2. 随后用 `- **建议及时就医**：...` 说明线上无法代替面诊与必要检查，建议尽快线下就医并写明首诊科室（{topic_item['departments']}）；"
        f"再用 `- **就诊前注意**：...` 列出最多 3 条就诊前注意事项（涵盖防跌倒/防意外、记录症状发作与近期血压血糖数值、整理正在服用的药物清单就诊时带给医生），可参考："
        + "；".join(topic_item["pre_visit_tips"]) + "；\n"
        f"3. 末尾固定保留急症红线一行：若出现胸痛、剧烈头痛、言语不清、单侧肢体无力、意识模糊或晕厥，请立即拨打 120 或前往急诊；\n"
        "4. 严禁在全文任何位置（尤其是末尾）抛出新的追问、反问或「还需要补充什么」式问题，直接结束回复。"
    )

    if clue_text:
        lead = (
            f"结合你个人档案中的相关线索（{clue_text}）与你补充的「{detail}」，"
            f"目前线上仍无法确定「{topic}」的具体原因；线上不做疾病诊断，也不提供用药建议。"
        )
    else:
        lead = (
            f"结合你补充的「{detail}」（个人档案暂未查到与{topic}直接相关的近期指标记录），"
            f"目前线上仍无法确定「{topic}」的具体原因；线上不做疾病诊断，也不提供用药建议。"
        )
    tips = topic_item["pre_visit_tips"]
    fallback_answer = "\n\n".join([
        lead,
        "\n".join([
            f"- **建议及时就医**：线上无法代替医生面诊与必要检查。若{topic}持续、反复或影响日常活动，建议及时到线下检查评估（首诊可考虑{topic_item['departments']}）。",
            f"- **就诊前注意**：{tips[0]}。",
            f"- **就诊前注意**：{tips[1]}。",
        ]),
        f"**安全提醒**：{SAFETY_LINE}",
    ])
    return TriageHandoff(topic=topic, prompt_directive=prompt_directive, fallback_answer=fallback_answer)


def filter_topic_sources(topic: str, evidences: list[Any], limit: int = 2) -> list[Any]:
    """澄清回复只附与主题直接相关的高分来源，避免把无关召回塞进 sources。"""
    topic_item = _TOPIC_BY_NAME.get(topic)
    if not topic_item or not evidences:
        return []
    terms: tuple[str, ...] = topic_item["source_terms"]

    def head_text(item: Any) -> str:
        return f"{getattr(item, 'title', '')} {getattr(item, 'chapter', '')} {getattr(item, 'condition', '')}"

    strong = [item for item in evidences if any(term in head_text(item) for term in terms)]
    pool = strong or [
        item for item in evidences if any(term in str(getattr(item, "content", "")) for term in terms)
    ]
    if not pool:
        return []
    top_score = max(float(getattr(pool[0], "score", 0.0) or 0.0), 0.0)
    filtered: list[Any] = []
    seen: set[str] = set()
    for item in pool:
        score = float(getattr(item, "score", 0.0) or 0.0)
        if top_score > 0 and score < top_score * 0.65:
            continue
        key = str(getattr(item, "source_id", "") or getattr(item, "title", ""))
        if key in seen:
            continue
        seen.add(key)
        filtered.append(item)
        if len(filtered) >= limit:
            break
    return filtered
