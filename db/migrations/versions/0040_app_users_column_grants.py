"""users: column-level UPDATE for the api's role (26 Nov 2026, security review R7).

Revision ID: 0040
Revises: 0039 (catalogue beta flag)

``fortitude_app`` keeps UPDATE on ``display_name``, ``language`` and
``updated_at`` only, so it can never set ``role``, ``status``, ``email`` or
``phone_e164``. RLS and policies are unchanged (0013).
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0040_app_users_column_grants.up.sql")


def downgrade() -> None:
    run_sql("0040_app_users_column_grants.down.sql")
