"""Recorded order books, the rupee rate, and the margin fields Module 2 needs (D7).

Revision ID: 0019
Revises: 0018
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0019_orderbooks_fx_and_margin.up.sql")


def downgrade() -> None:
    run_sql("0019_orderbooks_fx_and_margin.down.sql")
