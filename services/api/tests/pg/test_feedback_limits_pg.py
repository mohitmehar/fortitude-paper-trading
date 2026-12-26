"""Feedback (0036) and the tighten write, against real Postgres as the real roles.

Every write and read under test goes through ``PgStore``: ``fortitude_app``
under forced RLS for the trader, ``fortitude_admin`` for the team. Seed rows are
written as ``fortitude_system``. Nothing here applies DDL.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from fortitude_api.store_pg import PgStore
from fortitude_api.store_trader import RiskLimitRow
from fortitude_core.db import dispose_engines, get_engine

pytestmark = pytest.mark.db

T0 = datetime(2026, 11, 19, 4, 0, tzinfo=UTC)


@pytest.fixture
async def store(pg: dict[str, str]) -> AsyncIterator[PgStore]:
    yield PgStore(get_engine(pg["app"]), get_engine(pg["admin"]))
    await dispose_engines()


@pytest.fixture
def seed(pg: dict[str, str]) -> Iterator[psycopg.Connection[Any]]:
    sync = pg["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync) as conn:
        conn.execute("set role fortitude_system")
        yield conn
        conn.commit()


def make_user(conn: psycopg.Connection[Any], role: str = "user") -> UUID:
    row = conn.execute(
        "insert into users (display_name, email, role) values ('T', %s, %s) returning id",
        (f"fb-{uuid4().hex[:10]}@example.com", role),
    ).fetchone()
    assert row is not None
    conn.commit()
    return UUID(str(row[0]))


async def test_a_note_is_his_alone_and_the_team_can_only_read(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    him, other, admin = make_user(seed), make_user(seed), make_user(seed, "admin")
    async with store.user(him) as tx:
        row = await tx.insert_feedback(
            message="The stop line moved",
            screen="positions",
            path="/positions",
            contact_ok=True,
            now=T0,
        )
        await tx.insert_feedback(
            message="no contact",
            screen=None,
            path=None,
            contact_ok=False,
            now=T0 + timedelta(seconds=1),
        )
        assert await tx.feedback_since(T0) == 2
    async with store.user(other) as tx:
        assert await tx.feedback_since(T0 - timedelta(days=1)) == 0

    async with store.admin(admin, "Read traders' feedback") as atx:
        rows = [r for r in await atx.list_feedback(limit=100, offset=0) if r.user_id == him]
        assert [r.message for r in rows] == ["no contact", "The stop line moved"]
        assert rows[0].email is None and rows[1].email is not None
        assert await atx.count_feedback() >= 2

    # Read-only for the team, and nobody deletes a note.
    with pytest.raises(DBAPIError):
        async with store.admin(admin, "Tried to change a note") as atx:
            await atx.conn.execute(  # type: ignore[attr-defined]
                text("update feedback set \"text\" = 'x' where id = :i"), {"i": row.id}
            )
    with pytest.raises(DBAPIError):
        async with store.user(him) as tx:
            await tx.conn.execute(  # type: ignore[attr-defined]
                text("delete from feedback where id = :i"), {"i": row.id}
            )


async def test_the_database_bounds_a_note_too(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    him = make_user(seed)
    with pytest.raises(DBAPIError):
        async with store.user(him) as tx:
            await tx.insert_feedback(
                message="x" * 2001, screen=None, path=None, contact_ok=False, now=T0
            )
    with pytest.raises(DBAPIError):
        async with store.user(him) as tx:
            await tx.insert_feedback(
                message="hi", screen=None, path="https://x.example", contact_ok=False, now=T0
            )


STANDARD = RiskLimitRow("account", 2_500_000, 200, 500, 1500, 800, Decimal(5), 3, 5, 30, 2, None)


async def test_the_app_role_writes_his_versions_and_only_his(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    him, other = make_user(seed), make_user(seed)
    async with store.user(him) as tx:
        await tx.lock_account_limits()
        assert (
            await tx.insert_account_limits(replace(STANDARD, per_trade_loss_bps=120), now=T0) == 1
        )
        assert (
            await tx.insert_account_limits(replace(STANDARD, per_trade_loss_bps=100), now=T0) == 2
        )
        newest = await tx.account_limits()
        assert newest is not None and newest.per_trade_loss_bps == 100
        assert newest.signed_at == T0
    async with store.user(other) as tx:
        assert await tx.account_limits() is None

    # A looser row than the standard is refused by the database as well (0010).
    with pytest.raises(DBAPIError):
        async with store.user(him) as tx:
            await tx.insert_account_limits(replace(STANDARD, per_trade_loss_bps=300), now=T0)
