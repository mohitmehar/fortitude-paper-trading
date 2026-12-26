"""The paper wallet, funding, reconcile records and the fill columns (Module 2).

Revision ID: 0022
Revises: 0021
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0022_paper_wallet_and_fills.up.sql")


def downgrade() -> None:
    run_sql("0022_paper_wallet_and_fills.down.sql")
