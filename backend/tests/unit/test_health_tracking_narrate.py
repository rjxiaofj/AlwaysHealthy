from datetime import UTC, datetime

from app.agents.health_tracking import narrate
from app.schemas.tracking import TrendOut, TrendPoint


def test_narrate_accepts_pydantic_trend_out():
    now = datetime.now(UTC)
    trend = TrendOut(
        metric_code="systolic_bp",
        label="收缩压",
        unit="mmHg",
        points=[
            TrendPoint(measured_at=now, value=130.0),
            TrendPoint(measured_at=now, value=120.0),
        ],
        latest=120.0,
        average=125.0,
        minimum=120.0,
        maximum=130.0,
        change=-10.0,
    )
    text = narrate(
        {
            "task_total": 5,
            "task_completed": 3,
            "completion_rate": 60,
            "metrics": [trend],
            "notes": [],
        }
    )
    assert "阶段完成率 60%" in text
    assert "收缩压从 130.0 变为 120.0mmHg，整体下降" in text


def test_narrate_handles_single_point_trend_out():
    now = datetime.now(UTC)
    trend = TrendOut(
        metric_code="systolic_bp",
        label="收缩压",
        unit="mmHg",
        points=[TrendPoint(measured_at=now, value=120.0)],
        latest=120.0,
        average=120.0,
        minimum=120.0,
        maximum=120.0,
        change=None,
    )
    text = narrate(
        {
            "task_total": 5,
            "task_completed": 3,
            "completion_rate": 60,
            "metrics": [trend],
            "notes": [],
        }
    )
    assert "120.0 mmHg" in text
    assert "还看不出趋势" in text
