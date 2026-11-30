"""头像文件落到用户表的可空字段

Revision ID: b6e4a2c8d1f5
Revises: d9b2c7e4a1f3
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b6e4a2c8d1f5"
down_revision: Union[str, None] = "d9b2c7e4a1f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("avatar_path", sa.String(length=512), nullable=True))
        batch_op.add_column(sa.Column("avatar_mime", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("avatar_updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("avatar_updated_at")
        batch_op.drop_column("avatar_mime")
        batch_op.drop_column("avatar_path")
