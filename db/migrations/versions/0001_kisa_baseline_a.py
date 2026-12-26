"""Kisa baseline A: access and trust, wrapped verbatim.

Handover 5.4, Path A: the inherited migrations are not Alembic, so their SQL
becomes revisions unchanged. ``db/migrations/sql/0001_kisa_baseline_a.sql`` is
the file that used to be ``supabase/migrations/0001_access_and_trust.sql``,
moved with ``git mv`` so its history follows it, and not edited. Everything
Fortitude needs differently is an ALTER in a later revision, where a reviewer
can see the before and the after.

Revision ID: 0001
Revises:
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0001_kisa_baseline_a.sql")


def downgrade() -> None:
    run_sql("0001_kisa_baseline_a.down.sql")
