"""菜品口味反馈与长期口味档案

Revision ID: d3a7f9c1b5e2
Revises: c8d1e5f2a7b9
Create Date: 2026-12-13 20:40:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d3a7f9c1b5e2"
down_revision: Union[str, None] = "c8d1e5f2a7b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 卡片上要显示口味标签，菜名也要能单独取出来做反馈与去重
    with op.batch_alter_table("plan_tasks", schema=None) as batch_op:
        batch_op.add_column(sa.Column("taste", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("dish_name", sa.String(length=128), nullable=True))

    op.create_table(
        "dish_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("plan_id", sa.Uuid(), nullable=True),
        sa.Column("dish_name", sa.String(length=128), nullable=False),
        sa.Column("cooking_style", sa.String(length=32), nullable=True),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["plan_tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["plan_id"], ["health_plans.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", "user_id", name="uq_dish_feedback_per_task"),
    )
    op.create_index("ix_dish_feedback_user_id", "dish_feedback", ["user_id"])
    op.create_index("ix_dish_feedback_created_at", "dish_feedback", ["created_at"])
    op.create_index("ix_dish_feedback_user_dish", "dish_feedback", ["user_id", "dish_name"])

    op.create_table(
        "taste_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("spice_level", sa.String(length=16), nullable=True),
        sa.Column("dislikes", sa.JSON(), nullable=True),
        sa.Column("salty_styles", sa.JSON(), nullable=True),
        sa.Column("bland_styles", sa.JSON(), nullable=True),
        sa.Column("greasy_styles", sa.JSON(), nullable=True),
        sa.Column("loved_dishes", sa.JSON(), nullable=True),
        sa.Column("banned_dishes", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_taste_profile_per_user"),
    )
    op.create_index("ix_taste_profiles_user_id", "taste_profiles", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_taste_profiles_user_id", table_name="taste_profiles")
    op.drop_table("taste_profiles")
    op.drop_index("ix_dish_feedback_user_dish", table_name="dish_feedback")
    op.drop_index("ix_dish_feedback_created_at", table_name="dish_feedback")
    op.drop_index("ix_dish_feedback_user_id", table_name="dish_feedback")
    op.drop_table("dish_feedback")
    with op.batch_alter_table("plan_tasks", schema=None) as batch_op:
        batch_op.drop_column("dish_name")
        batch_op.drop_column("taste")