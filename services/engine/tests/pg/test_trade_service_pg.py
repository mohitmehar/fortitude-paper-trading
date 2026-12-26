"""The trade service over real Postgres: card, order, positions, candles, odds.

Everything runs inside one rolled-back ``fortitude_system`` transaction (see
``conftest.py``): no row is left behind and no DDL is applied. The reference
rows the feed reads (price, book, funding, FX, heartbeat, candles) are seeded
here, for the seeded instrument only.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any
from uuid import UUID

import pytest
from pg_world import OneConn, card, move_price, restarted, run
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.venues.base import OrderBook, OrderBookLevel, VenueUnavailable
from fortitude_engine.risk.stoprisk import loss_at_stop_paise
from fortitude_engine.testing import START, FakeClock, spec_for
from fortitude_engine.trading.models import ResetBlocked, TradeRefusal
from fortitude_engine.trading.service import TradeHost, TradeService

pytestmark = pytest.mark.db
D = Decimal


async def test_a_card_is_built_sized_and_logged(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    assert c.allowed, c.block_message
    assert c.figures.contracts > 0 and c.card_id is not None
    row = (await run(conn, "select status from trade_cards where id = :c", c=c.card_id))[0]
    assert row.status == "awaiting_approval"
    rows = await run(conn, "select phase from risk_checks where trade_card_id = :c", c=c.card_id)
    assert [r.phase for r in rows] == ["card_build"]
    assert not await run(conn, "select 1 from orders where user_id = :u", u=world["user"])


async def test_a_card_never_creates_an_order(conn: AsyncConnection, world: dict[str, Any]) -> None:
    await card(world)
    await card(world, side="short", stop=D("2010"))
    assert not await run(conn, "select 1 from orders where user_id = :u", u=world["user"])


async def test_leverage_chosen_by_code_when_only_risk_is_given(world: dict[str, Any]) -> None:
    c = await card(world, leverage=None)
    assert c.leverage_chosen_by_code and c.allowed
    assert 1 <= c.figures.leverage <= 5


async def test_a_stale_price_blocks_and_the_block_is_logged(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await run(
        conn,
        "update prices_latest set ts = :t where instrument_id = :i",
        t=START - timedelta(seconds=31),
        i=world["instr"],
    )
    c = await card(world)
    assert not c.allowed and "STALE_PRICE" in c.block_codes
    row = (await run(conn, "select status from trade_cards where id = :c", c=c.card_id))[0]
    assert row.status == "rejected"


async def test_a_down_feed_means_unknown_and_blocks(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await run(
        conn,
        "update service_heartbeats set detail = cast(:d as jsonb) where service = :s",
        d=json.dumps({"state": "down"}),
        s=f"feed:{world['symbol']}",
    )
    c = await card(world)
    assert not c.allowed and "FEED_UNKNOWN" in c.block_codes


async def test_a_three_x_trade_writes_its_audit_rows(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    # RECONCILE 1c: 1/3 is 38 digits and the audit writer refuses 32-character runs.
    c = await card(world, leverage=3, risk_paise=5_000)
    assert c.card_id is not None
    rows = await run(
        conn, "select count(*) as n from audit_events where subject_id = :c", c=str(c.card_id)
    )
    assert rows[0].n >= 2


async def test_placing_an_order_runs_the_whole_engine_path(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    placed = await world["svc"].place_order(world["user"], c.card_id)
    assert placed.placed, placed.block_message
    assert placed.stop_order_id is not None  # no entry without a stop (rule 2)
    rows = await run(conn, "select role from orders where user_id = :u", u=world["user"])
    assert {"entry", "stop"} <= {r.role for r in rows}
    rows = await run(conn, "select phase from risk_checks where trade_card_id = :c", c=c.card_id)
    phases = [r.phase for r in rows]
    assert phases.count("pre_send") == 1 and "card_build" in phases  # risk ran at both
    row = (await run(conn, "select status from trade_cards where id = :c", c=c.card_id))[0]
    assert row.status == "sent"
    assert await run(
        conn, "select 1 from paper_ledger where user_id = :u and kind = 'deposit'", u=world["user"]
    )
    pos = await world["svc"].positions(world["user"])
    assert len(pos) == 1 and pos[0].protected and pos[0].stop_price == D("1990")
    orders = await world["svc"].orders(world["user"], 50)
    assert {o.role for o in orders} >= {"entry", "stop"}


async def test_a_card_cannot_be_placed_twice(world: dict[str, Any]) -> None:
    c = await card(world)
    await world["svc"].place_order(world["user"], c.card_id)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].place_order(world["user"], c.card_id)
    assert err.value.status == 409


async def test_an_expired_card_is_refused(world: dict[str, Any]) -> None:
    c = await card(world)
    world["clock"].advance(minutes=11)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].place_order(world["user"], c.card_id)
    assert err.value.code == "CARD_EXPIRED"


async def test_pre_send_runs_on_fresh_figures_and_can_block(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    await run(
        conn,
        "update prices_latest set ts = :t where instrument_id = :i",
        t=START - timedelta(seconds=40),
        i=world["instr"],
    )
    placed = await world["svc"].place_order(world["user"], c.card_id)
    assert not placed.placed
    assert not await run(
        conn, "select 1 from orders where user_id = :u and state = 'sent'", u=world["user"]
    )


async def test_another_users_card_is_not_found(world: dict[str, Any]) -> None:
    c = await card(world)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].place_order(UUID(int=7), c.card_id)
    assert err.value.status == 404


async def test_a_restart_brings_the_position_and_its_stop_back(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The one with real consequences: a stop the engine forgot never fires."""
    c = await card(world)
    placed = await world["svc"].place_order(world["user"], c.card_id)
    assert placed.placed and placed.stop_order_id is not None

    after = restarted(world, conn)
    # The restored position locks its margin again, so a second entry is judged on
    # the real free money (the ordinary answer), not refused as "catching up".
    c2 = await after.build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    assert not c2.allowed and "INSUFFICIENT_FREE_MARGIN" in c2.block_codes
    # (building the card is what loads the session; the position it holds is the proof)
    session = after.host.sessions[world["user"]]
    held = await session.venue.positions()
    assert len(held) == 1 and held[0].size_contracts > 0
    stop = await session.venue.get_order_by_client_id(placed.stop_order_id)
    assert stop is not None and stop.is_open and stop.stop_price == D("1990")
    assert session.engine.brackets  # protection is tracked again, not just remembered

    # And it fires, from the restarted process, with nobody asking.
    world["clock"].advance(seconds=5)
    await move_price(conn, world, "1985")
    assert await after.poll_sessions() == 1
    rows = await run(
        conn,
        "select closed_at, exit_reason, realised_paise, fees_paise from positions "
        "where user_id = :u",
        u=world["user"],
    )
    assert rows[0].closed_at is not None and rows[0].exit_reason == "stop"
    assert rows[0].realised_paise < 0 and rows[0].fees_paise > 0
    fills = await run(conn, "select venue_fill_id from fills where user_id = :u", u=world["user"])
    assert len({f.venue_fill_id for f in fills}) == len(fills) == 2  # entry and stop, distinct ids
    assert await after.poll_sessions() == 0


async def test_a_stop_that_was_crossed_while_the_engine_was_down_fires_on_the_gap(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    await world["svc"].place_order(world["user"], c.card_id)
    world["clock"].advance(minutes=20)  # the engine is down for twenty minutes
    await move_price(conn, world, "1980")

    after = restarted(world, conn)
    assert await after.poll_sessions() == 1  # the first thing a fresh process does
    row = (
        await run(
            conn, "select closed_at, exit_reason from positions where user_id = :u", u=world["user"]
        )
    )[0]
    assert row.closed_at is not None and row.exit_reason == "stop"


async def test_two_processes_never_fire_the_same_stop_twice(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The api polls too, with its own in-memory venue. The database decides who is current."""
    c = await card(world)
    await world["svc"].place_order(world["user"], c.card_id)
    other = restarted(world, conn)
    assert await other.poll_sessions() == 1  # builds its own session

    world["clock"].advance(seconds=5)
    await move_price(conn, world, "1985")
    assert await other.poll_sessions() == 1  # this one fires the stop
    await world["svc"].poll_sessions()  # the old copy notices it is stale and rebuilds
    assert not await world["svc"].host.sessions[world["user"]].venue.positions()
    fills = await run(conn, "select 1 from fills where user_id = :u", u=world["user"])
    assert len(fills) == 2  # one entry fill and one stop fill, not two stops
    ledger = await run(
        conn,
        "select count(*) as n from paper_ledger where user_id = :u and kind = 'pnl'",
        u=world["user"],
    )
    assert ledger[0].n == 1


async def test_the_reconciler_leaves_a_healthy_position_alone_and_a_finished_one_closed(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """O4's beat, run for real: no drift on a protected position, and no false alarm
    once the stop has done its job (a fired stop is a closed bracket, not a missing one)."""
    c = await card(world)
    await world["svc"].place_order(world["user"], c.card_id)
    world["clock"].advance(seconds=3)
    assert await world["svc"].reconcile_sessions() == 1
    live = world["svc"].host.sessions[world["user"]]
    assert live.reconciler is not None and live.reconciler.runs[-1].drifts == []
    assert [b.status for b in live.engine.brackets.values()] == ["stop_confirmed"]

    world["clock"].advance(seconds=5)
    await move_price(conn, world, "1985")
    assert await world["svc"].poll_sessions() == 1  # the stop fires
    rows = await run(conn, "select status from brackets where user_id = :u", u=world["user"])
    assert [r.status for r in rows] == ["closed"]  # recorded when it happened, not "stop_missing"
    states = await run(
        conn, "select role, state from orders where user_id = :u order by role", u=world["user"]
    )
    assert {r.role: r.state for r in states} == {
        "entry": "protected",
        "stop": "filled",
        "target": "cancelled",
    }
    assert await world["svc"].reconcile_sessions() == 0  # nothing left to reconcile
    orders = await run(conn, "select role from orders where user_id = :u", u=world["user"])
    assert sorted(o.role for o in orders) == ["entry", "stop", "target"]  # nothing was minted


async def test_delisting_a_market_does_not_silence_the_stop_on_it(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    await world["svc"].place_order(world["user"], c.card_id)
    await run(conn, "update instruments set listed = false where id = :i", i=world["instr"])
    world["clock"].advance(seconds=5)
    await move_price(conn, world, "1985")
    assert await restarted(world, conn).poll_sessions() == 1
    row = (
        await run(conn, "select exit_reason from positions where user_id = :u", u=world["user"])
    )[0]
    assert row.exit_reason == "stop"


async def test_stop_odds_with_no_candles_says_so_honestly(world: dict[str, Any]) -> None:
    r = await world["svc"].stop_odds(world["user"], world["symbol"], D("1"), 90)
    assert r.status == "not_enough_history" and r.days_found == 0
    assert r.hit_long is None and r.hit_short is None


async def seed_daily(
    conn: AsyncConnection, w: dict[str, Any], n: int, licence: str = "displayable"
) -> None:
    sid = (
        await run(
            conn,
            "insert into series (source, symbol, instrument_id, licence_tag) "
            "values ('delta', :s, :i, :l) returning id",
            s=w["symbol"],
            i=w["instr"],
            l=licence,
        )
    )[0].id
    for k in range(n):
        await run(
            conn,
            "insert into candles (series_id, resolution, ts, open, high, low, close) "
            "values (:s, '1d', :t, 100, 101, 99, 100)",
            s=sid,
            t=START - timedelta(days=k + 1),
        )


async def test_stop_odds_starts_working_the_moment_candles_land(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await seed_daily(conn, world, 90)
    r = await world["svc"].stop_odds(world["user"], world["symbol"], D("1"), 90)
    assert (r.status, r.days_found, r.hit_long, r.hit_short) == ("ok", 90, 90, 90)
    r = await world["svc"].stop_odds(world["user"], world["symbol"], D("1.5"), 90)
    assert (r.hit_long, r.hit_short) == (0, 0)
    short = await world["svc"].stop_odds(world["user"], world["symbol"], D("1"), 120)
    assert short.status == "not_enough_history" and short.days_found == 90


async def test_nothing_internal_ever_reaches_candles_or_odds(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await seed_daily(conn, world, 5, licence="internal")
    r = await world["svc"].candles(world["user"], world["symbol"], "1d", "1mo")
    assert r.status == "no_data" and r.candles == ()
    odds = await world["svc"].stop_odds(world["user"], world["symbol"], D("1"), 5)
    assert odds.days_found == 0


async def test_candles_are_returned_and_five_minute_bars_are_aggregated(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    sid = (
        await run(
            conn,
            "insert into series (source, symbol, instrument_id, licence_tag) "
            "values ('delta', :s, :i, 'displayable') returning id",
            s=world["symbol"],
            i=world["instr"],
        )
    )[0].id
    base = START.replace(minute=0) - timedelta(hours=1)
    for k in range(10):  # two full 5-minute buckets
        await run(
            conn,
            "insert into candles (series_id, resolution, ts, open, high, low, close, volume) "
            "values (:s, '1m', :t, :o, :h, :l, :c, 1)",
            s=sid,
            t=base + timedelta(minutes=k),
            o=100 + k,
            h=110 + k,
            l=90 + k,
            c=101 + k,
        )
    await run(
        conn,
        "insert into candles (series_id, resolution, ts, open, high, low, close, volume) "
        "values (:s, '1m', :t, 1, 2, 1, 1, 1)",
        s=sid,
        t=base + timedelta(minutes=10),  # a lone minute: an incomplete bucket
    )
    one = await world["svc"].candles(world["user"], world["symbol"], "1m", "1d")
    assert len(one.candles) == 11
    five = await world["svc"].candles(world["user"], world["symbol"], "5m", "1d")
    assert len(five.candles) == 2
    first = five.candles[0]
    assert (first.open, first.high, first.low, first.close, first.volume) == (100, 114, 90, 105, 5)


async def test_instruments_lists_the_seeded_market(world: dict[str, Any]) -> None:
    rows = await world["svc"].instruments(world["user"])
    mine = next(r for r in rows if r.symbol == world["symbol"])
    assert mine.market_open and mine.mark == D("2000.25") and mine.mark_age_seconds == 1
    assert mine.max_leverage <= 5


async def test_the_read_routes_work_under_the_real_app_role(pg: dict[str, str]) -> None:
    """Reads run as fortitude_app, which has fewer grants than the system role.

    Nothing is written or committed: this only proves that the queries behind
    instruments, candles, stop-odds and orders are all ones the app role may run.
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    from fortitude_core.db import as_system, as_user

    app = create_async_engine(pg["app"])
    system = create_async_engine(pg["system"])

    class RealRoles:
        def reader(self, user_id: UUID):  # type: ignore[no-untyped-def]
            return as_user(app, user_id)

        def writer(self):  # type: ignore[no-untyped-def]
            return as_system(system)

    svc = TradeService(RealRoles(), env="testnet", clock=FakeClock(), host=TradeHost())
    nobody = UUID(int=99)
    try:
        assert isinstance(await svc.instruments(nobody), list)
        assert await svc.orders(nobody, 5) == []
        assert await svc.positions(nobody) == []
        with pytest.raises(TradeRefusal) as err:
            await svc.candles(nobody, "NO-SUCH-MARKET", "1d", "1mo")
        assert err.value.status == 404
        with pytest.raises(TradeRefusal):
            await svc.stop_odds(nobody, "NO-SUCH-MARKET", D("1"), 90)
    finally:
        await app.dispose()
        await system.dispose()


async def test_a_stop_fires_without_anyone_asking(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The timer's job: price falls through the stop, the position closes."""
    c = await card(world)
    await world["svc"].place_order(world["user"], c.card_id)
    assert len(await world["svc"].positions(world["user"])) == 1

    world["clock"].advance(seconds=5)
    now = world["clock"].now
    await run(
        conn,
        "update prices_latest set mark = 1985, best_bid = 1984.5, best_ask = 1985, ts = :t "
        "where instrument_id = :i",
        t=now,
        i=world["instr"],
    )
    await run(
        conn,
        "insert into orderbook_snapshots (instrument_id, ts, bids, asks, bid_levels, ask_levels) "
        "values (:i, :t, cast(:b as jsonb), cast(:a as jsonb), 1, 1)",
        i=world["instr"],
        t=now,
        b=json.dumps([["1984.50", "500"]]),
        a=json.dumps([["1985.00", "500"]]),
    )
    assert await world["svc"].poll_sessions() == 1

    rows = await run(
        conn,
        "select size_contracts, closed_at, exit_reason, realised_paise from positions "
        "where user_id = :u",
        u=world["user"],
    )
    assert rows[0].closed_at is not None and rows[0].exit_reason == "stop"
    assert rows[0].realised_paise < 0
    assert await world["svc"].positions(world["user"]) == []
    assert await world["svc"].poll_sessions() == 0  # nothing left to watch


# --- margin mode, over real rows ---------------------------------------------


async def test_a_card_is_isolated_unless_asked_otherwise(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    assert c.figures.margin_mode == "isolated"
    body = (await run(conn, "select body from trade_cards where id = :c", c=c.card_id))[0].body
    assert (body if isinstance(body, dict) else json.loads(body))["margin_mode"] == "isolated"
    placed = await world["svc"].place_order(world["user"], c.card_id)
    assert placed.placed and placed.margin_mode == "isolated"
    modes = await run(
        conn, "select distinct margin_mode from orders where user_id = :u", u=world["user"]
    )
    assert [m.margin_mode for m in modes] == ["isolated"]
    pos = await run(conn, "select margin_mode from positions where user_id = :u", u=world["user"])
    assert [p.margin_mode for p in pos] == ["isolated"]


async def test_a_cross_card_is_stored_placed_and_persisted_as_cross(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world, margin_mode="cross")
    assert c.figures.margin_mode == "cross"
    body = (await run(conn, "select body from trade_cards where id = :c", c=c.card_id))[0].body
    assert (body if isinstance(body, dict) else json.loads(body))["margin_mode"] == "cross"

    placed = await world["svc"].place_order(world["user"], c.card_id)
    assert placed.placed, placed.block_message
    assert placed.margin_mode == "cross"
    # Both risk phases ran, on the cross draft.
    phases = await run(conn, "select phase from risk_checks where trade_card_id = :c", c=c.card_id)
    names = [p.phase for p in phases]
    assert names.count("pre_send") == 1 and "card_build" in names

    orders = await run(
        conn, "select role, margin_mode from orders where user_id = :u", u=world["user"]
    )
    assert {o.role: o.margin_mode for o in orders}["entry"] == "cross"
    pos = await run(conn, "select margin_mode from positions where user_id = :u", u=world["user"])
    assert [p.margin_mode for p in pos] == ["cross"]

    shown = await world["svc"].positions(world["user"])
    assert [p.margin_mode for p in shown] == ["cross"]
    # The forced close of a cross trade is the venue's, never the isolated
    # formula, and for a buy it is no nearer than the isolated one.
    iso = await card(world)
    assert shown[0].liquidation_price is not None
    assert shown[0].liquidation_price <= iso.figures.liquidation_price


async def test_the_stop_and_rupees_at_risk_are_the_same_whichever_mode_was_chosen(
    world: dict[str, Any],
) -> None:
    iso = await card(world)
    crs = await card(world, margin_mode="cross")
    assert crs.figures.contracts == iso.figures.contracts
    assert crs.figures.max_loss_paise == iso.figures.max_loss_paise
    assert crs.figures.stop == iso.figures.stop


# --- set-price entries, fills on the live book, the ladder, the account, the reset ---------


class LiveBooks:
    """A stand-in for the market-data seam: a book as the venue would answer now."""

    def __init__(self, clock: Any, *, bid: str = "2000.40", ask: str = "2000.60") -> None:
        self.clock = clock
        self.bid, self.ask = D(bid), D(ask)
        self.age = timedelta(0)
        self.fail = False
        self.reads = 0

    async def order_book(self, symbol: str, *, levels: int) -> OrderBook:
        self.reads += 1
        if self.fail:
            raise VenueUnavailable("the venue did not answer")
        return OrderBook(
            symbol=symbol,
            ts=self.clock.now - self.age,
            bids=(OrderBookLevel(self.bid, D(500)), OrderBookLevel(self.bid - D("0.5"), D(500))),
            asks=(OrderBookLevel(self.ask, D(500)), OrderBookLevel(self.ask + D("0.5"), D(500))),
        )


async def stale_stored_book(conn: AsyncConnection, w: dict[str, Any], seconds: int = 25) -> None:
    """The newest stored snapshot, ``seconds`` old, while the mark is a second old."""
    await run(
        conn,
        "update orderbook_snapshots set ts = :t where instrument_id = :i",
        t=START - timedelta(seconds=seconds),
        i=w["instr"],
    )


def service(conn: AsyncConnection, w: dict[str, Any], live: LiveBooks | None) -> TradeService:
    return TradeService(
        OneConn(conn), env="testnet", clock=w["clock"], host=TradeHost(), live_books=live
    )


# --- defect 2: a fill is priced on the live book -------------------------------------------


async def test_without_a_live_book_an_old_snapshot_refuses_the_entry(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The defect, kept as a test: this is what happened two times in three."""
    await stale_stored_book(conn, world)
    svc = service(conn, world, None)
    c = await svc.build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    placed = await svc.place_order(world["user"], c.card_id)
    assert not placed.placed and placed.reason_code == "STALE_BOOK"


async def test_a_fill_succeeds_on_the_live_book_when_the_stored_snapshot_is_older_than_10_s(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await stale_stored_book(conn, world, seconds=25)
    stored_age = (
        await run(
            conn,
            "select :now - ts as age from orderbook_snapshots where instrument_id = :i",
            now=START,
            i=world["instr"],
        )
    )[0].age
    assert stored_age > timedelta(seconds=10)  # the premise: the stored book is too old to fill on

    live = LiveBooks(world["clock"], ask="2000.60")
    svc = service(conn, world, live)
    c = await svc.build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    placed = await svc.place_order(world["user"], c.card_id)
    assert placed.placed, placed.block_message
    assert placed.filled_contracts > 0
    # Priced on the live book: the live ask, not the stored 2000.50.
    assert placed.average_entry is not None and placed.average_entry >= D("2000.60")
    assert placed.protected and placed.stop_order_id is not None  # still no entry without a stop
    assert live.reads >= 2  # read at build and again at send


async def test_an_unreachable_live_book_still_refuses_a_new_entry(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 11: no fresh book, no new entry."""
    await stale_stored_book(conn, world)
    live = LiveBooks(world["clock"])
    live.fail = True
    svc = service(conn, world, live)
    c = await svc.build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    placed = await svc.place_order(world["user"], c.card_id)
    assert not placed.placed and placed.reason_code == "STALE_BOOK"
    assert not await run(conn, "select 1 from fills where user_id = :u", u=world["user"])


async def test_a_live_book_the_venue_stopped_updating_is_still_refused(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await stale_stored_book(conn, world)
    live = LiveBooks(world["clock"])
    live.age = timedelta(seconds=45)  # the venue's own timestamp on the book
    svc = service(conn, world, live)
    c = await svc.build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    placed = await svc.place_order(world["user"], c.card_id)
    assert not placed.placed and placed.reason_code == "STALE_BOOK"


async def test_a_stop_still_fires_when_there_is_no_live_book_and_the_stored_one_is_old(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Nothing blocks a stop (rule 11): exits fill against the last book they have."""
    live = LiveBooks(world["clock"])
    svc = service(conn, world, live)
    c = await svc.build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    assert (await svc.place_order(world["user"], c.card_id)).placed
    live.fail = True
    world["clock"].advance(seconds=120)  # every stored book is now two minutes old
    await run(
        conn,
        "update prices_latest set mark = 1985, best_bid = 1984.5, best_ask = 1985.5, ts = :t "
        "where instrument_id = :i",
        t=world["clock"].now,
        i=world["instr"],
    )
    assert await svc.poll_sessions() == 1
    row = (
        await run(
            conn, "select exit_reason, closed_at from positions where user_id = :u", u=world["user"]
        )
    )[0]
    assert row.exit_reason == "stop" and row.closed_at is not None


async def test_a_stop_fills_on_the_live_book_and_not_the_stored_snapshot(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Review R5: an exit is priced on the book read now, like an entry."""
    live = LiveBooks(world["clock"])
    svc = service(conn, world, live)
    c = await svc.build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    assert (await svc.place_order(world["user"], c.card_id)).placed
    world["clock"].advance(seconds=5)
    # The live book has moved to 1984; the stored snapshot still says ~2000.
    live.bid, live.ask = D("1984.00"), D("1984.50")
    await run(
        conn,
        "update prices_latest set mark = 1985, best_bid = 1984, best_ask = 1984.5, ts = :t "
        "where instrument_id = :i",
        t=world["clock"].now,
        i=world["instr"],
    )
    assert await svc.poll_sessions() == 1
    exits = await run(
        conn,
        "select f.price from fills f join orders o on o.id = f.order_id "
        "where f.user_id = :u and o.role = 'stop'",
        u=world["user"],
    )
    assert exits and all(D(str(r.price)) <= D("1984.00") for r in exits)


async def test_a_position_shares_one_live_read_per_poll_window(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Watching open positions must not turn every 2 s poll into a book read each."""
    live = LiveBooks(world["clock"])
    svc = service(conn, world, live)
    c = await svc.build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    assert (await svc.place_order(world["user"], c.card_id)).placed
    world["clock"].advance(seconds=3)  # past the window of the entry's own read
    before = live.reads
    await svc.poll_sessions()
    await svc.poll_sessions()  # same instant: the first read is shared
    assert live.reads - before == 1
    world["clock"].advance(seconds=3)
    await svc.poll_sessions()  # a new window reads again
    assert live.reads - before == 2


# --- defect 1: an entry the trader set is the entry -----------------------------------------


async def test_a_set_price_entry_is_the_cards_entry_and_not_the_live_price(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world, entry=D("1980"), stop=D("1970"))
    assert c.figures.entry == D("1980")
    assert c.order_type == "limit" and c.rests
    assert c.allowed, c.block_message  # check 5's 0.5% band does not apply to a resting limit
    body = (await run(conn, "select body from trade_cards where id = :c", c=c.card_id))[0].body
    assert body["order_type"] == "limit" and body["set_price"] is True
    assert body["entry"] == "1980"


async def test_sizing_uses_the_set_entry_so_the_rupee_loss_holds(world: dict[str, Any]) -> None:
    near = await card(world, entry=D("1995"), stop=D("1985"), risk_paise=50_000)
    far = await card(world, entry=D("1995"), stop=D("1965"), risk_paise=50_000)
    assert near.figures.max_loss_paise <= 50_000 and far.figures.max_loss_paise <= 50_000
    assert near.figures.contracts > far.figures.contracts  # a wider stop is a smaller trade


async def test_a_marketable_set_price_far_from_the_mark_still_meets_the_band(
    world: dict[str, Any],
) -> None:
    """D2: the band applies to marketable orders only. A limit above the ask is marketable."""
    c = await card(world, entry=D("2020"), stop=D("1990"))
    assert not c.allowed and "ENTRY_FAR_FROM_MARK" in c.block_codes
    assert c.order_type == "limit" and not c.rests


async def test_a_resting_set_price_entry_rests_at_its_price_and_fills_when_the_book_comes_to_it(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world, entry=D("1980"), stop=D("1970"))
    placed = await world["svc"].place_order(world["user"], c.card_id)
    assert placed.placed, placed.block_message
    assert placed.filled_contracts == 0 and placed.stop_order_id is not None
    order = (
        await run(
            conn,
            "select state, limit_price, order_type from orders where user_id = :u "
            "and role = 'entry'",
            u=world["user"],
        )
    )[0]
    assert order.state == "sent" and order.limit_price == D("1980")
    assert not await world["svc"].positions(world["user"])  # nothing bought yet

    # Past the 30 s / 60 s timers that re-price and cancel a market-style entry.
    world["clock"].advance(seconds=120)
    await run(
        conn,
        "update prices_latest set ts = :t where instrument_id = :i",
        t=world["clock"].now,
        i=world["instr"],
    )
    await world["svc"].poll_sessions()
    rows = await run(
        conn,
        "select role, state from orders where user_id = :u and role = 'entry'",
        u=world["user"],
    )
    assert [r.state for r in rows] == [
        "sent"
    ]  # one entry, still resting: not chased, not cancelled

    await move_price(conn, world, "1979.5")  # the ask comes through the trader's price
    await world["svc"].poll_sessions()
    pos = await world["svc"].positions(world["user"])
    assert len(pos) == 1 and pos[0].average_entry == D("1980")  # filled at his price
    assert pos[0].stop_price == D("1970") and pos[0].protected


async def test_old_cards_without_the_flag_are_still_market_style(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    assert c.order_type == "market" and not c.rests
    body = (await run(conn, "select body from trade_cards where id = :c", c=c.card_id))[0].body
    assert body["set_price"] is False


# --- defect 5: the ladder saves nothing ------------------------------------------------------


async def test_an_oversized_risk_names_the_per_trade_limit_on_the_ladder_and_the_card(
    world: dict[str, Any],
) -> None:
    """Rs 5,000 asked on a Rs 25,000 account: the per-trade limit, not the buffer or a pause."""
    ladder = await world["svc"].leverage_context(
        world["user"], symbol=world["symbol"], side="long", stop=D("1990"), risk_paise=500_000
    )
    sentence = "You asked to risk ₹5,000, above your ₹500 limit for one trade."
    assert ladder.blocked == sentence
    built = await card(world, risk_paise=500_000)
    assert not built.allowed
    assert built.block_message == sentence


async def test_a_ladder_inside_the_limits_has_no_trade_level_block(
    world: dict[str, Any],
) -> None:
    ladder = await world["svc"].leverage_context(
        world["user"], symbol=world["symbol"], side="long", stop=D("1990"), risk_paise=50_000
    )
    assert ladder.blocked is None


async def test_the_ladder_matches_real_card_builds_and_saves_nothing(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    before = (await run(conn, "select count(*) as n from trade_cards"))[0].n
    audit_before = (await run(conn, "select count(*) as n from audit_events"))[0].n
    ladder = await world["svc"].leverage_context(
        world["user"], symbol=world["symbol"], side="long", stop=D("1990"), risk_paise=50_000
    )
    assert (await run(conn, "select count(*) as n from trade_cards"))[0].n == before
    assert (await run(conn, "select count(*) as n from audit_events"))[0].n == audit_before
    assert [lv.level for lv in ladder.levels] == [1, 2, 3, 4, 5]
    assert sum(1 for lv in ladder.levels if lv.is_default) <= 1
    for lv in ladder.levels:
        real = await card(world, leverage=lv.level)
        by_id = {r.check: r.passed for r in real.checks}
        assert lv.allowed == (by_id[3] and by_id[4]), lv.level
        assert lv.margin_paise == int(real.figures.margin_paise)
        assert real.figures.contracts == ladder.contracts


# --- defect 6: the account route --------------------------------------------------------------


async def test_the_account_is_the_starting_money_before_the_first_trade(
    world: dict[str, Any],
) -> None:
    a = await world["svc"].account(world["user"])
    assert (a.starting_paise, a.balance_paise, a.equity_paise) == (2_500_000,) * 3
    assert a.locked_margin_paise == 0 and a.free_paise == 2_500_000 and a.open_positions == 0


async def test_equity_counts_a_closed_trade_and_locks_margin_while_one_is_open(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    assert (await world["svc"].place_order(world["user"], c.card_id)).placed
    held = await world["svc"].account(world["user"])
    assert held.open_positions == 1 and held.locked_margin_paise > 0
    assert held.equity_paise == held.balance_paise + held.unrealised_paise
    assert held.free_paise == held.equity_paise - held.locked_margin_paise

    world["clock"].advance(seconds=5)
    await move_price(conn, world, "1985")  # the stop fires
    await world["svc"].poll_sessions()
    done = await world["svc"].account(world["user"])
    realised = (
        await run(
            conn,
            "select sum(realised_paise) as r from positions where user_id = :u",
            u=world["user"],
        )
    )[0].r
    assert done.open_positions == 0 and done.locked_margin_paise == 0
    assert realised < 0
    # The old derivation (starting money + open results) would say 2_500_000 here.
    assert done.equity_paise < 2_500_000 and done.unrealised_paise == 0
    assert done.balance_paise == done.equity_paise


# --- defect 4: a reset closes what is open ------------------------------------------------------


async def test_a_reset_previews_and_closes_the_open_position(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    assert (await world["svc"].place_order(world["user"], c.card_id)).placed
    preview = await world["svc"].preview_reset(world["user"])
    assert len(preview.positions) == 1 and preview.blocked is None

    outcome = await world["svc"].reset_account(world["user"], 2_500_000)
    assert outcome.positions_closed == 1
    row = (
        await run(
            conn,
            "select closed_at, size_contracts from positions where user_id = :u",
            u=world["user"],
        )
    )[0]
    assert row.closed_at is not None
    states = await run(conn, "select role, state from orders where user_id = :u", u=world["user"])
    assert not [s for s in states if s.state in ("approved", "sent", "partly_filled")]
    assert await run(
        conn, "select 1 from paper_ledger where user_id = :u and kind = 'reset'", u=world["user"]
    )
    a = await world["svc"].account(world["user"])
    assert a.equity_paise == 2_500_000 and a.open_positions == 0 and a.locked_margin_paise == 0
    assert not await world["svc"].positions(world["user"])
    # A second reset has nothing left to close.
    assert (await world["svc"].reset_account(world["user"], 2_500_000)).positions_closed == 0


async def test_a_reset_with_a_resting_entry_cancels_it(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world, entry=D("1980"), stop=D("1970"))
    assert (await world["svc"].place_order(world["user"], c.card_id)).placed
    await world["svc"].reset_account(world["user"], 2_500_000)
    live = await run(
        conn,
        "select 1 from orders where user_id = :u "
        "and state in ('approved', 'sent', 'partly_filled')",
        u=world["user"],
    )
    assert not live


async def test_a_reset_waits_while_the_kill_switch_is_on_or_the_price_is_too_old(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    assert (await world["svc"].place_order(world["user"], c.card_id)).placed
    world["clock"].advance(seconds=40)  # the mark is now 41 s old
    stale = await world["svc"].preview_reset(world["user"])
    assert stale.blocked == "stale_price"
    with pytest.raises(ResetBlocked) as err:
        await world["svc"].reset_account(world["user"], 2_500_000)
    assert err.value.reason == "stale_price"
    assert await world["svc"].positions(world["user"])  # nothing was closed

    await run(
        conn,
        "update prices_latest set ts = :t where instrument_id = :i",
        t=world["clock"].now,
        i=world["instr"],
    )
    await run(
        conn,
        "insert into kill_switches (scope, user_id, engaged, reason, engaged_by, engaged_at) "
        "values ('user', :u, true, 'test', 'test', :t)",
        u=world["user"],
        t=world["clock"].now,
    )
    assert (await world["svc"].preview_reset(world["user"])).blocked == "kill_switch"


# ---------------------------------------------------------------------------
# The backup daily series (oil). Off by default; labelled when on.
# ---------------------------------------------------------------------------
#
# Oil is the reason this exists: the venue lists it with 44 daily bars and the
# leverage ladder asks about 90, so it was the only one of the eight that could
# not answer at all. The stand-in is WTI (`CLUSDT`) at about 60% of the venue's
# oil price, which is safe here only because the count is scale-free - see
# `tests/trading/test_stopodds.py`. Whether the figure may be shown is the
# owner's (Q27), so the capability ships switched off and these tests pin both
# halves of that.


async def _has_backup_source(conn: AsyncConnection) -> bool:
    """Is migration 0032 applied? A missing migration is a skip, not a failure.

    The engine does not write migrations (`db/` has one owner), so this follows
    the conftest's convention and names what is missing.
    """
    return bool(
        (
            await run(
                conn,
                "select pg_get_constraintdef(oid) like '%binance%' as ok "
                "  from pg_constraint where conname = 'series_source_check'",
            )
        )[0].ok
    )


async def seed_backup_daily(
    conn: AsyncConnection, w: dict[str, Any], n: int, *, prefix: str = "CL"
) -> Any:
    """A backup series at a different price level, as oil's really is.

    The source symbol is suffixed from the fixture's own instrument symbol
    rather than being the literal ``CLUSDT``. ``series`` is unique on
    ``(source, symbol)`` across the whole table, and this suite shares a
    database with the real market-data jobs - which have already written a
    ``('binance', 'CLUSDT')`` row. A test that seeded the literal symbol passed
    on an empty database and failed on a real one (RECONCILE 1d, again).
    """
    sid = (
        await run(
            conn,
            "insert into series (source, symbol, instrument_id, licence_tag) "
            "values ('binance', :s, :i, 'internal') returning id",
            s=f"{prefix}-{w['symbol']}",
            i=w["instr"],
        )
    )[0].id
    for k in range(n):
        # 87 rather than 100: a level the venue's own series never trades at, so
        # a test that passed by reading the wrong series would show it.
        await run(
            conn,
            "insert into candles (series_id, resolution, ts, open, high, low, close) "
            "values (:s, '1d', :t, 87, 88.74, 85.26, 87)",
            s=sid,
            t=START - timedelta(days=k + 1),
        )
    return sid


def with_backup(conn: AsyncConnection, w: dict[str, Any]) -> TradeService:
    return TradeService(
        OneConn(conn),
        env="testnet",
        clock=w["clock"],
        host=TradeHost(),
        allow_backup_stop_odds=True,
    )


async def test_the_backup_series_is_ignored_unless_the_owner_switched_it_on(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The shipped default. The bars are there and are not counted.

    This is the licence gate (Q27, rule 10): whether a count derived from a
    third party's data may reach a screen has not been answered, so the answer
    stays the honest short one until it is.
    """
    if not await _has_backup_source(conn):
        pytest.skip("migration 0032 is not applied: series.source has no 'binance'")
    await seed_daily(conn, world, 44)
    await seed_backup_daily(conn, world, 228)

    r = await world["svc"].stop_odds(world["user"], world["symbol"], D("1"), 90)
    assert (r.status, r.days_found, r.source) == ("not_enough_history", 44, "venue")
    assert r.reason == "fewer_days_stored_than_asked"


async def test_with_it_on_a_short_history_is_answered_from_the_backup_and_labelled(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Oil's actual case: 44 of its own, 228 in the stand-in, 90 asked."""
    if not await _has_backup_source(conn):
        pytest.skip("migration 0032 is not applied: series.source has no 'binance'")
    await seed_daily(conn, world, 44)
    await seed_backup_daily(conn, world, 228)

    r = await with_backup(conn, world).stop_odds(world["user"], world["symbol"], D("1"), 90)
    assert (r.status, r.days_found, r.source) == ("ok", 90, "backup")
    # 2% of 87 is 1.74, which is exactly the seeded range, so a 1% stop is hit
    # every day and a 3% stop never - the arithmetic is the backup's level, not
    # the venue's 100.
    assert (r.hit_long, r.hit_short) == (90, 90)
    assert (
        await with_backup(conn, world).stop_odds(world["user"], world["symbol"], D("3"), 90)
    ).hit_long == 0


async def test_an_instrument_with_its_own_history_is_never_answered_from_the_backup(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The backup agrees closely but is not the same instrument, so it is a
    fallback for a gap and never a substitution."""
    if not await _has_backup_source(conn):
        pytest.skip("migration 0032 is not applied: series.source has no 'binance'")
    await seed_daily(conn, world, 90)
    await seed_backup_daily(conn, world, 228)

    r = await with_backup(conn, world).stop_odds(world["user"], world["symbol"], D("1"), 90)
    assert (r.source, r.days_found) == ("venue", 90)


async def test_a_backup_that_is_also_too_short_leaves_the_answer_alone(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Reporting the instrument's own 44 is more useful than the stand-in's 20:
    it is the number a trader can act on."""
    if not await _has_backup_source(conn):
        pytest.skip("migration 0032 is not applied: series.source has no 'binance'")
    await seed_daily(conn, world, 44)
    await seed_backup_daily(conn, world, 20)

    r = await with_backup(conn, world).stop_odds(world["user"], world["symbol"], D("1"), 90)
    assert (r.status, r.days_found, r.source) == ("not_enough_history", 44, "venue")


async def test_the_backup_series_never_reaches_the_chart_even_switched_on(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """R16 and the 60% level gap. The chart reads `source = 'delta'` and
    `licence_tag = 'displayable'`; a backup row satisfies neither, and drawing
    it would put WTI's prices on an oil chart."""
    if not await _has_backup_source(conn):
        pytest.skip("migration 0032 is not applied: series.source has no 'binance'")
    await seed_backup_daily(conn, world, 228)

    svc = with_backup(conn, world)
    chart = await svc.candles(world["user"], world["symbol"], "1d", "1mo")
    assert chart.status == "no_data" and chart.candles == ()


async def test_two_backup_series_for_one_instrument_are_refused_by_the_schema(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Migration 0032's partial unique index.

    The reader takes `limit 1`, so a second backup series would make "oil's
    backup bars" a silent choice between two rather than an error.
    """
    if not await _has_backup_source(conn):
        pytest.skip("migration 0032 is not applied: series.source has no 'binance'")
    await seed_backup_daily(conn, world, 1)
    with pytest.raises(IntegrityError):
        await seed_backup_daily(conn, world, 1, prefix="BZ")


# --- what an open trade loses at its stop (Home's "if every stop hit", Positions rows) ---------


def _distance(n: int, mark: Decimal, stop: Decimal) -> int:
    """(mark - stop) x 0.01 x n x 84, in paise, floored: the seeded gold and FX."""
    paise = (mark - stop) * D("0.01") * n * 84 * 100
    return int(paise.to_integral_value(rounding=ROUND_FLOOR))


async def test_an_open_trade_shows_the_cards_own_loss_at_its_stop(
    world: dict[str, Any],
) -> None:
    c = await card(world)
    placed = await world["svc"].place_order(world["user"], c.card_id)
    assert placed.placed, placed.block_message
    (pos,) = await world["svc"].positions(world["user"])
    assert pos.contracts == c.figures.contracts
    assert pos.average_entry == c.figures.entry  # filled as the card said
    # So the loss at the stop is the card's "most you can lose", to the paisa.
    assert pos.loss_at_stop_paise == int(c.figures.max_loss_paise)
    assert pos.distance_to_stop_paise == _distance(pos.contracts, D("2000.25"), D("1990"))


@pytest.mark.parametrize("mode", ["isolated", "cross"])
async def test_the_loss_at_the_stop_is_the_same_in_either_margin_mode(
    world: dict[str, Any], mode: str
) -> None:
    iso = await card(world)
    c = await card(world, margin_mode=mode)
    assert (await world["svc"].place_order(world["user"], c.card_id)).placed
    (pos,) = await world["svc"].positions(world["user"])
    assert pos.margin_mode == mode
    assert pos.loss_at_stop_paise == int(iso.figures.max_loss_paise)


async def test_a_partly_filled_entry_counts_only_what_filled(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    # Two contracts on offer at the touch and nothing behind it.
    await run(
        conn,
        "update orderbook_snapshots set asks = cast(:a as jsonb), ask_levels = 1 "
        "where instrument_id = :i",
        a=json.dumps([["2000.50", "2"]]),
        i=world["instr"],
    )
    c = await card(world)
    assert c.figures.contracts > 2
    placed = await world["svc"].place_order(world["user"], c.card_id)
    assert placed.placed, placed.block_message
    assert placed.filled_contracts == 2
    # And nothing more on offer, so the rest of the entry stays working.
    await run(
        conn,
        "update orderbook_snapshots set asks = cast('[]' as jsonb), ask_levels = 0 "
        "where instrument_id = :i",
        i=world["instr"],
    )
    (pos,) = await world["svc"].positions(world["user"])
    entry = await run(
        conn,
        "select state, filled_contracts from orders where user_id = :u and role = 'entry'",
        u=world["user"],
    )
    assert [(e.state, e.filled_contracts) for e in entry] == [("partly_filled", 2)]
    assert pos.contracts == 2
    # The seeded instrument's contract figures (conftest): 0.01 gold, 0.05% taker, 8 h.
    expected = loss_at_stop_paise(
        side="long",
        contracts=2,
        entry=pos.average_entry,
        stop=D("1990"),
        spec=spec_for("PGT", contract_value=D("0.01"), taker_fee_rate=D("0.0005")),
        hold_days=D(1),
        funding_rate=D("0.0001"),
        fx_rate=D(84),
    )
    assert pos.loss_at_stop_paise == int(expected)
    assert 0 < int(expected) < int(c.figures.max_loss_paise)
    assert pos.distance_to_stop_paise == _distance(2, D("2000.25"), D("1990"))


# --- Option A: the stop from his limit, placed by capital x leverage ------------------


async def test_a_sized_card_places_the_stop_from_his_limit(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    r = await world["svc"].sized_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        capital_paise=2_000_000,
        leverage=2,
        target_multiple=D(2),
    )
    c, f = r.card, r.card.figures
    # The rupees at the stop are his per-trade limit, never a figure the ticket sent.
    assert c.asked_loss_paise > 0
    assert f.leverage == 2 and not c.leverage_chosen_by_code
    assert f.stop < f.entry < f.target
    # The stop sits where losing his limit on Rs 40,000 puts it, a tick away at most.
    distance = f.entry - f.stop
    wanted = f.entry * D(c.asked_loss_paise) / D(4_000_000)
    assert wanted <= distance < wanted + D(1)
    # The target is twice that, rounded toward the entry.
    assert f.target - f.entry <= 2 * distance
    # Sized by the engine as any card: never more than he accepts losing.
    assert 0 < f.max_loss_paise <= c.asked_loss_paise
    assert c.card_id is not None
    row = (await run(conn, "select status from trade_cards where id = :c", c=c.card_id))[0]
    assert row.status in ("awaiting_approval", "rejected")
    audited = await run(
        conn,
        "select 1 from audit_events where user_id = :u and action = 'card.created'",
        u=world["user"],
    )
    assert audited
    assert r.stop_odds.status == "not_enough_history"


async def test_more_leverage_on_the_same_capital_puts_the_stop_closer(
    world: dict[str, Any],
) -> None:
    async def at(level: int) -> Any:
        return await world["svc"].sized_card(
            world["user"],
            symbol=world["symbol"],
            side="short",
            capital_paise=2_000_000,
            leverage=level,
            target_multiple=D("1.5"),
        )

    one, five = await at(1), await at(5)
    assert five.stop_pct < one.stop_pct
    assert five.card.figures.leverage == 5 and one.card.figures.leverage == 1
    assert five.card.figures.stop > five.card.figures.entry  # a sell's stop is above


async def test_a_sized_card_refuses_leverage_above_five(world: dict[str, Any]) -> None:
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].sized_card(
            world["user"],
            symbol=world["symbol"],
            side="long",
            capital_paise=2_000_000,
            leverage=6,
            target_multiple=D(2),
        )
    assert err.value.code == "LEVERAGE_OUT_OF_RANGE"


async def test_a_sized_card_counts_the_past_days_for_stop_and_target(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await seed_daily(conn, world, 90)
    r = await world["svc"].sized_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        capital_paise=2_000_000,
        leverage=2,
        target_multiple=D(2),
    )
    assert r.stop_odds.status == "ok" and r.stop_odds.days_found == 90
    assert r.target_odds is not None and r.target_odds.status == "ok"
    assert r.target_odds.stop_pct == r.target_pct


# --- system review, 27 Nov 2026, finding 4: reads advance nothing ---------------------------


class _CountingBooks:
    """A live-book source that counts every read; a read is a venue call."""

    def __init__(self) -> None:
        self.reads = 0

    async def order_book(self, symbol: str, *, levels: int) -> OrderBook:
        self.reads += 1
        raise VenueUnavailable("not in this test")


async def test_positions_and_the_balance_call_no_venue_and_fire_no_stop(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    assert (await world["svc"].place_order(world["user"], c.card_id)).placed
    books = _CountingBooks()
    world["svc"].live_books = books
    world["clock"].advance(seconds=5)
    await move_price(conn, world, "1985")  # past the stop
    ledger = await run(
        conn, "select count(*) as n from paper_ledger where user_id = :u", u=world["user"]
    )

    assert len(await world["svc"].positions(world["user"])) == 1
    held = await world["svc"].account(world["user"])
    assert held.open_positions == 1
    assert books.reads == 0  # no live book on a read
    again = await run(
        conn, "select count(*) as n from paper_ledger where user_id = :u", u=world["user"]
    )
    assert again[0].n == ledger[0].n  # and nothing settled: the read moved nothing

    await world["svc"].poll_sessions()  # the watcher is what fires it
    assert not await world["svc"].positions(world["user"])


async def test_the_balance_with_no_session_in_memory_comes_from_the_database(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await card(world)
    assert (await world["svc"].place_order(world["user"], c.card_id)).placed
    held = await world["svc"].account(world["user"])
    world["svc"].host.sessions.clear()  # a restart: exposure, no session yet
    assert await world["svc"].account(world["user"]) == held

    world["clock"].advance(seconds=5)
    await move_price(conn, world, "1985")
    await world["svc"].poll_sessions()
    closed = await world["svc"].account(world["user"])
    world["svc"].host.sessions.clear()  # nothing open: answered from the ledger alone
    assert await world["svc"].account(world["user"]) == closed
    assert world["user"] not in world["svc"].host.sessions
