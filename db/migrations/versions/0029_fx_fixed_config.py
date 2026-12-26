"""Allow a hand-set rupee rate as a third fx_rates source (owner decision, 13 Nov 2026).

Revision ID: 0029
Revises: 0028
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0029_fx_fixed_config.up.sql")


def downgrade() -> None:
    run_sql("0029_fx_fixed_config.down.sql")
