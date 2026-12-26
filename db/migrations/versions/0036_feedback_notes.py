"""Feedback notes: what the form sends, and the team's read (Z4, 19 Nov 2026).

Revision ID: 0036
Revises: 0035

``feedback`` has existed since 0012 with forced RLS and an owner policy (0013).
This adds what the in-app form sends (the path he came from and whether we may
contact him), bounds the note at 2,000 characters in the database as well as
the api, lets the screen be optional, and gives ``fortitude_admin`` a read-only
policy and grant so the team can read notes. No role gets DELETE.
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0036_feedback_notes.up.sql")


def downgrade() -> None:
    run_sql("0036_feedback_notes.down.sql")
