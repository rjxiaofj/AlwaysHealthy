"""计划标题与周期的一致性。

用户说过「把标题也改成跟计划周期一致」。这里要保证两件事：
1. 周期变了标题跟着变
2. 用户自己改过名字的标题不能被覆盖
"""

from datetime import date, timedelta

import pytest

from app.agents import supervisor
from app.services.plan_service import _is_auto_title


def test_auto_title_detected():
    assert _is_auto_title("7天健康管理计划")
    assert _is_auto_title("14天健康管理计划")
    assert _is_auto_title("30天健康管理计划")


def test_user_title_not_treated_as_auto():
    """用户自己起的名不能被周期同步覆盖。

    PATCH /plans/{id} 允许改名，改名后就是用户的意图，系统不该改它。
    """
    assert not _is_auto_title("我的增肌计划")
    assert not _is_auto_title("备赛期")
    assert not _is_auto_title("7天计划")
    # 中文数字是用户手写的，不是系统格式
    assert not _is_auto_title("七天健康管理计划")


def test_explicit_duration_detected():
    """判断这句话里有没有明确说周期。

    调整时用这个决定要不要改周期：没说的话必须沿用原计划，
    否则「每天晚上7点去健身」会把 7 天计划改成默认 14 天。
    """
    assert supervisor.has_explicit_duration("生成一个七天计划")
    assert supervisor.has_explicit_duration("再来14天")
    assert supervisor.has_explicit_duration("改成一个月的")
    assert supervisor.has_explicit_duration("两周吧")

    assert not supervisor.has_explicit_duration("每天晚上7点要去健身")
    assert not supervisor.has_explicit_duration("改成早上八点跑步")
    assert not supervisor.has_explicit_duration("这个菜太咸")


def test_duration_default_would_change_plan():
    """确认问题存在：没有周期表达时 plan_duration_from 返回默认值。

    这正是标题变成 14 天的原因——原计划 7 天，用户只说了改时间。
    """
    assert supervisor.plan_duration_from("每天晚上7点要去健身") == 14
    assert not supervisor.has_explicit_duration("每天晚上7点要去健身")
