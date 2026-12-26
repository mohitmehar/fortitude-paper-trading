"""Row-level security on every table, forced, with the grants from 5.1.

Revision ID: 0013
Revises: 0012
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0013_rls_policies_and_grants.up.sql")


def downgrade() -> None:
    run_sql("0013_rls_policies_and_grants.down.sql")
