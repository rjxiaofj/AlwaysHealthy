"""计划增量调整的测试。

核心要验证的不是「能不能改」，而是「改的时候有没有把别的任务弄丢」。
用户只说改健身时间，快走和饮食记录必须还在——这正是截图里暴露的问题。
"""

from datetime import date

from app.agents import plan_adjust as adjust


def _tasks() -> list[dict]:
    return [
        {"id": "t1", "title": "快走二十分钟", "category": "exercise", "scheduled_time": "19:00", "frequency": "every_other_day"},
        {"id": "t2", "title": "记录当天饮食", "category": "diet", "scheduled_time": "20:30", "frequency": "daily"},
        {"id": "t3", "title": "测量并记录血压", "category": "monitoring", "scheduled_time": "08:00", "frequency": "daily"},
    ]


def test_parse_time_evening_7():
    """「晚上7点」必须是 19:00，不能是 07:00。

    只取到 7 就存进计划，用户会在早上七点收到提醒。
    """
    assert adjust.parse_time_text("每天晚上7点要去健身") == "19:00"
    assert adjust.parse_time_text("19:00") == "19:00"
    assert adjust.parse_time_text("下午3点") == "15:00"
    assert adjust.parse_time_text("早上8点") == "08:00"


def test_parse_time_chinese_numerals():
    assert adjust.parse_time_text("晚上七点") == "19:00"
    assert adjust.parse_time_text("晚上七点半") == "19:30"
    assert adjust.parse_time_text("上午十点") == "10:00"


def test_parse_time_returns_none_when_absent():
    assert adjust.parse_time_text("把计划改一下") is None
    assert adjust.parse_time_text("") is None


def test_retime_keeps_other_tasks():
    """只改一个任务的时间，其他任务必须原样保留。

    截图里的问题：说「晚上7点健身」，快走和饮食记录被重排掉。
    根因是整份计划被重建，不是识别不出意图。
    """
    tasks = _tasks()
    adjustment = {"action": "retime", "task_id": "t1", "scheduled_time": "19:00"}
    new, changed, removed = adjust.apply_adjustment(tasks, adjustment, date(2026, 12, 14), 7)

    assert len(new) == len(tasks)
    assert removed == []
    titles = {task["title"] for task in new}
    assert "记录当天饮食" in titles
    assert "测量并记录血压" in titles


def test_retime_updates_frequency_when_daily():
    """用户说「每天」，原来的隔天任务要改成每天。

    只改时间的话，时间对了但还是一周只去三次。
    """
    tasks = _tasks()
    adjustment = {
        "action": "retime",
        "task_id": "t1",
        "scheduled_time": "19:00",
        "frequency": "daily",
    }
    new, changed, _ = adjust.apply_adjustment(tasks, adjustment, date(2026, 12, 14), 7)

    target = next(task for task in new if task["id"] == "t1")
    assert target["scheduled_time"] == "19:00"
    assert target["frequency"] == "daily"
    # 两项改动都要记下来，前端才能说清改了什么
    fields = {item["field"] for item in changed}
    assert "scheduled_time" in fields
    assert "frequency" in fields


def test_fallback_prefers_existing_exercise_task():
    """模型不可用时，有运动任务就改它的时间，不新建。"""
    result = adjust.fallback_adjustment("每天晚上7点要去健身", _tasks())
    assert result["action"] == "retime"
    assert result["scheduled_time"] == "19:00"
    assert result["frequency"] == "daily"
    # 兜底给的是分类，具体 id 由调用方补
    assert result["target_category"] == "exercise"


def test_fallback_adds_when_no_exercise_task():
    """没有运动任务时才新增，而不是去改别的任务。"""
    tasks = [task for task in _tasks() if task["category"] != "exercise"]
    result = adjust.fallback_adjustment("每天晚上7点要去健身", tasks)
    assert result["action"] == "add"
    assert result["task"]["scheduled_time"] == "19:00"


def test_fallback_does_nothing_without_time():
    """没说清时间就不要乱改。"""
    result = adjust.fallback_adjustment("这个计划感觉不太好", _tasks())
    assert result["action"] == "none"


def test_add_spreads_across_all_days():
    """新增的任务要铺到每一天，不能只有第一天。"""
    adjustment = {
        "action": "add",
        "task": {
            "title": "去健身",
            "category": "exercise",
            "scheduled_time": "19:00",
            "frequency": "daily",
            "duration_minutes": 60,
        },
    }
    new, changed, _ = adjust.apply_adjustment(_tasks(), adjustment, date(2026, 12, 14), 7)
    added = [task for task in new if task["title"] == "去健身"]
    assert len(added) == 7
    assert all(task["scheduled_time"] == "19:00" for task in added)


def test_add_every_other_day():
    adjustment = {
        "action": "add",
        "task": {"title": "去健身", "category": "exercise", "scheduled_time": "19:00", "frequency": "every_other_day"},
    }
    new, _, _ = adjust.apply_adjustment([], adjustment, date(2026, 12, 14), 7)
    assert len(new) == 4


def test_remove_only_target():
    tasks = _tasks()
    adjustment = {"action": "remove", "task_id": "t2"}
    new, changed, removed = adjust.apply_adjustment(tasks, adjustment, date(2026, 12, 14), 7)
    assert len(new) == 2
    assert removed[0]["title"] == "记录当天饮食"
    assert {task["title"] for task in new} == {"快走二十分钟", "测量并记录血压"}


def test_none_action_changes_nothing():
    tasks = _tasks()
    new, changed, removed = adjust.apply_adjustment(tasks, {"action": "none"}, date(2026, 12, 14), 7)
    assert new == tasks
    assert changed == []
    assert removed == []


def test_parse_response_retime():
    raw = '{"action":"retime","task_id":"t1","scheduled_time":"19:00"}'
    parsed = adjust.parse_adjust_response(raw)
    assert parsed["action"] == "retime"
    assert parsed["scheduled_time"] == "19:00"


def test_parse_response_normalizes_chinese_time():
    """模型可能给「晚上7点」，要归一成 19:00 再存。"""
    raw = '{"action":"retime","task_id":"t1","scheduled_time":"晚上7点"}'
    parsed = adjust.parse_adjust_response(raw)
    assert parsed["scheduled_time"] == "19:00"


def test_parse_response_rejects_garbage():
    assert adjust.parse_adjust_response("我觉得应该改一下") is None
    assert adjust.parse_adjust_response('{"action":"rewrite_everything"}') is None
    assert adjust.parse_adjust_response("") is None


def test_prompt_forbids_full_rewrite():
    """提示词必须明确禁止重写整份计划。

    让模型重写整份，它就一定会顺手改动别的任务。
    """
    prompt = adjust.build_adjust_prompt("每天晚上7点去健身", _tasks(), 7)
    assert "不要重写整份计划" in prompt
    assert "其他任务一律不动" in prompt
    assert "快走二十分钟" in prompt


def test_update_replaces_only_matching_task_across_all_days():
    """「19:00的快走帮我改成健身，所有的都改」只改快走的所有天数实例，不动其他任务。"""
    tasks = [
        {"id": "w1", "title": "快走二十分钟", "category": "exercise", "scheduled_date": date(2026, 12, 15), "scheduled_time": "19:00", "frequency": "every_other_day"},
        {"id": "w2", "title": "快走二十分钟", "category": "exercise", "scheduled_date": date(2026, 12, 17), "scheduled_time": "19:00", "frequency": "every_other_day"},
        {"id": "d1", "title": "记录当天饮食", "category": "diet", "scheduled_date": date(2026, 12, 15), "scheduled_time": "20:30", "frequency": "daily"},
        {"id": "m1", "title": "测量并记录血压", "category": "monitoring", "scheduled_date": date(2026, 12, 15), "scheduled_time": "08:00", "frequency": "daily"},
    ]
    plan_adj = adjust.fallback_adjustment("19:00的快走帮我改成健身，所有的都改", tasks)
    assert plan_adj["action"] == "update"
    assert plan_adj["title"] == "健身"

    new, changed, removed = adjust.apply_adjustment(tasks, plan_adj, date(2026, 12, 15), 7)
    assert removed == []
    assert [t["title"] for t in new if t["category"] == "exercise"] == ["健身", "健身"]
    assert all(t["scheduled_time"] == "19:00" for t in new if t["category"] == "exercise")
    # 其他任务原样保留，标题与时间都不变
    diet = next(t for t in new if t["id"] == "d1")
    bp = next(t for t in new if t["id"] == "m1")
    assert diet["title"] == "记录当天饮食" and diet["scheduled_time"] == "20:30"
    assert bp["title"] == "测量并记录血压" and bp["scheduled_time"] == "08:00"
    assert any(item["field"] == "title" and item["to"] == "健身" for item in changed)


def test_update_works_on_draft_tasks_without_ids():
    """草稿任务没有 id 字段时，也不能因为空串碰撞而误改其他任务。"""
    draft_tasks = [
        {"title": "测量并记录血压", "category": "monitoring", "scheduled_date": date(2026, 12, 15), "scheduled_time": "08:00", "frequency": "daily"},
        {"title": "快走二十分钟", "category": "exercise", "scheduled_date": date(2026, 12, 15), "scheduled_time": "19:00", "frequency": "every_other_day"},
        {"title": "快走二十分钟", "category": "exercise", "scheduled_date": date(2026, 12, 17), "scheduled_time": "19:00", "frequency": "every_other_day"},
        {"title": "记录当天饮食", "category": "diet", "scheduled_date": date(2026, 12, 15), "scheduled_time": "20:30", "frequency": "daily"},
    ]
    adj = adjust.fallback_adjustment("把19:00的快走改成健身", draft_tasks)
    new, changed, _ = adjust.apply_adjustment(draft_tasks, adj, date(2026, 12, 15), 7)
    assert [t["title"] for t in new if t["category"] == "exercise"] == ["健身", "健身"]
    assert next(t for t in new if t["category"] == "monitoring")["title"] == "测量并记录血压"
    assert next(t for t in new if t["category"] == "diet")["title"] == "记录当天饮食"
    assert len(changed) == 1


def test_parse_response_update():
    raw = '{"action":"update","task_id":"t1","title":"健身","scheduled_time":"晚上7点"}'
    parsed = adjust.parse_adjust_response(raw)
    assert parsed is not None
    assert parsed["action"] == "update"
    assert parsed["title"] == "健身"
    assert parsed["scheduled_time"] == "19:00"