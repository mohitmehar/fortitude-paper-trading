"""The hand-curated calendar (T6): who wrote each row, from where, and removal.

Revision ID: 0034
Revises: 0033
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0034_curated_calendar.up.sql")


def downgrade() -> None:
    run_sql("0034_curated_calendar.down.sql")
