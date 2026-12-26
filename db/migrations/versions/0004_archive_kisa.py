"""Move the retired Kisa model into schema `archive`. Nothing is dropped.

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0004_archive_kisa.up.sql")


def downgrade() -> None:
    run_sql("0004_archive_kisa.down.sql")
