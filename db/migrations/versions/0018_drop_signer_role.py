"""Drop the fortitude_signer role. Spec 01 asks for five, and names them.

Revision ID: 0018
Revises: 0017
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0018_drop_signer_role.up.sql")


def downgrade() -> None:
    run_sql("0018_drop_signer_role.down.sql")
