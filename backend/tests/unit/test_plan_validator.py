from datetime import date, timedelta

from app.tools import plan_validator


def build_draft(days=14, tasks_per_day=2, criteria="完成记录"):
    start = date(2026, 1, 1)
    tasks = []
    for index in range(days):
        for _ in range(tasks_per_day):
            tasks.append(
                {
                    "title": "记录血压",
                    "description": "静坐五分钟",
                    "scheduled_date": start + timedelta(days=index),
                    "completion_criteria": criteria,
                }
            )
    return {
        "duration_days": days,
        "start_date": start,
        "end_date": start + timedelta(days=days - 1),
        "tasks": tasks,
    }


def test_valid_draft_passes():
    assert plan_validator.validate(build_draft())["ok"] is True


def test_duration_below_seven_days_rejected():
    draft = build_draft(days=6)
    result = plan_validator.validate(draft)
    assert result["ok"] is False
    assert any("7 到 1095" in item for item in result["errors"])


def test_non_multiple_of_seven_rejected():
    for bad in (5, 10, 15, 31, 45, 1096):
        draft = build_draft(days=bad)
        result = plan_validator.validate(draft)
        assert result["ok"] is False, f"expected {bad} to fail validation"


def test_multiples_of_seven_months_and_years_accepted():
    for good in (7, 14, 21, 28, 30, 35, 60, 90, 180, 365, 730, 1095):
        draft = build_draft(days=good, tasks_per_day=1)
        result = plan_validator.validate(draft)
        assert result["ok"] is True, f"expected {good} to pass validation: {result['errors']}"


def test_normalize_duration_and_label():
    assert plan_validator.normalize_duration(5) == 7
    assert plan_validator.normalize_duration(10) == 14
    assert plan_validator.normalize_duration(30) == 30
    assert plan_validator.normalize_duration(90) == 90
    assert plan_validator.normalize_duration(365) == 365
    assert plan_validator.normalize_duration(2000) == 1095
    assert plan_validator.format_duration_label(14) == "14天"
    assert plan_validator.format_duration_label(30) == "30天"
    assert plan_validator.format_duration_label(90) == "3个月"
    assert plan_validator.format_duration_label(365) == "1年"
    assert plan_validator.format_duration_label(730) == "2年"


def test_task_outside_period_rejected():
    draft = build_draft(days=7)
    draft["tasks"][0]["scheduled_date"] = draft["end_date"] + timedelta(days=1)
    result = plan_validator.validate(draft)
    assert result["ok"] is False
    assert any("日期不在计划周期内" in item for item in result["errors"])


def test_missing_completion_criteria_rejected():
    draft = build_draft(days=7, criteria=" ")
    result = plan_validator.validate(draft)
    assert result["ok"] is False
    assert any("完成标准" in item for item in result["errors"])


def test_forbidden_medical_wording_rejected():
    draft = build_draft(days=7, criteria="按处方每天服用 20 毫克")
    result = plan_validator.validate(draft)
    assert result["ok"] is False
    assert any("不允许的表述" in item for item in result["errors"])


def test_too_many_tasks_warns():
    # 每日上限放宽到 8（三餐 + 监测/运动），超过 8 项才提示负担偏高
    draft = build_draft(days=7, tasks_per_day=9)
    result = plan_validator.validate(draft)
    assert result["ok"] is True
    assert result["warnings"]


def test_three_meals_plus_two_not_warned():
    # 一日三餐 + 两项监测/运动属于正常量，不该触发负担警告
    draft = build_draft(days=7, tasks_per_day=5)
    result = plan_validator.validate(draft)
    assert result["ok"] is True
    assert not result["warnings"]


def test_empty_tasks_rejected():
    draft = build_draft(days=7)
    draft["tasks"] = []
    assert plan_validator.validate(draft)["ok"] is False
