"""signer_ledger becomes order_send_ledger: the gap it guards outlived the signer.

Revision ID: 0017
Revises: 0016
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0017_rename_signer_ledger.up.sql")


def downgrade() -> None:
    run_sql("0017_rename_signer_ledger.down.sql")
