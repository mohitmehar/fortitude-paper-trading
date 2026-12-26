"""Fixtures for the worker tests that need a real, migrated Postgres.

Run with ``make test-db``. They connect as ``fortitude_system``, the role the
worker runs as in production, so grants and forced RLS are in play: the whole
point is that an in-memory queue cannot tell you a statement is refused.

**These fixtures skip when the schema is missing and never apply DDL.** A test
suite that creates tables underneath the migration suite makes the migration
tests measure a schema no migration produced (see
``services/api/tests/pg/conftest.py``, which learned this the hard way). The
only statements issued here are reads of the catalogue and the ordinary inserts
and updates the worker itself makes.

The system role has no ``DELETE`` on ``jobs``, so tests do not clean up: each
uses a queue name or key made unique with a uuid, and finishes with every job
it created in a terminal state.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from fortitude_core.config import read_dotenv
from fortitude_core.db import use_selector_event_loop

use_selector_event_loop()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[4]
SYSTEM_PASSWORD = "dev_system_pw"  # db/init/00_roles.sql


def _url(base: str, driver: str) -> str:
    parts = urlsplit(base.replace("postgresql+psycopg://", "postgresql://"))
    host = parts.hostname or "localhost"
    port = f":{parts.port}" if parts.port else ""
    return f"{driver}://fortitude_system:{SYSTEM_PASSWORD}@{host}{port}{parts.path}"


@pytest.fixture(scope="session")
def system_url() -> str:
    env = {**read_dotenv(REPO / ".env"), **os.environ}
    base = env.get("TEST_DATABASE_URL") or env.get("DATABASE_URL_SYSTEM")
    if not base:
        pytest.skip("no database: set TEST_DATABASE_URL (see make test-db)")
    sync = _url(base, "postgresql")
    try:
        conn = psycopg.connect(sync, autocommit=True)
    except psycopg.OperationalError:
        pytest.skip("the test database is not reachable as fortitude_system")
    with conn:
        have = conn.execute(
            "select to_regclass('public.jobs') is not null "
            "and has_table_privilege(current_user, 'public.jobs', 'select,insert,update')"
        ).fetchone()
        if have is None or not have[0]:
            pytest.skip("the jobs table (or the system role's grant on it) is not migrated")
    return _url(base, "postgresql+psycopg")


@pytest.fixture
async def engine(system_url: str) -> AsyncIterator[AsyncEngine]:
    # A private engine per test: the event loop is per test, a pooled connection is not
    # portable across loops.
    eng = create_async_engine(system_url, pool_size=5, max_overflow=5, pool_pre_ping=True)
    yield eng
    await eng.dispose()


@pytest.fixture
def queue_name() -> str:
    return f"t_{uuid4().hex[:12]}"
