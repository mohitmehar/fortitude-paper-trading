"""Ready-made strategies, his own, their versions, and backtests.

Revision ID: 0008
Revises: 0007
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0008_strategies_and_lab.up.sql")


def downgrade() -> None:
    run_sql("0008_strategies_and_lab.down.sql")
