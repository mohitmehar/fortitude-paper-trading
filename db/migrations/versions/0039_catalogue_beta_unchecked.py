"""Catalogue: a flag for strategies listed on their backtest alone (25 Nov 2026).

Revision ID: 0039
Revises: 0038 (open beta admit, PR 71)

Adds ``strategy_catalogue.beta_unchecked`` and widens 0026's "listed needs a
passed gate" check to "or the row carries that flag". Only the desk sets it, and
only while ``DESK_BETA_SKIP_GATE`` is on (ADR 0011). The table's RLS and grants
are unchanged (0013, 0026).
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0039_catalogue_beta_unchecked.up.sql")


def downgrade() -> None:
    run_sql("0039_catalogue_beta_unchecked.down.sql")
