"""Collapse the paper mirror into orders/fills/positions carrying env and run_id.

Revision ID: 0016
Revises: 0015
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0016_collapse_paper_tables.up.sql")


def downgrade() -> None:
    run_sql("0016_collapse_paper_tables.down.sql")
