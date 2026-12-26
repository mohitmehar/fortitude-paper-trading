"""Kisa baseline C: strategies, runs and the workspace, wrapped verbatim.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0003_kisa_baseline_c.sql")


def downgrade() -> None:
    run_sql("0003_kisa_baseline_c.down.sql")
