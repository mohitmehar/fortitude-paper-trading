"""Alerts, the event stream, the audit tables, the AI ledger and the job queue.

Revision ID: 0012
Revises: 0011
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0012_alerts_events_audit_ai_jobs.up.sql")


def downgrade() -> None:
    run_sql("0012_alerts_events_audit_ai_jobs.down.sql")
