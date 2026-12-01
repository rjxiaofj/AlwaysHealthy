"""可穿戴厂商绑定表

Revision ID: 5c7f9a1e4b20
Revises: b6e4a2c8d1f5

一条用户对一个厂商只留一条绑定。令牌存密文，明文只在进程内短暂出现。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "5c7f9a1e4b20"
down_revision: Union[str, None] = "b6e4a2c8d1f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "wearable_bindings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("access_token_enc", sa.Text(), nullable=False),
        sa.Column("refresh_token_enc", sa.Text(), nullable=True),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("external_user_id", sa.String(length=128), nullable=True),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "provider", name="uq_wearable_binding_user_provider"),
    )
    with op.batch_alter_table("wearable_bindings", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_wearable_bindings_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("wearable_bindings", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_wearable_bindings_user_id"))
    op.drop_table("wearable_bindings")