"""模糊主诉识别与结构化澄清。

只做确定性模板反问，不让 LLM 猜未提及的诱因；急症、明确场景、具体数值、
伴随症状与排他病史一律放行给原有链路处理。
"""

from dataclasses import dataclass
import re
from typing import Any

from app.agents.emergency_router import get_router

CARD_PROMPT = "点选符合你的情况，或直接补充细节："
CARD_PLACEHOLDER = "也可以补充持续时间、近期血压/血糖或伴随表现"
CLARIFY_MARKER = "为了更准确地帮你分析，先确认几个细节："


@dataclass(frozen=True)
class ClarifyPlan:
    topic: str
    answer: str
    card: dict[str, Any]


# 顺序即匹配优先级：只会在通过「单一症状群」护栏后匹配，不会一词多主题竞争
_TOPICS: list[dict[str, Any]] = [
    {
        "topic": "头晕",
        "keywords": ("头晕", "眩晕", "头昏", "晕乎乎"),
        "directions": [
            ("血压与循环波动", "血压过高或过低引起的不适"),
            ("内耳平衡问题", "耳石症或前庭功能异常"),
            ("血糖与贫血因素", "血糖偏低、贫血或脱水"),
            ("睡眠与情绪影响", "睡眠不足或精神紧张"),
        ],
        "questions": [
            "你感觉是天旋地转的旋转感，还是头昏沉、眼前发黑？",
            "症状持续多久了，一般在什么时间或状态下更明显？",
            "有没有伴随恶心、耳鸣或听力下降，最近测过血压吗？",
        ],
        "options": ["天旋地转的感觉", "头昏昏沉沉", "眼前发黑发虚", "起身时更明显", "持续好几天了", "伴恶心或耳鸣"],
        "source_terms": ("眩晕", "头晕", "头昏", "前庭"),
    },
    {
        "topic": "头痛",
        "keywords": ("偏头痛", "头痛", "头疼"),
        "directions": [
            ("紧张与作息因素", "睡眠不足或压力大引起胀痛"),
            ("偏头痛倾向", "单侧跳痛，可伴畏光恶心"),
            ("血压与血管因素", "血压波动或血管舒缩变化"),
            ("其他伴随因素", "感冒、鼻窦问题或脱水"),
        ],
        "questions": [
            "疼痛在单侧还是双侧，是胀痛、刺痛还是一跳一跳的？",
            "这次持续多久了，以前有没有类似发作？",
            "有没有发热、呕吐、视物模糊或颈部僵硬？",
        ],
        "options": ["一跳一跳的疼", "双侧胀痛发紧", "单侧刺痛", "最近压力大睡不够", "一阵阵反复发作", "伴恶心怕光"],
        "source_terms": ("头痛", "头疼", "偏头痛"),
    },
    {
        "topic": "乏力",
        "keywords": ("乏力", "容易累", "总是累", "没精神", "疲惫", "全身无力"),
        "directions": [
            ("休息与睡眠", "夜间睡眠不足或质量差"),
            ("营养与能量", "饮食不规律、缺铁或营养不足"),
            ("代谢与内分泌", "甲状腺或血糖代谢异常"),
            ("情绪与压力", "长期压力或情绪消耗"),
        ],
        "questions": [
            "这种感觉持续多久了，充分休息后能不能缓解？",
            "最近睡眠时长、食欲和体重有没有明显变化？",
            "有没有心慌、气短或持续情绪低落的感受？",
        ],
        "options": ["休息后也不缓解", "晚上睡不好", "最近吃得少", "下午特别明显", "持续两周以上", "伴心情低落"],
        "source_terms": ("乏力", "疲劳", "疲乏", "疲惫", "肌少"),
    },
    {
        "topic": "心慌",
        "keywords": ("心慌", "心悸", "心跳快"),
        "directions": [
            ("心律变化", "早搏或心律不齐"),
            ("血糖与内分泌", "低血糖或甲状腺功能亢进"),
            ("饮食与刺激物", "浓茶、咖啡或酒精刺激"),
            ("情绪与压力", "紧张、焦虑情绪影响"),
        ],
        "questions": [
            "心慌是突然一阵发作还是持续存在，每次大概持续多久？",
            "发作时有没有胸闷、手抖或出冷汗？",
            "最近咖啡、浓茶或酒精摄入多不多？",
        ],
        "options": ["突然一阵心跳快", "感觉心跳漏拍", "伴手抖出冷汗", "紧张时更明显", "每天发作好几次", "伴气短不适"],
        "source_terms": ("心慌", "心悸", "心律", "心跳"),
    },
    {
        "topic": "失眠",
        "keywords": ("失眠", "睡不着", "睡不好", "入睡困难", "老醒", "早醒"),
        "directions": [
            ("作息节律紊乱", "作息不规律或白天补觉多"),
            ("咖啡因与饮食", "晚间咖啡或浓茶影响"),
            ("压力与情绪", "精神紧张或睡前思虑多"),
            ("睡眠环境干扰", "光线噪音或睡前看手机"),
        ],
        "questions": [
            "主要是躺下很久睡不着、夜间容易醒，还是天没亮就早醒？",
            "这种情况持续多久了，白天精神受影响大吗？",
            "下午或晚上会喝咖啡、浓茶吗？",
        ],
        "options": ["躺下很久睡不着", "半夜老醒", "很早就醒了", "工作压力大想得多", "睡前爱刷手机", "持续一个月以上"],
        "source_terms": ("失眠", "睡眠", "入睡", "作息"),
    },
    {
        "topic": "胃部不适",
        "keywords": ("胃不舒服", "胃痛", "胃胀", "反酸", "烧心", "肚子不舒服"),
        "directions": [
            ("胃炎与消化不良", "胃炎或消化功能减弱"),
            ("胃酸反流", "胃酸反流刺激食管"),
            ("饮食刺激", "饮食不规律或辛辣刺激"),
            ("肠道功能紊乱", "肠道功能或蠕动异常"),
        ],
        "questions": [
            "不舒服主要在上腹部还是肚脐周围，是隐痛、胀痛还是灼热感？",
            "症状和吃饭有没有关系，有没有反酸、嗳气或腹泻？",
            "这种情况持续多久了？",
        ],
        "options": ["上腹部隐隐作痛", "吃完饭胀得厉害", "反酸烧心明显", "空腹时更明显", "伴打嗝嗳气", "断断续续好几天"],
        "source_terms": ("胃", "反酸", "烧心", "消化", "反流"),
    },
    {
        "topic": "咳嗽",
        "keywords": ("咳嗽", "干咳", "老咳"),
        "directions": [
            ("感染后气道敏感", "感染后气道敏感性增高"),
            ("过敏与气道高反应", "尘螨、花粉等过敏因素"),
            ("鼻后滴流刺激", "鼻炎分泌物倒流刺激"),
            ("反流或环境刺激", "胃酸反流或空气干燥"),
        ],
        "questions": [
            "是干咳还是有痰，有痰的话颜色是什么样的？",
            "白天咳得多还是夜间、凌晨更明显，持续几周了？",
            "有没有发热、气喘、鼻塞流涕或反酸？",
        ],
        "options": ["干咳无痰", "有白痰", "夜间咳得厉害", "遇冷空气就咳", "持续三周以上", "伴嗓子痒"],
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


def _history_already_clarified(topic_item: dict[str, Any], history_context: str) -> bool:
    if not history_context or not history_context.strip():
        return False
    segments = re.split(r"(?=(?:用户|助手|human|assistant)\s*[：:])", history_context)
    for segment in segments:
        stripped = segment.strip()
        if not stripped or stripped.startswith(("用户：", "用户:", "human")):
            continue
        if not any(kw in stripped for kw in topic_item["keywords"]):
            continue
        if "先确认几个" in stripped or "补充说明" in stripped:
            return True
    return False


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

    lines = [f"仅凭「{topic_item['topic']}」这一描述，可能原因较多，先不盲目猜测。", "", "**常见可能方向**"]
    for label, desc in topic_item["directions"]:
        lines.append(f"- **{label}**：{desc}")
    lines.extend(["", f"**{CLARIFY_MARKER}**"])
    for q in topic_item["questions"]:
        lines.append(f"- {q}")
    lines.extend([
        "",
        "**安全提醒**：若出现胸痛、剧烈头痛、言语不清、单侧肢体无力或意识不清，请立即拨打 120 或前往急诊。",
    ])
    card = {
        "topic": topic_item["topic"],
        "prompt": CARD_PROMPT,
        "options": list(topic_item["options"]),
        "placeholder": CARD_PLACEHOLDER,
    }
    return ClarifyPlan(topic=topic_item["topic"], answer="\n".join(lines), card=card)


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
