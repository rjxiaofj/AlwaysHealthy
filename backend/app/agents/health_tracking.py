from typing import Any


def _field(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def narrate(summary: dict[str, Any]) -> str:
    total = _field(summary, "task_total", 0)
    done = _field(summary, "task_completed", 0)
    rate = _field(summary, "completion_rate", 0)

    parts = [f"截至目前已安排 {total} 项任务，已记录完成 {done} 项，阶段完成率 {rate}%。"]
    if total == 0:
        return "当前计划还没有任务记录，先在计划页确认计划是否已生效。"
    if rate >= 80:
        parts.append("执行情况比较稳定，可以保持现有节奏。")
    elif rate >= 50:
        parts.append("执行了一半以上，可查看剩余任务安排并确认时间是否合适。")
    else:
        parts.append("完成率偏低，更可能是任务安排与作息冲突，不建议直接理解成身体状态变差。")

    metrics = _field(summary, "metrics", []) or []
    if metrics:
        lead = metrics[0]
        change = _field(lead, "change")
        label = _field(lead, "label", "指标")
        points = _field(lead, "points", []) or []
        latest = _field(lead, "latest")
        unit = _field(lead, "unit", "")
        if change is None or not points:
            if latest is not None:
                parts.append(f"{label}目前只有 1 次记录，最新读数为 {latest} {unit}（单次记录还看不出趋势）。".replace("  ", " "))
            else:
                parts.append(f"{label}目前只有一次记录，还看不出趋势。")
        else:
            first_val = _field(points[0], "value")
            direction = "上升" if change > 0 else "下降" if change < 0 else "持平"
            parts.append(
                f"{label}从 {first_val} 变为 {latest}{unit}，整体{direction}。"
                "单周期的变化只能作为观察线索，不能说明病情变化。"
            )
    else:
        parts.append("周期内没有指标记录，趋势部分无法判断。")

    for note in _field(summary, "notes", []) or []:
        if note not in parts:
            parts.append(note)
    return "".join(parts)
