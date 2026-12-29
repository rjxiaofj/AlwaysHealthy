"""前置语义补全：会话级防抖合并、健康领域实体提取与确定性条件 Query 改写。

在进入 L1/L2/L3 漏斗前以 0ms 确定性规则消除聊天碎片化与多轮指代省略，
对已含明确主体或处于槽位/确认流转中的句子保持原样，防止语义漂移。
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from typing import Any, Iterable

from app.tools.histories import HISTORY_ALIASES, HISTORY_CODES

_MULTI_PUNCT = re.compile(r"([，,。．.！!？?；;：:、])\1+")
_WHITESPACE = re.compile(r"[ \t\r\f\v]+")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INVISIBLE_CHARS = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]")
_METRIC_TAIL = re.compile(
    r"(?:血压|收缩压|舒张压|高压|低压|空腹血糖|餐后血糖|随机血糖|血糖|糖化血红蛋白|身高|体重|腰围|心率|静息心率|血氧|睡眠|年龄)$"
)
_NUMBER_HEAD = re.compile(r"^(?:\d|[一二两三四五六七八九十])")


def clean_text(text: str) -> str:
    """清理控制字符、零宽字符、重复标点与多余水平空白，保留换行与数值小数点/斜杠。"""
    value = unicodedata.normalize("NFKC", text or "").strip()
    if not value:
        return ""
    value = _CONTROL_CHARS.sub("", value)
    value = _INVISIBLE_CHARS.sub("", value)
    value = _WHITESPACE.sub(" ", value)
    value = _MULTI_PUNCT.sub(r"\1", value)
    return value.strip()


def coalesce_messages(parts: Iterable[str]) -> str:
    """合并同一轮连续发送的碎片消息。

    - 若相邻两段完全相同（网络重发），自动去重；
    - 若前段以指标名结尾且后段以数字开头（如「血压」+「150/95」），用空格衔接保证数值抽取；
    - 其余中文无标点断句用中文逗号衔接，保留多意图分句边界。
    """
    cleaned_parts: list[str] = []
    for raw in parts:
        piece = clean_text(raw)
        if not piece:
            continue
        if cleaned_parts and cleaned_parts[-1] == piece:
            continue
        cleaned_parts.append(piece)
    if not cleaned_parts:
        return ""
    merged = cleaned_parts[0]
    for piece in cleaned_parts[1:]:
        if merged[-1] in "，,。！？!?；;：:、\n":
            merged = f"{merged}{piece}"
        elif _METRIC_TAIL.search(merged) and _NUMBER_HEAD.search(piece):
            merged = f"{merged} {piece}"
        elif "\u4e00" <= merged[-1] <= "\u9fff" and (
            "\u4e00" <= piece[0] <= "\u9fff" or _NUMBER_HEAD.search(piece)
        ):
            merged = f"{merged}，{piece}"
        else:
            merged = f"{merged} {piece}"
    # 各分段入口已 clean_text，末尾不再二次 NFKC，避免刚拼接的中文逗号被归一成半角
    return merged.strip()


class MessageDebouncer:
    """线程安全的按 user_id + conversation_id 双键隔离的会话防抖合并器。"""

    def __init__(self, window_ms: int = 0) -> None:
        self.window_ms = max(int(window_ms or 0), 0)
        self._lock = threading.Lock()
        self._pending: dict[str, list[tuple[float, str]]] = {}

    @staticmethod
    def _key(user_id: Any, conversation_id: Any) -> str:
        return f"{user_id}:{conversation_id}"

    def push(self, user_id: Any, conversation_id: Any, text: str) -> None:
        now = time.monotonic()
        key = self._key(user_id, conversation_id)
        with self._lock:
            self._pending.setdefault(key, []).append((now, text or ""))

    def flush(self, user_id: Any, conversation_id: Any) -> str:
        key = self._key(user_id, conversation_id)
        with self._lock:
            items = self._pending.pop(key, [])
            window_ms = self.window_ms
        if not items:
            return ""
        if window_ms > 0:
            cutoff = time.monotonic() - (window_ms / 1000.0)
            items = [(ts, txt) for ts, txt in items if ts >= cutoff]
            if not items:
                return ""
        return coalesce_messages(txt for _, txt in items)

    def submit(self, user_id: Any, conversation_id: Any, text: str) -> str:
        """提交消息；window_ms <= 0 时在同锁内立即合并缓冲区碎片返回。"""
        key = self._key(user_id, conversation_id)
        now = time.monotonic()
        with self._lock:
            window_ms = self.window_ms
            bucket = self._pending.setdefault(key, [])
            bucket.append((now, text or ""))
            if window_ms <= 0:
                items = self._pending.pop(key, [])
            else:
                items = None
        if window_ms <= 0:
            return coalesce_messages(txt for _, txt in (items or []))
        return ""

    def clear(self, user_id: Any = None, conversation_id: Any = None) -> None:
        with self._lock:
            if user_id is None and conversation_id is None:
                self._pending.clear()
            else:
                self._pending.pop(self._key(user_id, conversation_id), None)


_SHARED_DEBOUNCER = MessageDebouncer(window_ms=0)
_SHARED_LOCK = threading.Lock()


def get_debouncer() -> MessageDebouncer:
    from app.core.config import get_settings

    with _SHARED_LOCK:
        _SHARED_DEBOUNCER.window_ms = max(int(get_settings().intent_debounce_window_ms or 0), 0)
        return _SHARED_DEBOUNCER


def _msg_role_and_text(msg: Any) -> tuple[str, str]:
    if isinstance(msg, dict):
        role = str(msg.get("role") or msg.get("type") or "")
        content = msg.get("content") or ""
    else:
        role = str(getattr(msg, "type", "") or getattr(msg, "role", "") or "")
        content = getattr(msg, "content", "") or ""
    norm_role = "user" if role in ("human", "user") else "assistant"
    text = content if isinstance(content, str) else str(content)
    return norm_role, clean_text(text)


def merge_pending_user_messages(
    history_messages: list[Any] | None,
    current_text: str,
    *,
    max_trailing: int = 3,
) -> tuple[list[Any], str]:
    """合并历史末尾尚未被助手回复的连续用户碎片消息与当前输入。"""
    hist = list(history_messages or [])
    current = clean_text(current_text)
    if not hist:
        return hist, current

    trailing: list[str] = []
    popped = 0
    while hist and popped < max_trailing:
        role, text = _msg_role_and_text(hist[-1])
        if role != "user":
            break
        hist.pop()
        popped += 1
        if text:
            trailing.append(text)
    if not trailing:
        return hist, current
    trailing.reverse()
    if current:
        trailing.append(current)
    return hist, coalesce_messages(trailing)


# 健康领域核心实体与主题词表（别名 -> 规范实体名）
_STATIC_HEALTH_TOPICS: tuple[tuple[str, str], ...] = (
    ("高血压", "高血压"),
    ("血压偏高", "高血压"),
    ("血压高", "高血压"),
    ("低血压", "低血压"),
    ("糖尿病前期", "糖尿病前期"),
    ("糖尿病", "糖尿病"),
    ("高血糖", "糖尿病"),
    ("低血糖", "低血糖"),
    ("高脂血症", "高脂血症"),
    ("高血脂", "高脂血症"),
    ("血脂高", "高脂血症"),
    ("高尿酸血症", "高尿酸血症"),
    ("高尿酸", "高尿酸血症"),
    ("尿酸高", "高尿酸血症"),
    ("痛风", "痛风"),
    ("脂肪性肝病", "脂肪肝"),
    ("脂肪肝", "脂肪肝"),
    ("骨质疏松", "骨质疏松"),
    ("低骨量", "骨质疏松"),
    ("慢性肾脏病", "慢性肾脏病"),
    ("慢性肾病", "慢性肾脏病"),
    ("肾结石", "肾结石"),
    ("胆结石", "胆结石"),
    ("输尿管结石", "输尿管结石"),
    ("尿路结石", "尿路结石"),
    ("慢性胃炎", "慢性胃炎"),
    ("胃炎", "慢性胃炎"),
    ("胃溃疡", "胃溃疡"),
    ("冠心病", "冠心病"),
    ("脑卒中", "脑卒中"),
    ("中风", "脑卒中"),
    ("甲亢", "甲亢"),
    ("甲减", "甲减"),
    ("甲状腺结节", "甲状腺结节"),
    ("睡眠呼吸暂停", "睡眠呼吸暂停"),
    ("失眠", "失眠"),
    ("入睡困难", "失眠"),
    ("焦虑症", "焦虑"),
    ("焦虑", "焦虑"),
    ("抑郁症", "抑郁"),
    ("抑郁", "抑郁"),
    ("贫血", "贫血"),
    ("肥胖", "肥胖"),
    ("肌少症", "肌少症"),
    ("孕期", "孕期"),
    ("孕妇", "孕期"),
    ("怀孕", "孕期"),
    ("更年期", "围绝经期"),
    ("围绝经", "围绝经期"),
    ("空腹血糖", "空腹血糖"),
    ("餐后血糖", "餐后血糖"),
    ("糖化血红蛋白", "糖化血红蛋白"),
    ("低密度脂蛋白", "血脂"),
    ("高密度脂蛋白", "血脂"),
    ("甘油三酯", "血脂"),
    ("胆固醇", "血脂"),
    ("收缩压", "血压"),
    ("舒张压", "血压"),
    ("血压", "血压"),
    ("血糖", "血糖"),
    ("血脂", "血脂"),
    ("静息心率", "心率"),
    ("心率", "心率"),
    ("血氧饱和度", "血氧"),
    ("血氧", "血氧"),
    ("体重指数", "BMI"),
    ("bmi", "BMI"),
    ("身高", "身高"),
    ("体重", "体重"),
    ("腰围", "腰围"),
    ("睡眠卫生", "睡眠"),
    ("睡眠", "睡眠"),
    ("补钙", "补钙"),
    ("钙片", "补钙"),
    ("缺钙", "补钙"),
    ("维生素d", "维生素D"),
    ("蛋白质", "蛋白质"),
    ("膳食纤维", "膳食纤维"),
    ("减盐", "减盐"),
    ("少盐", "减盐"),
    ("控盐", "减盐"),
    ("食盐", "减盐"),
    ("吃多少盐", "减盐"),
    ("控油", "控油"),
    ("烹调油", "控油"),
    ("喝多少水", "饮水"),
    ("喝水", "饮水"),
    ("饮水", "饮水"),
    ("戒烟", "戒烟"),
    ("限酒", "限酒"),
    ("饮酒", "限酒"),
    ("增肌", "增肌"),
    ("减脂", "减脂"),
    ("减肥", "减脂"),
    ("减重", "减脂"),
    ("控糖", "控糖"),
    ("控压", "控压"),
    ("感冒", "感冒"),
    ("发烧", "发热"),
    ("发热", "发热"),
    ("咳嗽", "咳嗽"),
    ("头痛", "头痛"),
    ("头疼", "头痛"),
    ("头晕", "头晕"),
    ("腹泻", "腹泻"),
    ("拉肚子", "腹泻"),
    ("便秘", "便秘"),
    ("花生", "花生"),
    ("海鲜", "海鲜"),
    ("牛奶", "牛奶"),
    ("鸡蛋", "鸡蛋"),
    ("芒果", "芒果"),
    ("坚果", "坚果"),
)


def _build_entity_table() -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    for alias, canonical in _STATIC_HEALTH_TOPICS:
        seen[alias.lower()] = canonical
    for code, label in HISTORY_CODES.items():
        lbl = label.strip()
        if len(lbl) >= 2 and lbl.lower() not in seen:
            seen[lbl.lower()] = lbl
    for alias, code in HISTORY_ALIASES.items():
        al = alias.strip()
        canonical = HISTORY_CODES.get(code, al)
        if len(al) >= 2 and al.lower() not in seen:
            seen[al.lower()] = canonical
    pairs = list(seen.items())
    pairs.sort(key=lambda kv: len(kv[0]), reverse=True)
    return pairs


_ENTITY_PAIRS: list[tuple[str, str]] = _build_entity_table()


def extract_health_entities(text: str) -> list[str]:
    """按最长匹配优先提取健康领域规范实体（疾病/指标/营养主题/过敏原），保序去重。"""
    raw = clean_text(text).lower()
    if not raw:
        return []
    occupied: list[tuple[int, int]] = []
    hits: list[tuple[int, str]] = []
    for alias, canonical in _ENTITY_PAIRS:
        start = 0
        while True:
            idx = raw.find(alias, start)
            if idx < 0:
                break
            end = idx + len(alias)
            start = end
            # ASCII 词（如 bmi）要求边界不粘连其他字母
            if alias.isascii():
                before_ok = idx == 0 or not raw[idx - 1].isalnum()
                after_ok = end == len(raw) or not raw[end].isalnum()
                if not (before_ok and after_ok):
                    continue
            if any(not (end <= s or idx >= e) for s, e in occupied):
                continue
            occupied.append((idx, end))
            hits.append((idx, canonical))
    hits.sort(key=lambda item: item[0])
    out: list[str] = []
    for _, canonical in hits:
        if canonical not in out:
            out.append(canonical)
    return out


_LEADING_PRONOUNS = (
    "那这种病",
    "这种情况",
    "这个问题",
    "这种病",
    "那这个",
    "那那个",
    "这个病",
    "那个病",
    "那平时",
    "那日常",
    "那饮食",
    "那运动",
    "这个",
    "那个",
    "这种",
    "那种",
    "那它",
    "那",
    "这",
    "它",
)

_ELLIPSIS_FOLLOWUP_CUES = (
    "平时要注意什么",
    "日常要注意什么",
    "饮食要注意什么",
    "饮食注意什么",
    "要注意什么",
    "注意什么",
    "不能吃什么",
    "能吃什么",
    "可以吃什么",
    "吃什么水果",
    "吃什么好",
    "怎么调理",
    "如何调理",
    "怎么预防",
    "如何预防",
    "怎么控制",
    "如何控制",
    "怎么改善",
    "怎么缓解",
    "什么原因引起的",
    "是什么原因",
    "是怎么引起的",
    "有什么危害",
    "有什么风险",
    "有什么症状",
    "能运动吗",
    "可以运动吗",
    "需要复查吗",
)

_STANDALONE_CHITCHAT_OR_CMD = (
    "你好",
    "您好",
    "早上好",
    "下午好",
    "晚上好",
    "谢谢",
    "多谢",
    "好的",
    "好哒",
    "知道了",
    "明白",
    "收到",
    "不用了",
    "没事了",
    "再见",
    "你是谁",
    "你能做什么",
    "怎么用",
    "打卡",
    "历史报告",
    "上次评估",
    "健康评估",
    "风险评估",
    "更新档案",
    "修改档案",
)


def _anchor_from_history(last_entities: Iterable[str] | None, history_messages: list[Any] | None) -> str:
    ent_list = [str(e).strip() for e in (last_entities or ()) if str(e).strip()]
    if ent_list:
        return ent_list[-1]
    for msg in reversed(list(history_messages or [])):
        role, text = _msg_role_and_text(msg)
        if role != "user" or not text:
            continue
        found = extract_health_entities(text)
        if found:
            return found[-1]
    return ""


def _strip_leading_pronoun(text: str) -> tuple[str, bool]:
    for prefix in _LEADING_PRONOUNS:
        if text.startswith(prefix):
            rest = text[len(prefix) :].lstrip(" ，,、的")
            # 「那平时…」「那饮食…」剥掉「那」但保留「平时…」「饮食…」
            if prefix in ("那平时", "那日常", "那饮食", "那运动"):
                rest = prefix[1:] + text[len(prefix) :]
            return rest.strip(), True
    return text, False


def conditional_query_rewrite(
    question: str,
    *,
    last_entities: Iterable[str] | None = None,
    history_messages: list[Any] | None = None,
    awaiting: str = "",
    pending_approval_type: str = "",
) -> tuple[str, bool, list[str]]:
    """确定性条件 Query 改写（0ms）。

    仅在无显式主体的指代/省略追问句且上文存在明确健康实体锚点时补全主语；
    处于槽位追问或确认卡流转中的槽位补答、计划修改指令、独立完整问句一律原样放行。
    返回 (改写后文本, 是否发生改写, 当前轮有效健康实体列表)。
    """
    text = clean_text(question)
    if not text:
        return "", False, []

    current_entities = extract_health_entities(text)
    in_flow = bool((awaiting or "").strip() or (pending_approval_type or "").strip())

    # 处于待补槽位或确认卡交互态时，短回复是槽位值或确认意见，不拼接上轮科普实体
    if in_flow:
        return text, False, current_entities

    # 已含明确健康主体、或属于寒暄/明确业务指令、或包含多项新数字指标时不做改写
    if current_entities:
        return text, False, current_entities
    if any(w in text.lower() for w in _STANDALONE_CHITCHAT_OR_CMD):
        return text, False, []
    if len(re.findall(r"\d", text)) >= 2:
        return text, False, []
    if any(w in text for w in ("计划", "方案", "菜单", "改成", "改到", "挪到", "取消", "暂停")):
        return text, False, []

    stripped, had_pronoun = _strip_leading_pronoun(text)
    has_ellipsis_cue = any(cue in text for cue in _ELLIPSIS_FOLLOWUP_CUES)
    short_particle_followup = len(text) <= 8 and text.endswith(("呢", "呢？", "呢?", "吗", "吗？", "吗?"))

    if not (had_pronoun or has_ellipsis_cue or short_particle_followup):
        return text, False, []
    # 超过 18 字且无指代前缀的长句视为独立问题，防止跨域问题被上轮锚点劫持
    if len(text) > 18 and not had_pronoun:
        return text, False, []

    anchor = _anchor_from_history(last_entities, history_messages)
    if not anchor:
        return text, False, []

    body = stripped if had_pronoun else text
    if not body:
        return text, False, [anchor]
    rewritten = clean_text(f"{anchor}{body}")
    updated_entities = extract_health_entities(rewritten) or [anchor]
    return rewritten, rewritten != text, updated_entities
