"""News screening, the research tables and the derived reference figures (Module 5).

Revision ID: 0025
Revises: 0024
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0025_news_research_and_derived.up.sql")


def downgrade() -> None:
    run_sql("0025_news_research_and_derived.down.sql")
