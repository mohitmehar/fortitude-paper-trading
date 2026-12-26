"""Calendar: the venue's replacement US-stock symbols (24 Dec 2026).

Revision ID: 0041
Revises: 0040

Data only: renames the five symbols inside ``calendar_events.instruments``.
``updated_at`` is left alone, because the events themselves were not re-checked.
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0041_calendar_new_stock_symbols.up.sql")


def downgrade() -> None:
    run_sql("0041_calendar_new_stock_symbols.down.sql")
