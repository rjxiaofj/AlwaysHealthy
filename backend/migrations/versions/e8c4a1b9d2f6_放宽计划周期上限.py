"""放宽计划周期上限到 1095 天（3 年）

支持 7 天倍数以及按月、按年定制健康计划，原 ck_plan_duration 限制在 7..30 天，
放宽到 7..1095 天，细粒度合法性（7 天倍数或按月/年）由应用层 plan_validator 守门。

Revision ID: e8c4a1b9d2f6
Revises: d3a7f9c1b5e2
Create Date: 2026-12-19
"""

from typing import Sequence, Union

from alembic import op


revision: str = "e8c4a1b9d2f6"
down_revision: Union[str, None] = "d3a7f9c1b5e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("health_plans") as batch:
        batch.drop_constraint("ck_plan_duration", type_="check")
        batch.create_check_constraint("ck_plan_duration", "duration_days BETWEEN 7 AND 1095")


def downgrade() -> None:
    op.execute("UPDATE health_plans SET duration_days = 30 WHERE duration_days > 30")
    with op.batch_alter_table("health_plans") as batch:
        batch.drop_constraint("ck_plan_duration", type_="check")
        batch.create_check_constraint("ck_plan_duration", "duration_days BETWEEN 7 AND 30")
