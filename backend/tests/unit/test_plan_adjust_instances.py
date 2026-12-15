
def test_retime_applies_to_all_day_instances():
    """同一条任务在每一天各有一份，改就要全改。

    只改第一个实例的话，用户会看到第一天按新时间提醒、后面几天还是老时间。
    实际验证时确实只有第一天变成了 daily，后面几天还是 every_other_day。
    """
    from datetime import date

    from app.agents import plan_adjust as adjust

    tasks = [
        {"id": f"a{day}", "title": "快走二十分钟", "category": "exercise",
         "scheduled_date": date(2026, 12, day), "scheduled_time": "19:00", "frequency": "every_other_day"}
        for day in (14, 15, 16)
    ]
    tasks.append({"id": "b1", "title": "记录当天饮食", "category": "diet",
                  "scheduled_date": date(2026, 12, 14), "scheduled_time": "20:30", "frequency": "daily"})

    adjustment = {"action": "retime", "task_id": "a14", "scheduled_time": "07:00", "frequency": "daily"}
    new, changed, _ = adjust.apply_adjustment(tasks, adjustment, date(2026, 12, 14), 7)

    walk = [task for task in new if task["title"] == "快走二十分钟"]
    assert len(walk) == 3
    assert all(task["scheduled_time"] == "07:00" for task in walk)
    assert all(task["frequency"] == "daily" for task in walk)

    # 明细要合并：时间和频率各一条，不按天重复刷
    assert len(changed) == 2

    # 其他任务不受影响
    assert any(task["title"] == "记录当天饮食" for task in new)
