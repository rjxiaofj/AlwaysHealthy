"""可穿戴 OAuth 一次性 state

Revision ID: 9d2e8b3a6c41
Revises: 5c7f9a1e4b20
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9d2e8b3a6c41"
down_revision: Union[str, None] = "5c7f9a1e4b20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "wearable_oauth_states",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("state_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("state_hash", name="uq_wearable_oauth_state_hash"),
    )
    with op.batch_alter_table("wearable_oauth_states", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_wearable_oauth_states_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("wearable_oauth_states", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_wearable_oauth_states_user_id"))
    op.drop_table("wearable_oauth_states")