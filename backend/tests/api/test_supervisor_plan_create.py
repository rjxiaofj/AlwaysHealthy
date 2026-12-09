import pytest

from app.agents import supervisor


def test_supervisor_detects_plan_create():
    assert supervisor.detect("帮我做一个增肌计划") == "plan_create"
    assert supervisor.detect("制定一份减脂计划") == "plan_create"


def test_supervisor_keeps_plan_adjust():
    assert supervisor.detect("调整计划") == "plan_adjust"


def test_plan_create_stage_name():
    assert supervisor.describe("plan_create") == "plan_create"
