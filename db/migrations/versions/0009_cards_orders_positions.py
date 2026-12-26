"""Trade cards, orders, brackets, fills, positions and the one-owner rule.

Revision ID: 0009
Revises: 0008
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0009_cards_orders_positions.up.sql")


def downgrade() -> None:
    run_sql("0009_cards_orders_positions.down.sql")
