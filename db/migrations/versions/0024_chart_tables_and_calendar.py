"""The chart's own tables, and the calendar columns three modules asked for (Module 4).

Revision ID: 0024
Revises: 0023
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0024_chart_tables_and_calendar.up.sql")


def downgrade() -> None:
    run_sql("0024_chart_tables_and_calendar.down.sql")
