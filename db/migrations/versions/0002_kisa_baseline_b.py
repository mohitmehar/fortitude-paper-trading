"""Kisa baseline B: venues and market data, wrapped verbatim.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0002_kisa_baseline_b.sql")


def downgrade() -> None:
    run_sql("0002_kisa_baseline_b.down.sql")
