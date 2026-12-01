"""华为采样解析的纯函数守卫。真实 HTTP 在接口用例里用假客户端替换。"""

from datetime import UTC, datetime

from app.integrations.huawei_health import HuaweiHealthClient, _ns_to_datetime, day_end_utc


def test_nanosecond_timestamp_converts_to_utc() -> None:
    moment = _ns_to_datetime(1_700_000_000_123_000_000)
    assert moment is not None
    assert moment.tzinfo == UTC
    assert moment.year == 2023


def test_invalid_timestamp_returns_none() -> None:
    assert _ns_to_datetime(None) is None
    assert _ns_to_datetime("not-a-number") is None
    assert _ns_to_datetime(-1) is None


def test_step_value_only_reads_step_fields() -> None:
    values = [
        {"fieldName": "heart_rate", "integerValue": 80},
        {"fieldName": "steps_delta", "integerValue": 320},
    ]
    assert HuaweiHealthClient._step_value(values) == 320
    assert HuaweiHealthClient._step_value([{"fieldName": "steps_delta", "floatValue": 12.7}]) == 12
    assert HuaweiHealthClient._step_value([{"fieldName": "heart_rate", "integerValue": 80}]) is None
    assert HuaweiHealthClient._step_value(None) is None


def test_day_end_is_chinese_business_day_end() -> None:
    from datetime import date

    assert day_end_utc(date(2026, 12, 1)) == datetime(2026, 12, 1, 15, 59, 59, tzinfo=UTC)