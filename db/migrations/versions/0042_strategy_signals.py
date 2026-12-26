"""Strategy signals: what a switched-on run decided, and releasing idle markets.

Revision ID: 0042
Revises: 0041

ADR 0015. Two user tables with forced RLS, and the one narrow function that
gives a market back once nothing is open on it.
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0042_strategy_signals.up.sql")


def downgrade() -> None:
    run_sql("0042_strategy_signals.down.sql")
