"""Agent mandate columns, event cards, wallet signals and the pause function (Module 9).

Revision ID: 0028
Revises: 0027
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0028_thesis_agent.up.sql")


def downgrade() -> None:
    run_sql("0028_thesis_agent.down.sql")
