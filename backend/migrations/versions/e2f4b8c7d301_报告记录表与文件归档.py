"""报告记录表与文件归档

用户自建报告记录：一张卡片归一次体检/一份资料，文件挂在记录下。

Revision ID: e2f4b8c7d301
Revises: c3d7f1a9b2e4
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e2f4b8c7d301"
down_revision: Union[str, None] = "c3d7f1a9b2e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "report_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("record_date", sa.Date(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_report_records_user_id", "report_records", ["user_id"])

    # SQLite 的 ALTER TABLE 不支持加外键约束，这里只加列；
    # 生产库是 Postgres，走下面的 batch 分支补约束
    with op.batch_alter_table("file_assets") as batch:
        batch.add_column(sa.Column("report_record_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_file_assets_report_record_id",
            "report_records",
            ["report_record_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_index("ix_file_assets_report_record_id", ["report_record_id"])


def downgrade() -> None:
    with op.batch_alter_table("file_assets") as batch:
        batch.drop_index("ix_file_assets_report_record_id")
        batch.drop_constraint("fk_file_assets_report_record_id", type_="foreignkey")
        batch.drop_column("report_record_id")
    op.drop_index("ix_report_records_user_id", table_name="report_records")
    op.drop_table("report_records")
