"""Listing state, the lab's reproducibility columns and the scanner's evidence (Module 7).

Revision ID: 0026
Revises: 0025
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0026_lab_listing_and_scanner.up.sql")


def downgrade() -> None:
    run_sql("0026_lab_listing_and_scanner.down.sql")
