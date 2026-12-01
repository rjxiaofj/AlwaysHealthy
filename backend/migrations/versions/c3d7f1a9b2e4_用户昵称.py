"""用户可编辑昵称

后台要能改自己的显示昵称，与头像一起用于侧边栏展示。空表示回落到用户名。

Revision ID: c3d7f1a9b2e4
Revises: 9d2e8b3a6c41
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3d7f1a9b2e4"
down_revision: Union[str, None] = "9d2e8b3a6c41"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("nickname", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("nickname")
