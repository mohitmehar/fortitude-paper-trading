"""Fixtures for the engine tests that need a real, migrated Postgres.

Run with ``make test-db``. They connect as **``fortitude_system``**, which is
the role the engine actually runs as, so forced RLS, the column grants and the
append-only triggers are all in play. The in-memory store and the recording
fake connection in ``tests/engine/test_persistence.py`` cannot tell you that a
statement is refused, which is the whole reason this suite exists:
``PostgresJournal`` was written, unit-tested and never once run against a
database (docs/RECONCILE.md item 4).

**This fixture skips when the schema it needs is missing, and it never applies
DDL.** ``services/api/tests/pg/conftest.py`` is the pattern and says why: a
suite there used to apply the SQL from a schema-request file itself, which left
two tables in the shared database permanently, so the migration tests then
measured a schema no migration had produced and two unrelated tests failed. A
test suite may not change the schema it is being run against.

**Nothing is left behind either.** Every test runs inside one transaction that
is rolled back, because ``fortitude_system`` has no DELETE on any of these
tables — correctly, rule 6 — so a committed row could not be cleaned up
afterwards. The rollback is what lets this suite share a database with the
migration suite.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from fortitude_core.config import read_dotenv
from fortitude_core.db import use_selector_event_loop

use_selector_event_loop()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[4]

PASSWORDS = {
    "fortitude_migrator": "dev_migrator_pw",
    "fortitude_system": "dev_system_pw",
    "fortitude_app": "dev_app_pw",
    "fortitude_admin": "dev_admin_pw",
}

#: What this suite needs, and the revision each part landed in. The engine does
#: not write migrations (``db/`` has one owner), so a missing piece is a skip
#: with a name on it rather than a failure.
NEEDED = """
    select to_regclass('public.paper_ledger')      is not null
       and to_regclass('public.funding_charges')   is not null
       and to_regclass('public.service_heartbeats') is not null
       and to_regclass('public.fidelity_alerts')   is not null
       and exists (select 1 from information_schema.columns
                    where table_name = 'positions' and column_name = 'exit_reason')
       and exists (select 1 from information_schema.columns
                    where table_name = 'fills' and column_name = 'fx_rate')
       and exists (select 1 from information_schema.columns
                    where table_name = 'instruments'
                      and column_name = 'maintenance_margin_fraction')
"""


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
        have = conn.execute(NEEDED).fetchone()
        if have is None or not have[0]:
            pytest.skip(
                "the engine's tables and columns are not in a migration yet: "
                "paper_ledger, funding_charges, service_heartbeats, fidelity_alerts "
                "(0022, 0023), positions.exit_reason (0023), fills.fx_rate (0022) "
                "and instruments.maintenance_margin_fraction (0019). The requests "
                "are in docs/schema-requests/module-2.md; this suite runs as soon "
                "as they land. It applies no DDL of its own."
            )
    yield {
        "migrator": _role_url(base, "fortitude_migrator", "postgresql+psycopg"),
        "system": _role_url(base, "fortitude_system", "postgresql+psycopg"),
        "app": _role_url(base, "fortitude_app", "postgresql+psycopg"),
        "admin": _role_url(base, "fortitude_admin", "postgresql+psycopg"),
    }


@pytest.fixture
async def conn(pg: dict[str, str]) -> AsyncIterator[AsyncConnection]:
    """One ``fortitude_system`` connection in one transaction, rolled back.

    The journal is built around a connection and never commits — that is how
    rule 6 is made unavoidable — so handing it one of these is exactly how the
    engine uses it in production, minus the commit.
    """
    engine = create_async_engine(pg["system"], poolclass=None)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()
    await engine.dispose()


@pytest.fixture
async def seed(conn: AsyncConnection) -> dict[str, UUID]:
    """A user, a listed instrument and a trade card, inside the transaction.

    Every row the engine writes has a foreign key into one of these three, so
    there is no way to test the journal without them. All three are inserted as
    ``fortitude_system``, which has INSERT on each — a fixture that needed the
    migrator would be testing a role the engine never uses.

    ``instruments.env`` is ``'testnet'``: its CHECK is the one ``env`` column in
    the schema that does not allow ``'paper'``. See
    ``docs/schema-requests/module-2.md``.
    """
    suffix = uuid4().hex[:10].upper()
    user_id = (
        await conn.execute(
            text(
                """
                insert into users (display_name, phone_e164)
                values ('pg engine test', :phone)
                returning id
                """
            ),
            {"phone": "9" + str(uuid4().int)[:9]},
        )
    ).scalar_one()

    instrument_id = (
        await conn.execute(
            text(
                """
                insert into instruments
                  (venue, env, symbol, product_id, display_name, contract_value,
                   quoting_asset, settling_asset, tick_size, min_size_contracts,
                   maker_fee_rate, taker_fee_rate, max_leverage_venue,
                   funding_interval_hours, market_hours_profile, listed,
                   initial_margin_fraction, maintenance_margin_fraction)
                values
                  ('delta_india', 'testnet', :symbol, :product_id, 'Gold', 0.01,
                   'USD', 'USD', 0.05, 1, 0.0002, 0.0005, 20, 8, 'gold_24x5', true,
                   0.05, 0.004)
                returning id
                """
            ),
            {"symbol": f"PGT{suffix}", "product_id": int(suffix[:6], 16) % 2_000_000},
        )
    ).scalar_one()

    card_id = (
        await conn.execute(
            text(
                """
                insert into trade_cards
                  (user_id, source_kind, owner_kind, env, instrument_id, side, body,
                   max_loss_paise, status, expires_at)
                values
                  (:user_id, 'manual', 'manual', 'paper', :instrument_id, 'long',
                   '{}'::jsonb, 50000, 'approved', now() + interval '10 minutes')
                returning id
                """
            ),
            {"user_id": user_id, "instrument_id": instrument_id},
        )
    ).scalar_one()

    return {
        "user_id": UUID(str(user_id)),
        "instrument_id": UUID(str(instrument_id)),
        "card_id": UUID(str(card_id)),
    }


@pytest.fixture
async def world(conn: AsyncConnection, seed: dict[str, UUID]) -> dict[str, Any]:
    """Prices, a book, funding, FX and a live feed for the seeded market, and a trade service."""
    from pg_world import build_world  # on sys.path only once this file has run

    return await build_world(conn, seed)
