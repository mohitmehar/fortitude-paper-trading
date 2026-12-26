"""Nudge preferences: "Fewer tips like this", per pattern (T12, 17 Nov 2026).

Revision ID: 0035
Revises: 0034

One table, forced RLS with an owner policy, and a partial index on
``nudge_events`` for the "Wait 30 minutes" hold. The nudges, their choices and
the habit tags already have tables (0024).
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0035_nudge_preferences.up.sql")


def downgrade() -> None:
    run_sql("0035_nudge_preferences.down.sql")
