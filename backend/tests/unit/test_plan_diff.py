"""计划变更卡的差异计算。

重点验证「只改时间」不会被显示成「删一条 + 加一条」。
用户看到「删除 快走三十分钟」会以为自己的任务被删了，实际只是改了时间。
"""

from datetime import date
from uuid import uuid4

from app.db.models import PlanTask
from app.services.change_card_service import diff_tasks


def _task(title: str, scheduled_time: str, category: str = "exercise", day: int = 14) -> PlanTask:
    return PlanTask(
        id=uuid4(),
        plan_version_id=uuid4(),
        title=title,
        category=category,
        scheduled_date=date(2026, 12, day),
        scheduled_time=scheduled_time,
        completion_criteria="完成即可",
        checkin_type="boolean",
    )


def test_no_change_reports_nothing():
    tasks = [_task("快走二十分钟", "19:00"), _task("记录当天饮食", "20:30", "diet")]
    diff = diff_tasks(tasks, tasks)
    assert diff["structural"] == 0
    assert diff["total"] == 0


def test_time_change_is_not_reported_as_delete():
    """只改时间要识别成「时间改动」，不能算成删了一条。

    _task_key 含时间，时间一变 key 就变。不特殊处理的话，
    diff 会把它算进 removed，聊天卡上显示「删除 快走二十分钟」，
    用户以为任务被删了——这正是截图里让人误会的地方。
    """
    old = [_task("快走二十分钟", "19:00"), _task("记录当天饮食", "20:30", "diet")]
    new = [_task("快走二十分钟", "18:00"), _task("记录当天饮食", "20:30", "diet")]

    diff = diff_tasks(old, new)
    assert diff["counts"]["removed"] == 0
    assert diff["counts"]["added"] == 0
    assert diff["structural"] == 1

    item = diff["items"][0]
    assert item["title"] == "快走二十分钟"
    assert item["before"] == "19:00"
    assert item["after"] == "18:00"


def test_time_change_does_not_count_other_tasks():
    """改一个任务的时间，其他任务的计数不能跟着变。"""
    old = [
        _task("快走二十分钟", "19:00"),
        _task("记录当天饮食", "20:30", "diet"),
        _task("测量并记录血压", "08:00", "monitoring"),
    ]
    new = [
        _task("快走二十分钟", "07:00"),
        _task("记录当天饮食", "20:30", "diet"),
        _task("测量并记录血压", "08:00", "monitoring"),
    ]
    diff = diff_tasks(old, new)
    assert diff["structural"] == 1


def test_real_add_and_remove_still_detected():
    """真删任务时仍要报出来，不能被时间改动的处理吃掉。"""
    old = [_task("快走二十分钟", "19:00"), _task("记录当天饮食", "20:30", "diet")]
    new = [_task("快走二十分钟", "19:00")]

    diff = diff_tasks(old, new)
    assert diff["counts"]["removed"] == 1
    # 删除项的 before 字段存的就是被删任务的标题
    removed_item = next(item for item in diff["items"] if item.get("before") == "记录当天饮食")
    assert removed_item["day_count"] == 1


def test_multi_day_time_change_merges_into_one_row():
    """多天都改同一时间时，明细要合并成一行，不要刷十几条。"""
    old = [_task("快走二十分钟", "19:00", day=day) for day in range(14, 21)]
    new = [_task("快走二十分钟", "07:00", day=day) for day in range(14, 21)]

    diff = diff_tasks(old, new)
    # 计数按合并后的行数算：7 天改同一件事，用户看到的是 1 处改动
    assert diff["structural"] == 1
    # 明细合并后只留一行
    assert len(diff["items"]) == 1
    assert diff["items"][0]["day_count"] == 7


def test_meal_change_stays_summarized():
    """三餐换菜只汇总，不逐条列。逐条列会把真正的结构调整淹掉。"""
    old = [_task("早餐 · 牛奶燕麦", "07:30", "meal")]
    new = [_task("早餐 · 小米粥", "07:30", "meal")]

    diff = diff_tasks(old, new)
    assert diff["meal_summary"]["changed"] == 1
    assert diff["structural"] == 0
def test_multi_day_time_change_counts_as_one():
    """改 4 天的同一任务时间，计数要算 1 处，不能算 4 处。

    文案写「4 处结构调整」而明细只有一条，用户点开会以为漏了三条。
    """
    old = [_task("快走二十分钟", "19:00", day=day) for day in range(14, 18)]
    new = [_task("快走二十分钟", "08:00", day=day) for day in range(14, 18)]

    diff = diff_tasks(old, new)
    assert diff["structural"] == 1
    assert len(diff["items"]) == 1
    assert diff["items"][0]["day_count"] == 4


def test_multi_day_removal_merges_counts_with_structural():
    """连续多天删除同一任务，counts 也要按合并后的行数算，与 structural 对得上。"""
    old = [_task("晨起称重", "07:00", "monitoring", day=day) for day in range(14, 21)]
    new: list[PlanTask] = []

    diff = diff_tasks(old, new)
    assert diff["structural"] == 1
    assert diff["counts"]["removed"] == 1
    assert diff["counts"]["changed"] + diff["counts"]["added"] + diff["counts"]["removed"] == diff["structural"]
