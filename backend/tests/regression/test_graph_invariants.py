"""图级与落库入口不变量测试：直接检验跨节点约束，防止同类 bug 反复回归。"""

import pytest

from app.agents import data_collector
from app.agents.emergency_router import get_router
from app.agents.profile_validator import validate as validate_profile


def test_invalid_profile_values_rejected_before_db():
    # 17 岁未成年人、500 斤（250kg）、身高 300 均不通过范围校验
    assert not validate_profile({"age": 17, "height_cm": 170, "weight_kg": 60})["ok"]
    assert not validate_profile({"height_cm": 300})["ok"]
    assert not validate_profile({"weight_kg": 350})["ok"]


def test_disease_questions_never_extract_histories():
    for text in (
        "血压高不能吃什么",
        "胃炎吃什么养胃",
        "糖尿病能吃什么水果",
        "贫血吃什么好",
        "高血压是什么",
        "我想了解一下糖尿病",
        "直接告诉我我是不是高血压",
    ):
        res = data_collector.extract_histories(text)
        assert res["add"] == [] and res["remove"] == [], f"unexpected history from question: {text} -> {res}"


def test_emergency_rules_cover_stroke_bleeding_overdose():
    router = get_router()
    assert router.check("我突然说话不清，半边身子没力气")
    assert router.check("我吐血了")
    assert router.check("我吃了很多安眠药")
