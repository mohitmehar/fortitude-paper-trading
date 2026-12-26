"""Margin mode on orders and positions (isolated or cross, per trade).

Revision ID: 0030
Revises: 0029
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0030_margin_mode.up.sql")


def downgrade() -> None:
    run_sql("0030_margin_mode.down.sql")
