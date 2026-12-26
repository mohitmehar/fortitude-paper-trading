"""invites.opened_at, paper_accounts and the four onboarding functions (Module 3).

Revision ID: 0021
Revises: 0020
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0021_onboarding_and_paper_accounts.up.sql")


def downgrade() -> None:
    run_sql("0021_onboarding_and_paper_accounts.down.sql")
