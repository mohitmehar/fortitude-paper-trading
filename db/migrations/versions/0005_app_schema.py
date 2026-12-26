"""The `app` schema: current_user_id, block_mutation, trading_day.

Revision ID: 0005
Revises: 0004
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0005_app_schema.up.sql")


def downgrade() -> None:
    run_sql("0005_app_schema.down.sql")
