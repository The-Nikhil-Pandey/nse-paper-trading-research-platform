"""widen entry_level for PVWAP levels

Revision ID: a46260335661
Revises: a0c7dce10dea
Create Date: 2026-11-23 11:38:54.165988
"""
import sqlalchemy as sa
from alembic import op

revision = 'a46260335661'
down_revision = 'a0c7dce10dea'
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("daily_candidates", "suggestions"):
        op.alter_column(table, "entry_level", type_=sa.String(8), existing_type=sa.String(4))


def downgrade() -> None:
    for table in ("daily_candidates", "suggestions"):
        op.alter_column(table, "entry_level", type_=sa.String(4), existing_type=sa.String(8))
