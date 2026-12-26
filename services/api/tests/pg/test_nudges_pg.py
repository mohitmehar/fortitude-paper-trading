"""The nudges' SQL against real Postgres, as ``fortitude_app`` under forced RLS (T12).

Seed rows are written as ``fortitude_system``, the way the engine writes a card,
its bracket, its fills and the position. Every read and write under test goes
through ``PgStore``, so the policies and grants are what is being tested: a
trader's history, tags, holds and preferences are his alone.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from fortitude_api.nudges import Draft, NudgeRules, detect
from fortitude_api.store_pg import PgStore
from fortitude_core.db import dispose_engines, get_engine

pytestmark = pytest.mark.db

T0 = datetime(2026, 11, 17, 4, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def pg34(pg: dict[str, str]) -> dict[str, str]:
    sync = pg["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync, autocommit=True) as conn:
        row = conn.execute("select to_regclass('public.nudge_preferences') is not null").fetchone()
    if row is None or not row[0]:
        pytest.skip("migration 0034 is not in this database")
    return pg


@pytest.fixture
async def store(pg34: dict[str, str]) -> AsyncIterator[PgStore]:
    yield PgStore(get_engine(pg34["app"]), get_engine(pg34["admin"]))
    await dispose_engines()


@pytest.fixture
def seed(pg34: dict[str, str]) -> Iterator[psycopg.Connection[Any]]:
    sync = pg34["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync) as conn:
        conn.execute("set role fortitude_system")
        yield conn
        conn.commit()


def one(conn: psycopg.Connection[Any], sql: str, *args: Any) -> Any:
    row = conn.execute(sql, args).fetchone()
    return None if row is None else row[0]


def make_user(conn: psycopg.Connection[Any]) -> UUID:
    return one(  # type: ignore[no-any-return]
        conn,
        "insert into users (display_name, email, role) values ('T', %s, 'user') returning id",
        f"nudge-{uuid4().hex[:10]}@example.com",
    )


def make_instrument(conn: psycopg.Connection[Any]) -> tuple[UUID, str]:
    n = uuid4().int % 900_000
    symbol = f"N34-{n}"
    iid = one(
        conn,
        """insert into instruments (env, symbol, product_id, display_name, contract_value,
             quoting_asset, settling_asset, tick_size, max_leverage_venue,
             market_hours_profile, listed)
           values ('testnet', %s, %s, 'Gold', 0.01, 'USD', 'USD', 0.1, 20, 'always', false)
           returning id""",
        symbol,
        300_000 + n,
    )
    return iid, symbol


def make_trade(
    conn: psycopg.Connection[Any],
    uid: UUID,
    iid: UUID,
    *,
    opened: datetime,
    closed: datetime | None,
    realised: int = 0,
    exit_reason: str | None = None,
    max_loss: int = 50_000,
) -> tuple[UUID, UUID]:
    """A card, its entry with a fill, the bracket and the position. Returns (card, position)."""
    card = one(
        conn,
        """insert into trade_cards (user_id, source_kind, owner_kind, env, instrument_id, side,
             body, max_loss_paise, status, expires_at)
           values (%s, 'manual', 'manual', 'paper', %s, 'long', '{}', %s, 'sent', %s)
           returning id""",
        uid,
        iid,
        max_loss,
        opened + timedelta(minutes=10),
    )
    entry = one(
        conn,
        """insert into orders (user_id, trade_card_id, role, client_order_id, instrument_id,
             side, order_type, size_contracts, filled_contracts, leverage, env, state)
           values (%s, %s, 'entry', %s, %s, 'long', 'market', 10, 10, 2, 'paper', 'protected')
           returning id""",
        uid,
        card,
        f"FT-N34-{uuid4().hex[:8]}",
        iid,
    )
    conn.execute(
        """insert into fills (user_id, order_id, venue_fill_id, price, size_contracts, fee_paise,
             liquidity, ts, fx_rate) values (%s, %s, %s, 2000, 10, 0, 'taker', %s, 84)""",
        (uid, entry, f"f-{uuid4().hex[:10]}", opened),
    )
    bracket = one(
        conn,
        "insert into brackets (user_id, entry_order_id, stop_qty) values (%s, %s, 10) returning id",
        uid,
        entry,
    )
    position = one(
        conn,
        """insert into positions (user_id, instrument_id, env, owner_kind, size_contracts,
             avg_entry, protecting_bracket_id, realised_paise, fees_paise, opened_at, closed_at,
             exit_reason, peak_contracts, unrealised_paise)
           values (%s, %s, 'paper', 'manual', %s, 2000, %s, %s, 1000, %s, %s, %s, 10, %s)
           returning id""",
        uid,
        iid,
        0 if closed is not None else 10,
        bracket,
        realised,
        opened,
        closed,
        exit_reason,
        0 if closed is not None else -4_000,
    )
    return card, position


async def test_history_tags_and_holds_are_his_and_read_through_the_policies(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid, other = make_user(seed), make_user(seed)
    iid, symbol = make_instrument(seed)
    _, stopped = make_trade(
        seed,
        uid,
        iid,
        opened=T0 - timedelta(hours=2),
        closed=T0 - timedelta(minutes=40),
        realised=-49_000,
        exit_reason="stop",
    )
    card, open_pos = make_trade(seed, uid, iid, opened=T0 - timedelta(minutes=5), closed=None)
    make_trade(seed, other, iid, opened=T0 - timedelta(hours=1), closed=None)
    seed.commit()

    async with store.user(uid) as tx:
        history = await tx.nudge_history(T0 - timedelta(days=90))
        assert [t.position_id for t in history] == [stopped, open_pos]
        done = history[0]
        # Net of the Rs 10 fee; the risk is the card's; the margin is
        # 2000 x 10 x 0.01 x 84 / 2 = Rs 8,400.
        assert (done.result_paise, done.risk_paise, done.exit_reason) == (-50_000, 50_000, "stop")
        assert done.margin_paise == 840_000 and history[1].unrealised_paise == -4_000

        # The detectors read it as a revenge trade and an add to a losing one.
        draft = Draft(symbol, "long", 50_000)
        found = {m.pattern for m in detect(draft, history, T0, NudgeRules())}
        assert {"revenge_trade", "averaging_down"} <= found

        brief = await tx.card_brief(card)
        assert brief is not None and (brief.symbol, brief.max_loss_paise) == (symbol, 50_000)
        assert await tx.tag_open_position(iid, ["revenge_trade", "averaging_down"], T0) == 2
        assert await tx.tag_open_position(iid, ["revenge_trade"], T0) == 0  # one tag a kind
        assert await tx.tag_open_position_by_symbol(symbol, ["widening_the_stop"], T0) == 1
        tags = await tx.nudge_tags()
        assert tags["revenge_trade"] == frozenset({open_pos})

        await tx.record_nudge_choice(
            card_id=card,
            pattern="revenge_trade",
            action="wait_30",
            wording_source="fixed",
            cost=[{"text": "1 of 5 won"}, {"paise": "-2000"}],
            now=T0,
        )
        assert await tx.nudge_hold_since(card, T0 - timedelta(minutes=30)) == T0
        assert await tx.nudge_hold_since(card, T0) is None

        await tx.set_nudge_fewer("late_night", True, T0)
        await tx.set_nudge_fewer("late_night", False, T0 + timedelta(minutes=1))
        await tx.set_nudge_fewer("overtrading", True, T0)
        assert await tx.nudge_fewer() == frozenset({"overtrading"})

    stored = one(seed, "select cost_json from nudge_events where card_id = %s", card)
    assert stored == [{"text": "1 of 5 won"}, {"paise": "-2000"}]

    async with store.user(other) as tx:
        # His card, his history, his tags and his preferences are not visible.
        assert await tx.card_brief(card) is None
        assert [t.symbol for t in await tx.nudge_history(T0 - timedelta(days=90))] == [symbol]
        assert await tx.nudge_tags() == {}
        assert await tx.nudge_fewer() == frozenset()
        assert await tx.nudge_hold_since(card, T0 - timedelta(hours=1)) is None
        # And he cannot tag a position he does not own: the select sees none of them.
        assert await tx.tag_open_position_by_symbol(symbol, ["late_night"], T0) == 1
    assert one(seed, "select count(*) from trade_pattern_tags where user_id = %s", other) == 1
    assert (
        one(
            seed,
            "select count(*) from trade_pattern_tags t join positions p on p.id = t.position_id"
            " where t.user_id = %s and p.user_id <> %s",
            other,
            other,
        )
        == 0
    )


async def test_the_clear_resets_tags_and_nothing_can_delete_a_preference_or_a_choice(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid = make_user(seed)
    iid, _ = make_instrument(seed)
    card, _ = make_trade(seed, uid, iid, opened=T0, closed=None)
    seed.commit()
    async with store.user(uid) as tx:
        await tx.tag_open_position(iid, ["late_night"], T0)
        await tx.set_nudge_fewer("late_night", True, T0)
        await tx.record_nudge_choice(
            card_id=card,
            pattern="late_night",
            action="cancel",
            wording_source="fixed",
            cost=[],
            now=T0,
        )
        assert dict(await tx.clear_habit_profile(T0)) == {"late_night": 1}
        assert await tx.nudge_tags() == {}
    for statement in (
        "delete from nudge_preferences where user_id = :u",
        "delete from nudge_events where user_id = :u",
        "update nudge_events set action = 'go_ahead' where user_id = :u",
    ):
        with pytest.raises(DBAPIError):
            async with store.user(uid) as tx:
                await tx.conn.execute(text(statement), {"u": uid})
