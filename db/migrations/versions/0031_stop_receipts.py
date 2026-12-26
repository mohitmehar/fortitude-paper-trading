"""What STOP did, durably: receipts and the close-all token (K5).

Revision ID: 0031
Revises: 0030
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0031_stop_receipts.up.sql")


def downgrade() -> None:
    run_sql("0031_stop_receipts.down.sql")
