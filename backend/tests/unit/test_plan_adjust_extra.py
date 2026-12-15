

def test_supervisor_routes_schedule_change_to_adjust():
    """「每天晚上7点要去健身」必须走 plan_adjust，不能落进 consult。

    落进 consult 会回一段「固定时间训练有助于形成节律」的泛泛建议，
    计划一个字都没改——用户会觉得说了等于没说。
    """
    from app.agents import supervisor

    assert supervisor.detect("每天晚上7点要去健身") == "plan_adjust"
    assert supervisor.detect("改成九点跑步") == "plan_adjust"
    assert supervisor.detect("把运动挪到早上") == "plan_adjust"


def test_supervisor_does_not_overmatch_daily_life_questions():
    """「每天」这类词不能泛化成调整意图。

    一旦把「每天」当关键词，「每天应该睡多久」这种真正的咨询会被误判成改计划。
    """
    from app.agents import supervisor

    assert supervisor.detect("每天应该睡多久") == "consult"
    assert supervisor.detect("我每天都很累") == "consult"
    assert supervisor.detect("高血压怎么办") == "assessment"


def test_apply_adjustment_syncs_completion_criteria_when_title_changes() -> None:
    from datetime import date
    from app.agents import plan_adjust

    tasks = [
        {
            "id": "t1",
            "title": "快走二十分钟",
            "category": "exercise",
            "description": "能说话但略喘的强度，不追求配速",
            "completion_criteria": "连续快走不少于二十分钟",
            "scheduled_time": "19:00",
            "frequency": "every_other_day",
            "duration_minutes": 20,
            "checkin_type": "boolean",
        }
    ]
    updated, changed, _ = plan_adjust.apply_adjustment(
        tasks,
        {"action": "update", "task_id": "t1", "title": "健身", "scheduled_time": "19:00"},
        start=date(2026, 12, 15),
        duration_days=7,
    )
    assert updated[0]["title"] == "健身"
    assert "快走" not in updated[0]["completion_criteria"]
    assert "健身" in updated[0]["completion_criteria"]
    assert "快走" not in updated[0]["description"]
    assert any(item["field"] == "title" and item["to"] == "健身" for item in changed)
