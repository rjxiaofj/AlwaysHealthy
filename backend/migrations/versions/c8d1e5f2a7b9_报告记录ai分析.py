"""报告记录的 AI 分析

Revision ID: c8d1e5f2a7b9
Revises: b8f2c4d6e913
Create Date: 2026-12-13 15:10:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c8d1e5f2a7b9"
down_revision: Union[str, None] = "b8f2c4d6e913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 分析要跑模型，结果必须落库。每次打开页面重算既慢又贵，同一份资料还会前后不一致
    with op.batch_alter_table("report_records", schema=None) as batch_op:
        batch_op.add_column(sa.Column("ai_analysis", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("ai_analyzed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("report_records", schema=None) as batch_op:
        batch_op.drop_column("ai_analyzed_at")
        batch_op.drop_column("ai_analysis")
