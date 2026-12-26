"""Archive venue_connections and whatsapp_links: paper trading holds no key.

Revision ID: 0015
Revises: 0014
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0015_archive_key_custody.up.sql")


def downgrade() -> None:
    run_sql("0015_archive_key_custody.down.sql")
