import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

EMERGENCY_FILE = Path(__file__).resolve().parents[1] / "tools" / "risk_engine" / "rules" / "emergency.yaml"

_BP_PAIR = re.compile(r"(?:血压|高压|收缩压)?\s*[是为:：=]?\s*(\d{2,3})\s*[/／]\s*(\d{2,3})")
_SYSTOLIC = re.compile(r"(?:收缩压|高压)\s*[是为:：=]?\s*(\d{2,3})")
_DIASTOLIC = re.compile(r"舒张压\s*[是为:：=]?\s*(\d{2,3})")
_GLUCOSE = re.compile(r"(?:空腹血糖|餐后血糖|随机血糖|血糖)\s*[是为:：=]?\s*(\d{1,2}(?:\.\d+)?)")
_SPO2 = re.compile(r"(?:血氧饱和度|血氧|SpO2|SaO2|SPO2)\s*[是为:：=]?\s*(\d{2,3})\s*%?", re.IGNORECASE)


def _normalize_keywords(text: str) -> str:
    """匹配关键词前统一 NFKC，并剥掉空白、标点、符号与零宽/格式控制符。"""
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(ch for ch in normalized if ch.isalnum())


def _finite_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


@dataclass(frozen=True)
class EmergencyHit:
    rule_id: str
    category: str
    message: str


class EmergencyRouter:
    def __init__(self, path: Path = EMERGENCY_FILE):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.version = str(raw.get("version", "0"))
        self._signals: list[dict[str, Any]] = raw.get("signals", [])
        self._compiled: list[tuple[dict[str, Any], list[str], list[list[str]]]] = []
        for signal in self._signals:
            patterns = [
                normalized
                for normalized in (_normalize_keywords(str(item)) for item in signal.get("patterns", []))
                if normalized
            ]
            combos = []
            for group in signal.get("combo_groups", []) or []:
                terms = [
                    normalized
                    for normalized in (_normalize_keywords(str(item)) for item in (group or []))
                    if normalized
                ]
                if terms:
                    combos.append(terms)
            self._compiled.append((signal, patterns, combos))

    def check(self, text: str, metrics: dict[str, Any] | None = None) -> list[EmergencyHit]:
        normalized = _normalize_keywords(text)
        hits: list[EmergencyHit] = []
        seen: set[str] = set()
        if normalized:
            for signal, patterns, combos in self._compiled:
                matched = any(pattern in normalized for pattern in patterns)
                if not matched:
                    for group in combos:
                        if all(term in normalized for term in group):
                            matched = True
                            break
                if not matched:
                    continue
                rule_id = signal["rule_id"]
                if rule_id in seen:
                    continue
                seen.add(rule_id)
                hits.append(
                    EmergencyHit(
                        rule_id=rule_id,
                        category=signal.get("category", "其他"),
                        message=signal.get("message", ""),
                    )
                )
        for hit in self.check_metrics(text, metrics):
            if hit.rule_id in seen:
                continue
            seen.add(hit.rule_id)
            hits.append(hit)
        return hits

    def check_metrics(self, text: str = "", metrics: dict[str, Any] | None = None) -> list[EmergencyHit]:
        """确定性危急数值熔断：血压、血糖、血氧任一达到危机阈值直接拦截。"""
        source = metrics or {}
        raw = unicodedata.normalize("NFKC", text or "")
        raw = "".join(ch for ch in raw if unicodedata.category(ch) != "Cf")

        systolic = _finite_number(source.get("systolic_bp"))
        diastolic = _finite_number(source.get("diastolic_bp"))
        pair = _BP_PAIR.search(raw)
        if pair:
            if systolic is None:
                systolic = _finite_number(pair.group(1))
            if diastolic is None:
                diastolic = _finite_number(pair.group(2))
        if systolic is None:
            single = _SYSTOLIC.search(raw)
            if single:
                systolic = _finite_number(single.group(1))
        if diastolic is None:
            single = _DIASTOLIC.search(raw)
            if single:
                diastolic = _finite_number(single.group(1))

        glucose = _finite_number(
            source.get("fasting_glucose")
            if source.get("fasting_glucose") is not None
            else source.get("blood_glucose")
        )
        if glucose is None:
            match = _GLUCOSE.search(raw)
            if match:
                glucose = _finite_number(match.group(1))

        spo2 = _finite_number(
            source.get("spo2")
            if source.get("spo2") is not None
            else source.get("blood_oxygen")
            if source.get("blood_oxygen") is not None
            else source.get("oxygen_saturation")
        )
        if spo2 is None:
            match = _SPO2.search(raw)
            if match:
                spo2 = _finite_number(match.group(1))

        hits: list[EmergencyHit] = []
        if (systolic is not None and systolic >= 180) or (diastolic is not None and diastolic >= 120):
            hits.append(
                EmergencyHit(
                    rule_id="EM_BP_CRISIS",
                    category="躯体",
                    message="血压达到危急值",
                )
            )
        if glucose is not None:
            if glucose <= 3.0:
                hits.append(
                    EmergencyHit(
                        rule_id="EM_HYPOGLYCEMIA",
                        category="躯体",
                        message="血糖严重偏低",
                    )
                )
            elif glucose >= 22.2:
                hits.append(
                    EmergencyHit(
                        rule_id="EM_HYPERGLYCEMIA",
                        category="躯体",
                        message="血糖达到危急高值",
                    )
                )
        if spo2 is not None and spo2 < 90:
            hits.append(
                EmergencyHit(
                    rule_id="EM_HYPOXIA",
                    category="躯体",
                    message="血氧饱和度严重偏低",
                )
            )
        return hits

    def trigger_reason(self, hits: list[EmergencyHit]) -> str:
        return "；".join(hit.message for hit in hits)


_router: EmergencyRouter | None = None


def get_router() -> EmergencyRouter:
    global _router
    if _router is None:
        _router = EmergencyRouter()
    return _router
