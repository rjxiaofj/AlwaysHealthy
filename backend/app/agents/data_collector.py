import asyncio
import json
import re
from typing import Any

from app.core.logging import get_logger
from app.tools.risk_engine.engine import INDICATOR_LABELS

log = get_logger(__name__)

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
    (
        "spo2",
        re.compile(
            rf"(?:血氧饱和度|血氧|SpO2|SaO2|SPO2)\s*(?:是|为|:|：|=)?\s*(\d{{2,3}})\s*%?",
            re.I,
        ),
        int,
    ),
]

_BP = re.compile(r"(?:血压|高压)\s*(\d{2,3})\s*[/／]\s*(\d{2,3})")
_SBP = re.compile(r"(?:收缩压|高压)\s*(?:是|为|：|:)?\s*(\d{2,3})")
_DBP = re.compile(r"(?:舒张压|低压)\s*(?:是|为|：|:)?\s*(\d{2,3})")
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
    else:
        sbp = _SBP.search(text)
        dbp = _DBP.search(text)
        if sbp:
            found["systolic_bp"] = int(sbp.group(1))
        if dbp:
            found["diastolic_bp"] = int(dbp.group(1))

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


_PROFILE_FIELD_LABELS = {
    "age": "年龄",
    "sex": "性别",
    "height_cm": "身高",
    "weight_kg": "体重",
    "waist_cm": "腰围",
    "sleep_hours": "睡眠时长",
    "exercise_days": "每周运动天数",
    "sedentary_hours": "每日久坐时长",
}


def describe_captured(extracted: dict[str, Any]) -> str:
    if not extracted:
        return "这一轮没有提取到可结构化的健康数据。"
    parts = []
    for key, value in extracted.items():
        label = INDICATOR_LABELS.get(key) or _PROFILE_FIELD_LABELS.get(key) or key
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

# 既往史：从对话里认「我有高血压」「家族里有人得过糖尿病」这一类表述。
# 与过敏源同一套做法：先按病名定位，再把病名原样留下。
#
# 一条硬规矩：这里不做同义归并。用户说「血压高」，就落 custom:血压高，展示也是
# 「血压高」。规范名只作为建议另给（suggested_code / suggested_label），改不改由
# 用户在确认卡上点；被拒绝就按原话保留。直接改写成规范名等于替用户改口供，
# 而 cvd_history 等风险判定是直接吃 condition_code 的，改了会连带改判定结果。
_HISTORY_NEG = re.compile(r"(?:没有|没|无|不是|不再|已无|排除|否认|并无)\s*(?:得|患|有|查出)?\s*$")
_HISTORY_CURE = ("好了", "没了", "痊愈", "治愈", "控制住了", "降到正常", "不犯了", "没有了")

# 家族线索词。只往回看 14 个字符，再远就跨句了
_FAMILY_MARKS = (
    "家族", "家父", "家母", "父亲", "母亲", "爸", "妈", "爷爷", "奶奶", "外婆", "外公",
    "姥姥", "兄弟", "姐妹", "哥哥", "姐姐", "弟弟", "妹妹", "叔叔", "姑姑", "舅舅", "姨",
)

# 病名往右延展时遇到这些字符就停，否则会把整句吞成一个病名
_HISTORY_BREAK = set(" \t\n\u3000，,。.；;、！!？?的了是在有和与及或也没不")

# 自称本人/家族的明确说法。「我爸有高血压」这类由 _FAMILY_MARKS 认，
# 这里补的是「本人」「我自己」这种反向说法：说了本人就不该再算家族
_SELF_MARKS = ("本人", "我自己", "我本人")


# 病名往右延展时遇到动作/归档词也立即停，防止「高血压记进家族史」「糖尿病写入档案」把动作词吞进病名
_HISTORY_TAIL_STOP = (
    "记进", "记到", "记录", "记入", "写入", "写进", "加到", "加入",
    "存到", "存入", "放到", "放入", "移出", "移除", "删掉", "删除",
    "去掉", "取消", "档案", "家族", "病史", "帮我", "给我", "请",
)

# 病名之后同一分句内的家族去向词（「帮我把高血压记进家族史」）
_FAMILY_AFTER_MARKS = ("家族", "家庭", "父母", "家里", "直系")


# 分句符。家族线索只在同一个分句内有效：「我家族里有糖尿病，我脂肪肝」里的
# 「家族」不能管到后半句的「脂肪肝」
_CLAUSE_BREAK = re.compile(r"[，,。.；;！!？?\n]")


def _history_type_of(text: str, start: int, end: int | None = None) -> str:
    """看命中的病名同分句前后有没有家族线索，区分本人还是家族。

    只看同一个分句内前后各 14 个字符：
    - 「我爸有高血压」→ 前文命中「爸」→ family；
    - 「帮我把高血压记进家族史」→ 后文命中「家族」→ family；
    - 跨分句不穿透：「我爸有高血压，我前段时间查出脂肪肝」里的脂肪肝仍判 personal。
    """
    before_raw = text[max(0, start - 14) : start]
    before_pieces = _CLAUSE_BREAK.split(before_raw)
    before = before_pieces[-1] if before_pieces else before_raw

    after_start = start if end is None else end
    after_raw = text[after_start : after_start + 14]
    after_pieces = _CLAUSE_BREAK.split(after_raw)
    after = after_pieces[0] if after_pieces else after_raw

    for mark in _SELF_MARKS:
        if mark in before or mark in after:
            return "personal"
    for mark in _FAMILY_MARKS:
        if mark in before:
            return "family"
    for mark in _FAMILY_AFTER_MARKS:
        if mark in after:
            return "family"
    return "personal"


def _history_extend(text: str, end: int) -> int:
    """把命中的病名往右延展到中文字串末尾。

    「高血压二期」里「高血压」是表的命中项，但用户说的是五个字。不延展就等于
    把用户的说法截短成规范名，那是没有经确认的改写。
    """
    index = end
    while index < len(text) and "\u4e00" <= text[index] <= "\u9fa5" and text[index] not in _HISTORY_BREAK:
        # 痊愈词与归档动作词是句子层面的，不属于病名：「脂肪肝好了」「高血压记进家族史」到此为止
        if any(text.startswith(word, index) for word in _HISTORY_CURE):
            break
        if any(text.startswith(word, index) for word in _HISTORY_TAIL_STOP):
            break
        index += 1
    return index


def _history_removed(text: str, start: int, end: int) -> bool:
    """判断这次提到的病名是不是「没有了」。

    两种说法：病名前有否定词（「我没有高血压」），病名后有痊愈词（「高血压好了」）。
    只认明确表述，含糊说法（「血压有点不稳」）不猜。
    """
    if _HISTORY_NEG.search(text[max(0, start - 8) : start]):
        return True
    tail = text[end : end + 6]
    return any(word in tail for word in _HISTORY_CURE)


def _history_name_table() -> dict[str, str | None]:
    """候选病名表：名字 → 直接可落的编码，None 表示要另给规范建议。

    规范中文名（高血压）直接映到标准编码，这类说法本身已经规范，不产生建议；
    别名（血压高）映到 None，落库用 custom: 原话，同时给一条规范建议。
    """
    from app.tools.histories import HISTORY_ALIASES, HISTORY_CODES

    table: dict[str, str | None] = {}
    for code, label in HISTORY_CODES.items():
        table[label] = code
    for alias in HISTORY_ALIASES:
        # 别名与规范名同名时以规范名为准，不要覆盖成需要建议
        if alias not in table:
            table[alias] = None
    return table


def extract_histories(text: str) -> dict[str, list[dict[str, str]]]:
    """从一句话里抽出提到的既往史条目。

    返回 {"add": [...], "remove": [...]}。每一项是
    {"history_type", "condition_code", "condition_label", "suggested_code", "suggested_label"}。
    condition_code 是直接可落库的值：规范名落标准编码，其余落 custom:<原话>；
    condition_label 只在自定义条目上有值，就是用户说的那个病名。
    """
    from app.tools.histories import CUSTOM_PREFIX, HISTORY_ALIASES, HISTORY_CODES, suggest_normalize

    found: dict[str, list[dict[str, str]]] = {"add": [], "remove": []}
    if not (text or "").strip():
        return found

    # 按子句切分并剔除疑问/科普/讲解型子句：
    # 1. 「不用看今天任务，帮我查报告，再给我讲讲高血压」中「再给我讲讲高血压」被跳过，不误弹病史卡；
    # 2. 「我爸有高血压，另外说说糖尿病的危害」中前者正常抽取、后者跳过，互不误伤。
    clauses = [c.strip() for c in re.split(r"[，,。！？!?;；\n]+", text) if c.strip()]
    eligible_clauses = [c for c in clauses if not _HISTORY_QUESTION.search(c)]
    if not eligible_clauses:
        return found
    text = "，".join(eligible_clauses)

    table = _history_name_table()
    spans: list[tuple[int, int, str]] = []
    for name in table:
        for match in re.finditer(re.escape(name), text):
            end = _history_extend(text, match.end())
            spans.append((match.start(), end, name))

    # 先按起点、再按长度贪心取，重叠的短匹配直接丢掉：
    # 「心血管疾病」与「心血管」都能命中同一段文本，不能因此落两条
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    # 两套终点都要留：落库的病名用延展后的终点（「高血压二期」整段保留），
    # 痊愈词判断必须用命中段的原始终点，否则延展会把「脂肪肝好了」的「好」
    # 吞进病名，后面的「了」就再也匹配不上「好了」。
    taken: list[tuple[int, int, int, str]] = []
    for start, end, name in spans:
        if any(start < other_end and end > other_start for other_start, other_end, *_ in taken):
            continue
        taken.append((start, start + len(name), end, name))

    for start, hit_end, end, name in sorted(taken, key=lambda item: item[0]):
        spoken = text[start:end].strip()
        history_type = _history_type_of(text, start, end)

        # 手术史（如「肾结石手术」）不归成当前患病，也不附带疾病规范名建议
        if spoken.endswith("手术"):
            code, label, suggested = CUSTOM_PREFIX + spoken, spoken, ""
        else:
            standard = table.get(name)
            if standard and spoken == name:
                code, label, suggested = standard, "", ""
            else:
                # 表里有规范名，用户说的是另一种说法：原话落 custom，另给建议
                code = CUSTOM_PREFIX + spoken
                label = spoken
                alias_code = HISTORY_ALIASES.get(name) or standard or ""
                suggested = alias_code
        item = {
            "history_type": history_type,
            "condition_code": code,
            "condition_label": label,
            "suggested_code": suggested,
            "suggested_label": HISTORY_CODES.get(suggested, "") if suggested else "",
        }
        if _history_removed(text, start, hit_end):
            found["remove"].append(item)
        else:
            found["add"].append(item)

    # 同句自相矛盾时以最终态为准：说要移除的不再被加回去
    removed = {f"{item['history_type']}:{item['condition_code']}" for item in found["remove"]}
    found["add"] = [
        item for item in found["add"] if f"{item['history_type']}:{item['condition_code']}" not in removed
    ]

    # 二级抽取：表外常见病句式规则（0 成本）。只补未被预置表覆盖到的片段，
    # 排除疑问句与一过性小症状，落 custom:<原话> 并经确认卡确认。
    if not _HISTORY_QUESTION.search(text):
        covered = [(start, end) for start, _, end, _ in taken]
        existing_codes = {
            f"{item['history_type']}:{item['condition_code']}"
            for bucket in (found["add"], found["remove"])
            for item in bucket
        }
        for match in _OOT_HISTORY_PATTERN.finditer(text):
            raw_name = match.group(1).strip()
            name_start = match.start(1)
            name_end = match.end(1)
            if any(name_start < c_end and name_end > c_start for c_start, c_end in covered):
                continue
            cleaned = _clean_oot_disease(raw_name)
            if not cleaned:
                continue
            history_type = _history_type_of(text, name_start, name_end)
            code = CUSTOM_PREFIX + cleaned
            key = f"{history_type}:{code}"
            if key in existing_codes:
                continue
            existing_codes.add(key)
            # 手术史（如「肾结石手术」）不给疾病规范名建议，避免把手术史误记成「目前患病」
            suggestion = None if cleaned.endswith("手术") else suggest_normalize(cleaned)
            item = {
                "history_type": history_type,
                "condition_code": code,
                "condition_label": cleaned,
                "suggested_code": suggestion["code"] if suggestion else "",
                "suggested_label": suggestion["label"] if suggestion else "",
            }
            if _history_removed(text, name_start, name_end):
                found["remove"].append(item)
            else:
                found["add"].append(item)

    return found


_HISTORY_QUESTION = re.compile(
    r"(?:讲讲|说说|聊聊|谈谈|讲一下|说一下|聊一下|介绍|科普|解释|说明|查一下|查查|想知道|想了解|了解一下|"
    r"注意事项|危害|原因|症状|预防|"
    r"怎么办|怎么治|怎么吃|怎么看|如何|能不能|可以吗|是不是|正常吗|严重吗|是什么|吃什么|不能吃|能吃|什么|"
    r"诊断证明|开个证明|吗|呢|？|\?)"
)
_OOT_DISEASE_SUFFIXES = (
    "炎", "病", "症", "结石", "息肉", "囊肿", "增生", "结节", "溃疡",
    "疹", "瘤", "癌", "突出", "梗", "衰", "亢", "减", "藓", "积水", "反流", "糜烂", "痛", "手术",
)
_OOT_TRANSIENT = {
    "感冒", "发烧", "发热", "咳嗽", "流鼻涕", "上火", "拉肚子", "腹泻",
    "着凉", "嗓子疼", "喉咙痛", "头痛", "头疼", "肚子疼", "胃疼", "牙疼", "失眠",
}
_OOT_HISTORY_PATTERN = re.compile(
    r"(?:得了|患了|患有|查出|确诊了?|诊断为|体检发现|检查出|做过)\s*(?:了|有)?\s*([\u4e00-\u9fa5]{2,12})"
)
_HISTORY_LLM_CUES = ("得了", "患了", "患有", "确诊", "查出", "诊断", "病史", "医生说", "医院说", "体检发现", "做过", "手术")

_HISTORY_LLM_SYSTEM = (
    "你是健康档案病史抽取器。只从用户原话中提取明确陈述的本人或家族疾病或手术史名称，输出 JSON 数组，不要解释。\n"
    '格式：[{"history_type":"personal或family","name":"原话中的病名或手术名","action":"add或remove"}]\n'
    "规则：\n"
    "1. name 必须是用户原话中逐字出现的子串（2到16个字），严禁改写或脑补。\n"
    "2. 排除一过性小症状（如感冒、发烧、咳嗽、拉肚子）和纯提问。\n"
    "3. 没有明确病史或手术史陈述时返回 []。"
)


def _clean_oot_disease(raw: str) -> str:
    name = (raw or "").strip()
    for sep in _HISTORY_BREAK:
        if sep in name:
            name = name.split(sep, 1)[0]
    for cure in _HISTORY_CURE:
        if name.endswith(cure):
            name = name[: -len(cure)]
    name = name.strip()
    if len(name) < 2 or len(name) > 12:
        return ""
    if name in _OOT_TRANSIENT or name in _AMBIGUOUS_ORGAN_TERMS:
        return ""
    if not any(name.endswith(sfx) for sfx in _OOT_DISEASE_SUFFIXES):
        return ""
    return name


_AMBIGUOUS_ORGAN_TERMS: dict[str, str] = {
    "结石": "例如：肾结石、胆结石、输尿管结石",
    "结节": "例如：甲状腺结节、肺结节、乳腺结节",
    "息肉": "例如：胆囊息肉、胃息肉、肠息肉",
    "囊肿": "例如：肝囊肿、肾囊肿、卵巢囊肿",
    "增生": "例如：乳腺增生、前列腺增生",
    "溃疡": "例如：胃溃疡、十二指肠溃疡、口腔溃疡",
}
_ORGAN_PREFIX_CHARS = set("肾胆肝肺胃肠脑心鼻咽喉耳眼口舌牙皮骨腰颈胸乳子宫卵巢前列腺膀胱尿输尿管甲状腺胰脾食管")


def detect_ambiguous_history(text: str) -> dict[str, str] | None:
    """识别无部位限定的歧义病名（如「我得了结石」「体检有结节」），用于弹补齐确认卡而非盲猜。"""
    raw = (text or "").strip().rstrip("。！？!?，,；; ")
    if not raw or _HISTORY_QUESTION.search(raw):
        return None
    if extract_histories(raw)["add"] or extract_histories(raw)["remove"]:
        return None
    for term, examples in _AMBIGUOUS_ORGAN_TERMS.items():
        idx = raw.find(term)
        if idx == -1:
            continue
        prefix = raw[max(0, idx - 3) : idx]
        if any(ch in _ORGAN_PREFIX_CHARS for ch in prefix):
            continue
        return {
            "term": term,
            "placeholder": examples,
            "message": f"你提到有「{term}」，请问具体是哪个部位的{term}？补充后会为你准确记录到档案",
        }
    return None


def _clean_l2_spoken(raw: str) -> str:
    text = re.sub(r"[。！？!?，,；;\s]+", "", raw or "").strip()
    for prefix in ("我最近", "最近", "我以前", "以前", "我查出", "查出", "我得了", "得了", "我有", "我"):
        if text.startswith(prefix) and len(text) > len(prefix) + 1:
            text = text[len(prefix) :]
            break
    return text.rstrip("了呀呢吧")[:16] or (raw or "").strip()[:16]


async def extract_histories_with_llm(
    text: str, llm: Any = None, *, force_llm: bool = False
) -> dict[str, list[dict[str, str]]]:
    """三级病史抽取：先走预置表与句式规则，未命中且有线索（或已确认是档案维护轮）时按需调轻量 LLM。"""
    from app.tools.histories import CUSTOM_PREFIX, suggest_normalize

    base = extract_histories(text)
    if base["add"] or base["remove"]:
        return base
    raw = (text or "").strip().rstrip("。！？!?，,；; ")
    if not raw or _HISTORY_QUESTION.search(raw):
        return base
    # 无部位限定的歧义病名（如「我得了结石」）直接弃权，交由补齐确认卡让用户明确部位
    if detect_ambiguous_history(raw) is not None:
        return base
    # 过敏陈述走独立过敏源通道，不进病史 LLM 抽取，避免「对花生过敏」重复落成 personal 病史
    allergens = extract_allergens(raw)
    if (allergens["add"] or allergens["remove"]) and not any(cue in raw for cue in _HISTORY_LLM_CUES):
        return base
    # L2 语义召回：BGE-M3 病名概念库近邻匹配（如「肾里有石头」「腰子长结石」），
    # 设相似度下限与间隔门槛；命中后仍落 custom:<原话> + suggested_code，由用户确认卡决定。
    if "手术" not in raw:
        try:
            from app.tools.disease_semantic import recall_disease_concept

            hit = await recall_disease_concept(raw)
        except Exception:  # noqa: BLE001
            hit = None
        if hit is not None:
            history_type = _history_type_of(raw, len(raw) // 2)
            action = "remove" if _history_removed(raw, 0, len(raw)) else "add"
            spoken = _clean_l2_spoken(raw)
            base[action].append(
                {
                    "history_type": history_type,
                    "condition_code": CUSTOM_PREFIX + spoken,
                    "condition_label": spoken,
                    "suggested_code": hit["code"],
                    "suggested_label": hit["label"],
                }
            )
            return base

    if not force_llm and not any(cue in raw for cue in _HISTORY_LLM_CUES):
        return base
    if llm is None or not getattr(llm, "ready", False):
        return base

    try:
        reply = await asyncio.wait_for(
            llm.complete(_HISTORY_LLM_SYSTEM, raw[:400], temperature=0, agent="data_collector"),
            timeout=6,
        )
        cleaned = re.sub(r"^```(?:json)?", "", (reply or "").strip()).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()
        parsed = json.loads(cleaned)
    except Exception as exc:  # noqa: BLE001
        log.warning("history llm extract failed: %s", exc)
        return base

    if not isinstance(parsed, list):
        return base

    for entry in parsed[:5]:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        # 硬护栏：必须是用户原话精确子串，防模型脑补或被注入改写
        if not name or len(name) < 2 or len(name) > 16 or name not in raw or name in _OOT_TRANSIENT:
            continue
        history_type = "family" if entry.get("history_type") == "family" else "personal"
        action = "remove" if entry.get("action") == "remove" else "add"
        suggestion = suggest_normalize(name)
        item = {
            "history_type": history_type,
            "condition_code": CUSTOM_PREFIX + name,
            "condition_label": name,
            "suggested_code": suggestion["code"] if suggestion else "",
            "suggested_label": suggestion["label"] if suggestion else "",
        }
        base[action].append(item)
    return base

