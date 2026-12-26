"""The NYSE calendar and the eval suite registry.

Revision ID: 0014
Revises: 0013
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0014_seed_reference.up.sql")


def downgrade() -> None:
    run_sql("0014_seed_reference.down.sql")
