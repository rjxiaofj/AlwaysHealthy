"""放宽文件 mime_type 长度

file_assets.mime_type 原为 varchar(64)，而 Office 三件套的标准 MIME 分别是
docx 71 / xlsx 65 / pptx 73 字符，上传 docx、xlsx、pptx 一律在入库时报
「value too long for type character varying(64)」。放宽到 128 留足余量
（后续若出现更长的自带类型也有空间）。

Revision ID: f5a9c1d4e607
Revises: e2f4b8c7d301
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f5a9c1d4e607"
down_revision: Union[str, None] = "e2f4b8c7d301"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("file_assets") as batch:
        batch.alter_column(
            "mime_type",
            existing_type=sa.String(length=64),
            type_=sa.String(length=128),
            existing_nullable=False,
        )


def downgrade() -> None:
    # 回退前先把超长的行截断，否则 varchar(64) 收不回去
    op.execute("UPDATE file_assets SET mime_type = left(mime_type, 64) WHERE length(mime_type) > 64")
    with op.batch_alter_table("file_assets") as batch:
        batch.alter_column(
            "mime_type",
            existing_type=sa.String(length=128),
            type_=sa.String(length=64),
            existing_nullable=False,
        )