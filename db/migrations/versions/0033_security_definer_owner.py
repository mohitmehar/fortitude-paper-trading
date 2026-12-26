"""Hand the SECURITY DEFINER functions to a role that can see rows (16 Nov 2026).

Revision ID: 0033
Revises: 0032

The six SECURITY DEFINER functions (sign-in lookup, access requests, the three
invite steps, pausing an agent) were owned by ``fortitude_migrator`` and worked
only because, locally and in CI, the migrator *inherits* ``fortitude_system``
and so picks up its ``*_system`` policies (0021's header says so). Production
grants that membership ``with inherit false`` on purpose, so there the bodies
ran under forced RLS with no policy at all: sign-in found nobody and silently
sent no code. Found on the first real deploy.

This revision re-owns every SECURITY DEFINER function the migrator owns to
``fortitude_definer``: NOLOGIN, no BYPASSRLS, owns no table, and a member of
``fortitude_system`` with inheritance. The role itself is made by
``db/init/00_roles.sql`` (local, CI) and ``infra/db/production-roles.sql``
(production), because the migrator may not create roles; this revision only
checks it is there and in the right shape. ``SET search_path`` and the EXECUTE
grants travel with each function unchanged.

A later revision that changes one of these functions must ``set local role
fortitude_definer`` first (in production the migrator holds SET on it, not its
privileges).
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0033_security_definer_owner.up.sql")


def downgrade() -> None:
    run_sql("0033_security_definer_owner.down.sql")
