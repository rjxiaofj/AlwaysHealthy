"""报告记录 AI 分析结果字段

Revision ID: c9d4e5f7a120
Revises: d3a7f9c1b5e2
Create Date: 2026-12-15 13:20:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c9d4e5f7a120"
down_revision: Union[str, None] = "d3a7f9c1b5e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("report_records", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "analysis_payload",
                sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("report_records", schema=None) as batch_op:
        batch_op.drop_column("analysis_payload")
