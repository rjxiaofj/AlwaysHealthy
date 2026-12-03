import re
from typing import Any

from app.tools.risk_engine.engine import INDICATOR_LABELS

# 只抽取能落到结构化字段的表达，抽不到就问，不猜
# 连接词容许口语插入：用户纠错时会说「体重其实是92」「身高其实178」「腰围是100」
_FILLER = r"(?:是|其实|现在|目前|大概|大约|有|为|约|改成|改为|调整到|：|:)*"
_RULES: list[tuple[str, re.Pattern[str], Any]] = [
    ("age", re.compile(r"(\d{1,2})\s*岁"), int),
    ("height_cm", re.compile(rf"身高\s*{_FILLER}\s*(\d{{2,3}}(?:\.\d)?)\s*(?:cm|厘米|公分)?"), float),
    ("weight_kg", re.compile(rf"体重\s*{_FILLER}\s*(\d{{2,3}}(?:\.\d)?)(?!\d)\s*(?!斤)(?:kg|公斤|千克)?"), float),
    ("waist_cm", re.compile(rf"腰围\s*{_FILLER}\s*(\d{{2,3}}(?:\.\d)?)\s*(?:cm|厘米)?"), float),
    ("sleep_hours", re.compile(r"(?:睡|睡眠)\s*(\d{1,2}(?:\.\d)?)\s*(?:个)?小时"), float),
    ("sleep_latency_min", re.compile(r"入睡\s*(?:要|需要)?\s*(\d{1,3})\s*分钟"), int),
    ("exercise_days", re.compile(r"每周\s*(?:运动|锻炼)\s*(\d)\s*天"), int),
    ("sedentary_hours", re.compile(r"久坐\s*(\d{1,2}(?:\.\d)?)\s*小时"), float),
    ("sugary_drinks_daily", re.compile(r"含糖饮料\s*(\d)\s*杯"), int),
    ("vegetable_servings", re.compile(r"蔬菜\s*(\d)\s*份"), int),
    ("phq9_score", re.compile(r"PHQ-?9\s*(?:得分|总分)?\s*(\d{1,2})", re.I), int),
    ("phq2_score", re.compile(r"PHQ-?2\s*(?:得分|总分)?\s*(\d{1,2})", re.I), int),
]

_BP = re.compile(r"(?:血压|高压)\s*(\d{2,3})\s*[/／]\s*(\d{2,3})")
_GLUCOSE = re.compile(r"(?:空腹血糖|血糖)\s*(\d{1,2}(?:\.\d)?)")

# 没写「体重」二字时的兜底：「我92公斤」
_WEIGHT_BARE = re.compile(r"(\d{2,3}(?:\.\d)?)\s*(?:kg|公斤|千克)")

# 「不是88」「并没有88」这类否定值不能当纠错结果
_NEGATION_BEFORE = re.compile(r"(?:不是|不对|并没有|没有|并非|不)\s*$")

_SEX = re.compile(r"(?:^|[，,、；;\s])(男|女)(?:[，,、；;\s。]|$)")

TRUE_WORDS = {
    "salt_intake_high": ("口味重", "吃得咸", "高盐"),
    "apnea_suspected": ("打鼾", "憋醒", "呼吸暂停"),
    "stress_level": ("压力大", "很焦虑", "焦虑得", "紧张得睡不着"),
    "function_impaired": ("影响工作", "影响学习", "上不了班", "没法集中"),
    "activity_restricted": ("医生不让运动", "医生限制活动"),
}


def _negated(text: str, start: int) -> bool:
    """判断匹配位置前面紧跟的是不是否定词，避免把「不是88公斤」当成 88。"""
    window = text[max(0, start - 4) : start]
    return bool(_NEGATION_BEFORE.search(window))


def extract(text: str) -> dict[str, Any]:

    found: dict[str, Any] = {}
    for key, pattern, caster in _RULES:
        for match in pattern.finditer(text):
            if _negated(text, match.start()):
                continue
            found[key] = caster(match.group(1))
            break

    bp = _BP.search(text)
    if bp:
        found["systolic_bp"] = int(bp.group(1))
        found["diastolic_bp"] = int(bp.group(2))

    glucose = _GLUCOSE.search(text)
    if glucose:
        found["fasting_glucose"] = float(glucose.group(1))
        found["glucose_fasting_confirmed"] = "空腹" in text

    if "斤" in text and "weight_kg" not in found:
        jin = re.search(rf"体重\s*{_FILLER}\s*(\d{{2,3}})\s*斤", text)
        if jin:
            found["weight_kg"] = round(int(jin.group(1)) / 2, 1)

    if "weight_kg" not in found:
        # 口语里常常省略「体重」二字，只说「我92公斤」
        for match in _WEIGHT_BARE.finditer(text):
            if _negated(text, match.start()):
                continue
            found["weight_kg"] = float(match.group(1))
            break

    sex = _SEX.search(text)
    if sex:
        found["sex"] = "male" if sex.group(1) == "男" else "female"

    if "不吸烟" in text or "不抽烟" in text or "从不吸烟" in text:
        found["smoking_status"] = "never"
    elif "戒烟" in text or "戒了" in text:
        found["smoking_status"] = "former"
    elif "吸烟" in text or "抽烟" in text or "一天一包" in text:
        found["smoking_status"] = "current"

    if "不喝酒" in text or "不饮酒" in text:
        found["drinking_frequency"] = "never"
    elif any(word in text for word in ("每天喝酒", "每天饮酒", "天天喝")):
        found["drinking_frequency"] = "daily"
    elif "偶尔喝" in text or "应酬" in text:
        found["drinking_frequency"] = "occasional"

    for key, words in TRUE_WORDS.items():
        if any(word in text for word in words):
            found[key] = "high" if key == "stress_level" else True

    if "白天困" in text or "白天嗜睡" in text or "总想睡" in text:
        found["daytime_sleepiness"] = "high"

    return found


def merge_into(snapshot: dict[str, Any], extracted: dict[str, Any]) -> dict[str, Any]:
    merged = dict(snapshot)
    for key, value in extracted.items():
        if value is not None:
            merged[key] = value
    if merged.get("height_cm") and merged.get("weight_kg"):
        meters = merged["height_cm"] / 100
        merged["bmi"] = round(merged["weight_kg"] / (meters * meters), 1)
    return merged


FOLLOW_UP_ORDER = (
    ("age", "你的年龄是多少"),
    ("sex", "方便告诉我性别吗"),
    ("height_cm", "身高和体重分别是多少"),
    ("weight_kg", "身高和体重分别是多少"),
    ("sleep_hours", "最近平均每天睡几个小时"),
    ("exercise_days", "每周有几天在运动"),
    ("sedentary_hours", "每天大概坐多久"),
    ("systolic_bp", "如果有最近一次血压读数，请按 120/80 的格式告诉我"),
    ("fasting_glucose", "最近有没有空腹血糖化验结果"),
)


def follow_up_questions(snapshot: dict[str, Any], limit: int = 3) -> list[str]:
    asked: list[str] = []
    for key, question in FOLLOW_UP_ORDER:
        if snapshot.get(key) is None and question not in asked:
            asked.append(question)
        if len(asked) >= limit:
            break
    return asked


def describe_captured(extracted: dict[str, Any]) -> str:
    if not extracted:
        return "这一轮没有提取到可结构化的健康数据。"
    parts = []
    for key, value in extracted.items():
        label = INDICATOR_LABELS.get(key, key)
        if isinstance(value, bool):
            value = "是" if value else "否"
        parts.append(f"{label} {value}")
    return "已记录：" + "，".join(parts) + "。"


# 过敏源：既要从对话里识别「我对花生过敏」，也要识别「我现在对花生不过敏了」把它移除。
# 只处理明确表述，含糊说法（「不太能吃」）不猜，交给档案维护接口或医生判断。
#
# 做法不是「一个正则搞定增删」，而是先按「过敏」这枚标记定位，再回看否定词、
# 向前截取名称。惰性正则很难区分「对花生不过敏」里的「不」到底是名称的一部分
# 还是否定标记，容易抽出「花生不」这种脏词。
_ALLERGEN_STOP = {
    "了", "的", "这种", "那个", "东西", "食物", "以后",
    "这", "那", "这些", "那些", "最近", "以前", "之前",
    "我", "你", "他", "她", "您", "都", "也", "就", "过",
}

# 名称的前缀/后缀噪声，兜底再剥一次
_ALLERGEN_PREFIXES = (
    "我", "现在", "目前", "以前", "之前", "最近", "对", "吃", "碰",
    "也", "和", "与", "及", "好像", "感觉", "可能", "似乎", "大概", "估计",
)
_ALLERGEN_SUFFIXES = ("过敏", "了", "的", "也", "都", "就", "和", "与", "及", "过", "我", "痒", "痛")

# 往回扫名称时，遇到这些字符就认为名称到头（提前终止）
_ALLERGEN_BREAK = set(
    " \t\n　，,。.；;、！!？?的对了是在有很太比会不这那个些种东西食物说现已以后前完痒痛红肿"
    "我你他她它们您都什么想觉另外还又再"
)

# 名称与「过敏」之间可能插的副词（注意不含「太」，「不太过敏」要留给否定判断）
_ALLERGEN_ADVERB = re.compile(r"(?:怎么|特别|非常|有点|比较|容易|严重|会)\s*$")
# 否定词（不再 / 不怎么 / 不）
_ALLERGEN_NEG_TOKEN = re.compile(r"不再|不怎么|不")


def _clean_allergen(token: str) -> str:
    token = (token or "").strip()
    changed = True
    while changed and token:
        changed = False
        for prefix in _ALLERGEN_PREFIXES:
            if token.startswith(prefix) and len(token) > len(prefix):
                token = token[len(prefix):]
                changed = True
                break
        if changed:
            continue
        for suffix in _ALLERGEN_SUFFIXES:
            if token.endswith(suffix) and len(token) > len(suffix):
                token = token[: -len(suffix)]
                changed = True
                break
    token = token.strip()
    if token in _ALLERGEN_STOP or len(token) < 1:
        return ""
    return token


_ALLERGEN_TRAILING_NOISE = "我你他她它们您都也什么都就还又再着过"


def _names_before(head: str) -> list[str]:
    """从「过敏」之前的文本里截取过敏源名称。

    只按「和/与/及/、/或」切并列项；逗号、句号这类分句符不切，否则
    「身高175，体重88，我对花生过敏」会把前面整段数值当成一个候选名。
    """
    names: list[str] = []
    for part in re.split(r"[和与及、/;；或]", head):
        # 先剥掉句尾的语气/指代噪声（「花生我都」「我」）
        while part and part[-1] in _ALLERGEN_TRAILING_NOISE:
            part = part[:-1]
        chars: list[str] = []
        for ch in reversed(part):
            if ch in _ALLERGEN_BREAK:
                break
            if "\u4e00" <= ch <= "\u9fa5" or ch.isalpha():
                chars.append(ch)
            else:
                break
        name = _clean_allergen("".join(reversed(chars)))
        if name and name not in names:
            names.append(name)
    return names


def extract_allergens(text: str) -> dict[str, list[str]]:
    """从一句话里抽出过敏源的新增与移除。

    返回 {"add": [...], "remove": [...]}。移除优先：同一句里说「不过敏了」，
    即使同名词也命中新增逻辑，也不该再被加回去。
    """
    text = text or ""
    removed: list[str] = []
    added: list[str] = []

    for match in re.finditer(r"过敏", text):
        head = text[: match.start()]
        # 先剥掉紧贴「过敏」的副词（会/容易/有点……）
        head = _ALLERGEN_ADVERB.sub("", head)

        neg = _ALLERGEN_NEG_TOKEN.search(head)
        if neg:
            tail = head[neg.end():]
            pre = head[: neg.start()]
            # 「不太过敏」语气是减轻不是痊愈，不算移除
            if tail.startswith("太"):
                continue
            # 名称多数在否定词之前（「对花生不过敏」），少数在其后（「不再对虾过敏」）；
            # 「对花生过敏，现在不过敏了」这种分句回指，则取本句最近一次提到的过敏源
            picked: list[str] = []
            for src in (pre, re.sub(r"^(?:对|吃|碰|喝|用|接触|\s)+", "", tail)):
                picked = _names_before(src)
                if picked:
                    break
            if not picked and added:
                picked = [added[-1]]
            for name in picked:
                if name not in removed:
                    removed.append(name)
            continue

        for name in _names_before(head):
            if name not in added:
                added.append(name)

    # 同句里「对花生过敏，现在不过敏了」自相矛盾时，以最终态（移除）为准
    added = [name for name in added if name not in removed]

    return {"add": added, "remove": removed}
