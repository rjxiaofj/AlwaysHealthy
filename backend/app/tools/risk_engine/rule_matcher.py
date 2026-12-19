import math
from typing import Any

from app.tools.risk_engine.rule_loader import Rule


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _comparable(value: Any, target: Any) -> bool:
    if isinstance(value, bool) or isinstance(target, bool):
        return False
    return _finite_float(value) is not None and _finite_float(target) is not None


def compare(value: Any, operator: str, target: Any) -> bool:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and _finite_float(value) is None:
        return False
    if isinstance(target, (int, float)) and not isinstance(target, bool) and _finite_float(target) is None:
        return False
    if operator == "in":
        return value in (target or [])
    if operator == "not_in":
        return value not in (target or [])
    if operator == "between":
        if not isinstance(target, (list, tuple)) or len(target) != 2:
            return False
        if not _comparable(value, target[0]) or not _comparable(value, target[1]):
            return False
        return float(target[0]) <= float(value) <= float(target[1])

    if operator in ("==", "!="):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and _finite_float(value) is None:
            return False
        if isinstance(target, (int, float)) and not isinstance(target, bool) and _finite_float(target) is None:
            return False
        equal = value == target
        return equal if operator == "==" else not equal

    if operator in (">=", ">", "<=", "<"):
        if not _comparable(value, target):
            return False
        left, right = float(value), float(target)
        if operator == ">=":
            return left >= right
        if operator == ">":
            return left > right
        if operator == "<=":
            return left <= right
        return left < right

    return False


def _excluded_condition_met(condition: str, snapshot: dict[str, Any]) -> bool:
    if condition == "医生限制活动":
        return bool(snapshot.get("activity_restricted"))
    if condition == "非空腹采血":
        return snapshot.get("glucose_fasting_confirmed") is False
    return False


def filters_ok(rule: Rule, snapshot: dict[str, Any]) -> bool:
    for key, expected in rule.filters.items():
        if key == "age_gte":
            age = _finite_float(snapshot.get("age"))
            target = _finite_float(expected)
            if age is None or target is None or age < target:
                return False
            continue
        actual = snapshot.get(key)
        if isinstance(actual, (int, float)) and not isinstance(actual, bool) and _finite_float(actual) is None:
            return False
        if isinstance(expected, (int, float)) and not isinstance(expected, bool) and _finite_float(expected) is None:
            return False
        if actual != expected:
            return False
    return True


def match_rule(rule: Rule, snapshot: dict[str, Any]) -> bool:
    if rule.status != "active":
        return False
    if any(_excluded_condition_met(condition, snapshot) for condition in rule.excluded_conditions):
        return False
    if not filters_ok(rule, snapshot):
        return False

    if rule.operator == "all":
        for item in rule.threshold:
            value = snapshot.get(item.get("indicator"))
            if value is None:
                return False
            if not compare(value, item.get("operator", "=="), item.get("value")):
                return False
        return True

    value = snapshot.get(rule.indicator)
    if value is None:
        return False
    return compare(value, rule.operator, rule.threshold)
