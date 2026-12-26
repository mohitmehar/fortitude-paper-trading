"""Fixtures for the api tests that need a real, migrated Postgres.

Run with ``make test-db``. They connect as the real runtime roles
(``fortitude_app``, ``fortitude_admin``) so grants and forced RLS are in play,
which is the whole point: the in-memory store cannot tell you that a query is
refused. Passwords are the dev ones from ``db/init/00_roles.sql``.

These tests **skip** until Module 3's tables and functions are in a migration.
They used to apply the SQL from ``docs/schema-requests/module-3.md`` themselves,
which was worse than it looked: it left ``paper_accounts`` and
``paper_account_resets`` in the shared database permanently, so the migration
tests then measured a schema that no migration had produced, and
``test_every_user_table_has_a_factory`` and ``0018``'s policy count both failed
for a reason that had nothing to do with them. A test suite may not change the
schema it is being run against.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import pytest

from fortitude_core.config import read_dotenv
from fortitude_core.db import use_selector_event_loop

use_selector_event_loop()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[4]

PASSWORDS = {
    "fortitude_migrator": "dev_migrator_pw",
    "fortitude_app": "dev_app_pw",
    "fortitude_admin": "dev_admin_pw",
    "fortitude_system": "dev_system_pw",
}


def _role_url(base: str, role: str, driver: str) -> str:
    parts = urlsplit(base.replace("postgresql+psycopg://", "postgresql://"))
    host = parts.hostname or "localhost"
    port = f":{parts.port}" if parts.port else ""
    return f"{driver}://{role}:{PASSWORDS[role]}@{host}{port}{parts.path}"


@pytest.fixture(scope="session")
def pg() -> Iterator[dict[str, str]]:
    env = {**read_dotenv(REPO / ".env"), **os.environ}
    base = env.get("TEST_DATABASE_URL") or env.get("DATABASE_URL_MIGRATOR")
    if not base:
        pytest.skip("no database: set TEST_DATABASE_URL (see make test-db)")
    sync = _role_url(base, "fortitude_migrator", "postgresql")
    try:
        conn = psycopg.connect(sync, autocommit=True)
    except psycopg.OperationalError:
        pytest.skip("the test database is not reachable")
    with conn:
        have = conn.execute(
            "select to_regprocedure('app.issue_invite(uuid,uuid,bytea)') is not null"
        ).fetchone()
        if have is None or not have[0]:
            pytest.skip(
                "Module 3's tables and functions are not in a migration yet. The SQL "
                "is in docs/schema-requests/module-3.md and lands in the migration "
                "that folds the four request files together (docs/RECONCILE.md, "
                "item 1). These tests run as soon as it does."
            )
    yield {
        "migrator": _role_url(base, "fortitude_migrator", "postgresql+psycopg"),
        "app": _role_url(base, "fortitude_app", "postgresql+psycopg"),
        "system": _role_url(base, "fortitude_system", "postgresql+psycopg"),
        "admin": _role_url(base, "fortitude_admin", "postgresql+psycopg"),
    }


@pytest.fixture(scope="session")
def pg6(pg: dict[str, str]) -> dict[str, str]:
    """Module 6's schema. Skips, exactly like ``pg``, until it is in a migration.

    Nothing here applies DDL. The SQL is in ``docs/schema-requests/module-6.md``
    and lands with the migration that folds the request files together
    (docs/RECONCILE.md, item 1). To run these tests before then, apply that
    block to a scratch database by hand; never to the shared one from a test.
    """
    sync = pg["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync, autocommit=True) as conn:
        row = conn.execute(
            """
            select to_regclass('public.daily_summaries') is not null
               and to_regclass('public.bakeoff_fix_hours') is not null
               and exists (select 1 from information_schema.columns
                            where table_name = 'alerts' and column_name = 'held')
               and exists (select 1 from information_schema.columns
                            where table_name = 'positions' and column_name = 'exit_reason')
            """
        ).fetchone()
    if row is None or not row[0]:
        pytest.skip(
            "Module 6's tables and columns are not in a migration yet. The SQL is in "
            "docs/schema-requests/module-6.md and lands with the migration that folds "
            "the request files together (docs/RECONCILE.md, item 1)."
        )
    return pg
