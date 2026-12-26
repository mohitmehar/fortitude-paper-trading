"""instrument_spec_log, binance_symbol_map and series_checks (spec 01, O1).

Revision ID: 0020
Revises: 0019
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0020_market_data_tables.up.sql")


def downgrade() -> None:
    run_sql("0020_market_data_tables.down.sql")
