"""Venue connections, the signer ledger, and the reference and market data.

Revision ID: 0007
Revises: 0006
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0007_venue_and_reference.up.sql")


def downgrade() -> None:
    run_sql("0007_venue_and_reference.down.sql")
