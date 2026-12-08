"""设备台账与读数确认凭据

Revision ID: b8f2c4d6e913
Revises: f5a9c1d4e607

四处改动：
1. 新建 wearable_devices，四类来源（华为/小米/蓝牙/文件导入）的设备台账。
   令牌仍留 wearable_bindings，因为那边的 access_token_enc 是 NOT NULL，
   蓝牙与文件导入没有令牌，混在一张表就得让令牌列可空。
2. health_metric_records 补 verified_by_user_id 与 verified_at，记录「谁在什么时候
   确认了这条设备读数」。用户在趋势页逐日确认后才进评估快照。
3. medical_histories 补 condition_label，承载用户自定义病症的展示名。
   condition_code 落 custom:<原话>，预置编码那一列留空，展示时查编码表。
4. 把已有的 pending 设备读数保持不变，不回填确认人：没有用户确认过的数据不该
   凭空获得确认凭据。同理，已有的既往史条目 condition_label 留空，展示时回落到编码表。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b8f2c4d6e913"
down_revision: Union[str, None] = "f5a9c1d4e607"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "wearable_devices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("device_name", sa.String(length=64), nullable=False),
        sa.Column("device_model", sa.String(length=64), nullable=True),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("capibility", sa.JSON(), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("wearable_devices", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_wearable_devices_user_id"), ["user_id"], unique=False)

    with op.batch_alter_table("health_metric_records", schema=None) as batch_op:
        batch_op.add_column(sa.Column("verified_by_user_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_foreign_key(
            "fk_metric_verified_by_user",
            "users",
            ["verified_by_user_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("medical_histories", schema=None) as batch_op:
        batch_op.add_column(sa.Column("condition_label", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("medical_histories", schema=None) as batch_op:
        batch_op.drop_column("condition_label")

    with op.batch_alter_table("health_metric_records", schema=None) as batch_op:
        batch_op.drop_constraint("fk_metric_verified_by_user", type_="foreignkey")
        batch_op.drop_column("verified_at")
        batch_op.drop_column("verified_by_user_id")

    with op.batch_alter_table("wearable_devices", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_wearable_devices_user_id"))
    op.drop_table("wearable_devices")