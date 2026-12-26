"""Strategy runs, agents and mandates, and the paper mirror of the order tables.

Revision ID: 0011
Revises: 0010
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0011_runs_agents_paper.up.sql")


def downgrade() -> None:
    run_sql("0011_runs_agents_paper.down.sql")
