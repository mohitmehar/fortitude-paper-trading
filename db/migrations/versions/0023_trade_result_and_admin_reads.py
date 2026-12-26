"""daily_summaries, the net-result columns and the admin's narrow reads (Module 6).

Revision ID: 0023
Revises: 0022
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0023_trade_result_and_admin_reads.up.sql")


def downgrade() -> None:
    run_sql("0023_trade_result_and_admin_reads.down.sql")
