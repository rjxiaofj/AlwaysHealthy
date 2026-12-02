"""同一天并发打卡的回归。

同一任务同一天的打卡有唯一键 `uq_checkin_per_day`。两个请求同时进来时都会
先查到「没有记录」再同时插入，后到的那个撞唯一键。原来的实现只做了
check-then-insert，没捕 `IntegrityError`，接口直接 500。正确行为是按更新处理，
返回同一行，状态码 200。
"""

import asyncio

from tests.helpers import activate_plan, today_task_id


async def test_concurrent_checkin_returns_single_record(client, auth) -> None:
    plan = await activate_plan(client, auth)
    task_id = today_task_id(plan)

    responses = await asyncio.gather(
        *[
            client.post(
                f"/api/v1/tasks/{task_id}/checkins",
                headers=auth,
                json={"status": "completed", "feedback": f"第{index}次"},
            )
            for index in range(5)
        ]
    )

    assert [item.status_code for item in responses] == [200] * 5
    ids = {item.json()["data"]["id"] for item in responses}
    assert len(ids) == 1