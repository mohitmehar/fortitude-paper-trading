"""Let a candle series say it is a backup from a named third party (oil, 14 Nov 2026).

Revision ID: 0032
Revises: 0030

**Why this is 0032 and not 0031, and what the merger must do.** A parallel
session is building the trader's STOP as revision 0031 (`stop_receipts`,
`close_all_tokens`). STOP merged first, so this revision now follows 0031.
It touches none of STOP's tables and STOP touches none of `series`, `candles`
or `binance_symbol_map`, so re-pointing it changed nothing else.
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0032_backup_history_series.up.sql")


def downgrade() -> None:
    run_sql("0032_backup_history_series.down.sql")
