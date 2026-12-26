"""The curated calendar against real Postgres, as the real runtime roles (0034).

Writes go through ``PgStore.admin`` as ``fortitude_admin``, the trader's read
through ``PgStore.user`` as ``fortitude_app``, so the grants and the forced
policies are what is under test: a trader cannot write, a removed event is gone
for everyone but the curator, and each write leaves its audit row.
"""

from __future__ import annotations

import random
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from fortitude_api import curated_calendar
from fortitude_api.store_calendar import EventFields
from fortitude_api.store_pg import PgStore
from fortitude_core.db import as_user, dispose_engines, get_engine

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def pg34(pg: dict[str, str]) -> dict[str, str]:
    sync = pg["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync, autocommit=True) as conn:
        row = conn.execute(
            "select exists (select 1 from information_schema.columns "
            "where table_name = 'calendar_events' and column_name = 'removed_at')"
        ).fetchone()
    if row is None or not row[0]:
        pytest.skip("migration 0034 is not in this database")
    return pg


@pytest.fixture
async def store(pg34: dict[str, str]) -> AsyncIterator[PgStore]:
    yield PgStore(get_engine(pg34["app"]), get_engine(pg34["admin"]))
    await dispose_engines()


@pytest.fixture
def system(pg34: dict[str, str]) -> Iterator[psycopg.Connection[Any]]:
    sync = pg34["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync) as conn:
        conn.execute("set role fortitude_system")
        yield conn
        conn.commit()


def make_user(conn: psycopg.Connection[Any], role: str) -> UUID:
    row = conn.execute(
        "insert into users (display_name, email, role) values ('T', %s, %s) returning id",
        (f"cal-{uuid4().hex[:10]}@example.com", role),
    ).fetchone()
    assert row is not None
    conn.commit()
    return UUID(str(row[0]))


def window() -> datetime:
    """A minute of its own, years out, so a shared database cannot collide."""
    return datetime(2040, 1, 1, tzinfo=UTC) + timedelta(minutes=random.randrange(10_000_000))


def fields(at: datetime, **kw: Any) -> EventFields:
    base: dict[str, Any] = {
        "kind": "CLAIMS",
        "title": "US weekly jobless claims",
        "instruments": ["XAUTUSD", "SPYBUSD"],
        "starts_at": at,
        "importance": "low",
        "source_url": "https://www.dol.gov/ui/data.pdf",
        "source_note": "DOL weekly claims, 8:30 a.m. ET Thursdays",
    }
    return curated_calendar.fields_from({**base, **kw})


async def test_the_curator_writes_and_the_trader_reads_it(
    store: PgStore, system: psycopg.Connection[Any]
) -> None:
    admin, trader = make_user(system, "admin"), make_user(system, "user")
    at = window()
    async with store.admin(admin, "Added a calendar event") as tx:
        row = await curated_calendar.add_event(tx, admin, fields(at), at - timedelta(days=1))
    assert row.created_by == admin and row.source_note is not None

    async with store.user(trader) as utx:
        answer = await curated_calendar.read_calendar(
            utx, at - timedelta(hours=1), start=None, end=None, instrument="SPYBUSD"
        )
        assert await utx.nyse_holidays()  # 0014 seeds NYSE holidays; the app can read them
    assert [e["id"] for e in answer["events"]] == [str(row.id)]
    assert answer["events"][0]["kind"] == "CLAIMS"
    assert answer["events"][0]["starts_at"] == at.isoformat()
    assert answer["us_market"]["open"] in (True, False)

    audit = system.execute(
        "select action, actor_kind from audit_events "
        "where subject_kind = 'calendar_event' and subject_id = %s",
        (str(row.id),),
    ).fetchall()
    assert audit == [("calendar_event.added", "admin")]


async def test_a_removed_event_is_gone_for_the_trader_and_the_system(
    store: PgStore, system: psycopg.Connection[Any]
) -> None:
    admin, trader = make_user(system, "admin"), make_user(system, "user")
    at = window()
    async with store.admin(admin, "Added a calendar event") as tx:
        row = await curated_calendar.add_event(tx, admin, fields(at), at)
    async with store.admin(admin, "Changed a calendar event") as tx:
        changed = await curated_calendar.change_event(
            tx, admin, row.id, fields(at, importance="medium"), at
        )
    assert changed.importance == "medium"
    async with store.admin(admin, "Removed a calendar event") as tx:
        await curated_calendar.remove_event(tx, admin, row.id, at)

    lo, hi = at - timedelta(minutes=1), at + timedelta(minutes=1)
    async with store.user(trader) as utx:
        assert await utx.list_calendar(lo, hi, None, include_removed=True) == []
    seen = system.execute("select count(*) from calendar_events where id = %s", (row.id,))
    assert seen.fetchone() == (0,)
    async with store.admin(admin, "Reviewed the event calendar") as tx:
        rows = await tx.list_calendar(lo, hi, None, include_removed=True)
    assert [r.id for r in rows] == [row.id] and rows[0].removed_at is not None

    actions = system.execute(
        "select action from audit_events where subject_kind = 'calendar_event' "
        "and subject_id = %s order by id",
        (str(row.id),),
    ).fetchall()
    assert [a for (a,) in actions] == [
        "calendar_event.added",
        "calendar_event.changed",
        "calendar_event.removed",
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "insert into calendar_events (ts, kind, title) values (now(), 'CPI', 'forged')",
        "update calendar_events set title = 'forged'",
        "delete from calendar_events",
    ],
)
async def test_a_trader_cannot_write_the_calendar(
    pg34: dict[str, str], system: psycopg.Connection[Any], sql: str
) -> None:
    trader = make_user(system, "user")
    engine = get_engine(pg34["app"])
    try:
        with pytest.raises(DBAPIError, match="permission denied"):
            async with as_user(engine, trader) as conn:
                await conn.execute(text(sql))
    finally:
        await dispose_engines()


async def test_the_curator_cannot_hard_delete(
    store: PgStore, system: psycopg.Connection[Any]
) -> None:
    admin = make_user(system, "admin")
    with pytest.raises(DBAPIError, match="permission denied"):
        async with store.admin(admin, "Tried to delete") as tx:
            await tx.conn.execute(text("delete from calendar_events"))  # type: ignore[attr-defined]
