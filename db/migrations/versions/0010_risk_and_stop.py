"""Limits that can only be tightened, risk checks, kill switches and cooldowns.

Revision ID: 0010
Revises: 0009
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0010_risk_and_stop.up.sql")


def downgrade() -> None:
    run_sql("0010_risk_and_stop.down.sql")
