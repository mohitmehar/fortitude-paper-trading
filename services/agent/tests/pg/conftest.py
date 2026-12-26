"""Fixtures for the agent tests that need a real, migrated Postgres.

Run with ``make test-db``. The code under test connects as the **real**
``fortitude_agent`` login, so the grants, the forced row-level security and the
restrictive policies are all in play. That is the point: the in-memory stores
cannot tell you that a statement is refused.

Passwords are the dev ones from ``db/init/00_roles.sql``.

**This fixture skips when the schema is missing and never applies DDL.** It
checks the catalogue for what migration 0028 gives the agent
(``store.capabilities.missing``) and skips with the list. A test suite may not
change the schema it is being run against; ``services/api/tests/pg/conftest.py``
learned that the hard way.

**What it does write.** Rows, never schema. Seeding needs to create a user, an
agent and a mandate, which the agent role cannot do, so it logs in as
``fortitude_migrator`` and switches to ``fortitude_system`` for the inserts (the
migrator is forced-RLS-bound like everyone, and the system role is the one the
policies let write across users). The rows are committed, because the code under
test uses separate connections, and they are tagged with a random suffix so runs
do not collide. Reference rows it adds (calendar, headlines, wallet figure, a
price) are removed again at the end; users, agents and cards cannot be deleted by
any role and stay, as they do after the api's pg tests.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from fortitude_agent.store.capabilities import missing
from fortitude_agent.store.db import AgentDb
from fortitude_core.config import read_dotenv
from fortitude_core.db import use_selector_event_loop

use_selector_event_loop()

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_pg_support import Trader, Urls  # noqa: E402

PASSWORDS = {
    "fortitude_migrator": "dev_migrator_pw",
    "fortitude_agent": "dev_agent_pw",
    "fortitude_system": "dev_system_pw",
}


def _url(base: str, role: str) -> str:
    parts = urlsplit(base.replace("postgresql+psycopg://", "postgresql://"))
    host = parts.hostname or "localhost"
    port = f":{parts.port}" if parts.port else ""
    return f"postgresql://{role}:{PASSWORDS[role]}@{host}{port}{parts.path}"


@pytest.fixture(scope="session")
def urls() -> Urls:
    # A git worktree has no .env of its own: look up the tree for the main checkout's.
    dotenv = next(
        (d / ".env" for d in (REPO, *REPO.parents) if (d / ".env").is_file()), REPO / ".env"
    )
    env = {**read_dotenv(dotenv), **os.environ}
    base = env.get("TEST_DATABASE_URL") or env.get("DATABASE_URL_MIGRATOR")
    if not base:
        pytest.skip("no database: set TEST_DATABASE_URL (see make test-db)")
    found = Urls(
        _url(base, "fortitude_agent"),
        _url(base, "fortitude_system"),
        _url(base, "fortitude_migrator"),
    )
    try:
        psycopg.connect(found.agent, connect_timeout=5).close()
    except psycopg.OperationalError:
        pytest.skip("the test database is not reachable as fortitude_agent")
    return found


@pytest.fixture(scope="session")
def agent_db(urls: Urls) -> AgentDb:
    db = AgentDb(urls.agent)
    absent = missing(db)
    if absent:
        pytest.skip(
            f"the agent schema is not in this database yet (missing: {', '.join(absent)}). "
            "Migration 0028 provides it; run `make migrate`. This suite never applies DDL."
        )
    return db


@pytest.fixture(scope="session")
def system_db(urls: Urls) -> AgentDb:
    return AgentDb(urls.system)


def _seed(urls: Urls) -> Trader:
    tag = uuid4().hex[:10]
    symbol = f"TST{tag.upper()}"
    user, other = str(uuid4()), str(uuid4())
    agent, stopped, mandate = str(uuid4()), str(uuid4()), str(uuid4())
    event = str(uuid4())
    body = {
        "schema_name": "mandate.v1",
        "instruments": ["XAUTUSD", "SLVONUSD"],
        "event_types": ["FOMC", "CPI"],
        "budget_paise": 4_000_000,
        "max_leverage": "5",
    }
    now = datetime.now(UTC)
    with psycopg.connect(urls.migrator, row_factory=dict_row) as conn, conn.transaction():
        conn.execute("set local role fortitude_system")
        for uid in (user, other):
            conn.execute(
                "insert into users (id, email, display_name, role, status) "
                "values (%s, %s, 'Test Trader', 'user', 'active')",
                (uid, f"{uid}@fortitude.test"),
            )
        conn.execute(
            """
            insert into instruments
              (env, symbol, product_id, display_name, contract_value, quoting_asset,
               settling_asset, tick_size, max_leverage_venue, market_hours_profile, listed,
               initial_margin_fraction, maintenance_margin_fraction)
            values ('testnet', %s, %s, 'Test gold', 0.01, 'USD', 'USD', 0.1, 20, 'always',
                    true, 0.02, 0.01)
            """,
            (symbol, 800_000 + int(tag[:5], 16) % 100_000),
        )
        conn.execute(
            "insert into prices_latest (instrument_id, mark, last, ts) "
            "select id, 4000, 4000, now() from instruments where symbol = %s",
            (symbol,),
        )
        have_fx = conn.execute("select 1 from fx_rates where pair = 'USDINR' limit 1").fetchone()
        if not have_fx:
            conn.execute(
                "insert into fx_rates (pair, ts, rate, source) "
                "values ('USDINR', '2000-01-01', 88, 'reference_daily')"
            )
        conn.execute(
            "insert into agents (id, user_id, status, event_types, instruments) "
            "values (%s, %s, 'paper', '{FOMC}', %s)",
            (agent, user, [symbol]),
        )
        conn.execute(
            "insert into agents (id, user_id, status) values (%s, %s, 'stopped')",
            (stopped, user),
        )
        conn.execute(
            "insert into mandates (id, user_id, agent_id, version, body, status, signed_at, "
            "signed_via, expires_at) values (%s, %s, %s, 1, %s::jsonb, 'signed', now(), "
            "'app_tap', %s)",
            (mandate, user, agent, json.dumps(body), now + timedelta(days=14)),
        )
        conn.execute("update agents set current_mandate_id = %s where id = %s", (mandate, agent))
        conn.execute(
            "insert into calendar_events (id, ts, kind, instruments, title, result) "
            "values (%s, %s, 'FOMC', %s, %s, 'held rates')",
            (event, now + timedelta(days=3650), [symbol], f"Test FOMC {tag}"),
        )
        conn.execute(
            "insert into news_items (ts, source, url, title, instruments, domain, screen_status) "
            "values (now(), 'wire', %s, %s, %s, 'example.test', 'clean')",
            (f"https://example.test/{tag}", f"Headline {tag}", [symbol]),
        )
        # H2: a quarantined row (empty title) must be unreadable to the agent role.
        conn.execute(
            "insert into news_items (ts, source, url, title, instruments, domain, screen_status) "
            "values (now(), 'wire', %s, '', %s, 'example.test', 'quarantined')",
            (f"https://example.test/{tag}-q", [symbol]),
        )
        conn.execute(
            "insert into positions (user_id, instrument_id, env, owner_kind, owner_id, "
            "size_contracts, avg_entry) select %s, id, 'paper', 'agent', %s, 2, 4000 "
            "from instruments where symbol = %s",
            (user, agent, symbol),
        )
        conn.execute(
            "insert into wallet_signals (source, kind, figure, unit, observed_at) "
            "values ('test', %s, 12, 'transfers', now())",
            (f"test_{tag}",),
        )
    return Trader(user, other, agent, stopped, mandate, symbol, event)


@pytest.fixture(scope="session")
def trader(urls: Urls, agent_db: AgentDb) -> Iterator[Trader]:
    seeded = _seed(urls)
    yield seeded
    with psycopg.connect(urls.migrator) as conn, conn.transaction():
        conn.execute("set local role fortitude_system")
        conn.execute("delete from calendar_events where id = %s", (seeded.event_id,))
        conn.execute(
            "delete from news_items where url = any(%s)",
            (
                [
                    f"https://example.test/{seeded.symbol[3:].lower()}",
                    f"https://example.test/{seeded.symbol[3:].lower()}-q",
                ],
            ),
        )
        conn.execute("delete from wallet_signals where source = 'test'")
        conn.execute(
            "delete from prices_latest where instrument_id in "
            "(select id from instruments where symbol = %s)",
            (seeded.symbol,),
        )


@pytest.fixture
def clock() -> object:
    from fortitude_agent.fakes import FixedClock

    return FixedClock(datetime.now(UTC))


@pytest.fixture
def fresh_trader(urls: Urls, agent_db: AgentDb) -> Iterator[Trader]:
    """A user nothing else has touched (the shared one is paused by the cost-cap test), with
    the two instruments his mandate names present and priced, so a whole run can go through.
    Instruments and prices this adds are removed again; users and agents cannot be."""
    added: list[str] = []
    with psycopg.connect(urls.migrator, row_factory=dict_row) as conn, conn.transaction():
        conn.execute("set local role fortitude_system")
        for n, sym in enumerate(("XAUTUSD", "SLVONUSD")):
            if conn.execute("select 1 from instruments where symbol = %s", (sym,)).fetchone():
                continue
            added.append(sym)
            conn.execute(
                "insert into instruments (env, symbol, product_id, display_name, contract_value, "
                "quoting_asset, settling_asset, tick_size, max_leverage_venue, "
                "market_hours_profile, listed, initial_margin_fraction, "
                "maintenance_margin_fraction) values ('testnet', %s, %s, %s, 0.01, 'USD', "
                "'USD', 0.1, 20, 'always', true, 0.02, 0.01)",
                (sym, 900_000 + n + uuid4().int % 50_000, f"Test {sym}"),
            )
            conn.execute(
                "insert into prices_latest (instrument_id, mark, last, ts) "
                "select id, 4000, 4000, now() from instruments where symbol = %s",
                (sym,),
            )
    yield _seed(urls)
    if added:
        with psycopg.connect(urls.migrator) as conn, conn.transaction():
            conn.execute("set local role fortitude_system")
            for sym in added:
                conn.execute(
                    "delete from prices_latest where instrument_id in "
                    "(select id from instruments where symbol = %s)",
                    (sym,),
                )
                conn.execute("delete from instruments where symbol = %s", (sym,))
