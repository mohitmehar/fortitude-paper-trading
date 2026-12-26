"""rule_drafts, the per-case risk map and the readback suite (Module 8).

Revision ID: 0027
Revises: 0026
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0027_rule_drafts_and_case_risk.up.sql")


def downgrade() -> None:
    run_sql("0027_rule_drafts_and_case_risk.down.sql")
