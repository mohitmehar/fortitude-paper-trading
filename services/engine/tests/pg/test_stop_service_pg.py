"""The trader's STOP over real Postgres: halt, receipt, resume, close-all (K5).

The point of these tests being here rather than against a double: everything
STOP promises is a promise about what survives. A receipt that is the same on
the second tap, a halt that is still engaged after a restart, a close-all token
that is spendable once - none of those can be shown by a fake, because a fake
remembers whatever the test left in it.

Each test runs inside one rolled-back ``fortitude_system`` transaction, so no
row survives it and no DDL is applied (see ``conftest.py``).
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.venues.base import OrderBook, OrderBookLevel
from fortitude_engine.testing import START, FakeClock
from fortitude_engine.trading.models import TradeRefusal
from fortitude_engine.trading.service import TradeHost, TradeService

pytestmark = pytest.mark.db
D = Decimal


class OneConn:
    def __init__(self, conn: AsyncConnection) -> None:
        self.conn = conn

    @asynccontextmanager
    async def reader(self, user_id: UUID) -> AsyncIterator[AsyncConnection]:
        yield self.conn

    @asynccontextmanager
    async def writer(self) -> AsyncIterator[AsyncConnection]:
        yield self.conn


async def run(conn: AsyncConnection, sql: str, **p: Any) -> Any:
    result = await conn.execute(text(sql), p)
    return result.all() if result.returns_rows else []


@pytest.fixture
async def world(conn: AsyncConnection, seed: dict[str, UUID]) -> dict[str, Any]:
    i, u = seed["instrument_id"], seed["user_id"]
    symbol = (await run(conn, "select symbol from instruments where id = :i", i=i))[0].symbol
    await run(
        conn, "insert into paper_accounts (user_id, starting_paise) values (:u, 2500000)", u=u
    )
    await run(
        conn,
        "insert into prices_latest (instrument_id, mark, best_bid, best_ask, ts) "
        "values (:i, 2000.25, 2000.00, 2000.50, :ts)",
        i=i,
        ts=START - timedelta(seconds=1),
    )
    await run(
        conn,
        "insert into orderbook_snapshots (instrument_id, ts, bids, asks, bid_levels, ask_levels) "
        "values (:i, :ts, cast(:b as jsonb), cast(:a as jsonb), 2, 2)",
        i=i,
        ts=START - timedelta(seconds=1),
        b=json.dumps([["2000.00", "200"], ["1999.50", "200"]]),
        a=json.dumps([["2000.50", "200"], ["2001.00", "200"]]),
    )
    await run(
        conn,
        "insert into funding_rates (instrument_id, ts, rate) values (:i, :ts, 0.0001)",
        i=i,
        ts=START - timedelta(hours=1),
    )
    await run(
        conn,
        "insert into fx_rates (pair, ts, rate, source) "
        "values ('USDINR', :ts, 84, 'reference_daily')",
        ts=START - timedelta(hours=2),
    )
    await run(
        conn,
        "insert into service_heartbeats (service, beat_at, detail) "
        "values (:s, :t, cast(:d as jsonb)) on conflict (service) do update "
        "set detail = excluded.detail, beat_at = excluded.beat_at",
        s=f"feed:{symbol}",
        t=START,
        d=json.dumps({"state": "fresh"}),
    )
    clock = FakeClock()
    svc = TradeService(OneConn(conn), env="testnet", clock=clock, host=TradeHost())
    return {"svc": svc, "clock": clock, "symbol": symbol, "user": u, "instr": i}


def restarted(w: dict[str, Any], conn: AsyncConnection) -> TradeService:
    """A second process: same database, same clock, nothing in memory."""
    return TradeService(OneConn(conn), env="testnet", clock=w["clock"], host=TradeHost())


async def place(w: dict[str, Any], **kw: Any) -> Any:
    args: dict[str, Any] = {
        "symbol": w["symbol"],
        "side": "long",
        "stop": D("1990"),
        "risk_paise": 50_000,
        "leverage": 5,
    }
    args.update(kw)
    c = await w["svc"].build_card(w["user"], **args)
    assert c.allowed, c.block_message
    placed = await w["svc"].place_order(w["user"], c.card_id)
    assert placed.placed, placed.block_message
    return placed


async def a_running_strategy(conn: AsyncConnection, w: dict[str, Any]) -> UUID:
    """A strategy run in `running`, with the limits row it needs."""
    limits = (
        await run(
            conn,
            "insert into risk_limits (user_id, scope, budget_paise) "
            "values (:u, 'strategy_run', 500000) returning id",
            u=w["user"],
        )
    )[0].id
    # `strategy_runs_has_one_source`: a run is either his own version or a
    # catalogue entry run as published. A catalogue entry is the cheaper one.
    slug = f"halt-me-{uuid4().hex[:8]}"
    catalogue = (
        await run(
            conn,
            "insert into strategy_catalogue (slug, version, name, one_liner, spec) "
            "values (:s, 1, 'Halt me', 'x', cast(:spec as jsonb)) returning id",
            s=slug,
            spec=json.dumps({"name": "Halt me", "version": 1}),
        )
    )[0].id
    return UUID(
        str(
            (
                await run(
                    conn,
                    "insert into strategy_runs (user_id, instrument_id, mode, status, "
                    "risk_limits_id, catalogue_id) "
                    "values (:u, :i, 'paper', 'running', :l, :c) returning id",
                    u=w["user"],
                    i=w["instr"],
                    l=limits,
                    c=catalogue,
                )
            )[0].id
        )
    )


async def an_agent(conn: AsyncConnection, w: dict[str, Any], status: str) -> UUID:
    return UUID(
        str(
            (
                await run(
                    conn,
                    "insert into agents (user_id, brief, status) "
                    "values (:u, 'watch gold', :s) returning id",
                    u=w["user"],
                    s=status,
                )
            )[0].id
        )
    )


# ---------------------------------------------------------------------------
# STOP
# ---------------------------------------------------------------------------


async def test_stop_halts_the_owners_cancels_the_entry_and_keeps_the_stop(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The spec's acceptance test 3, as the api reaches it.

    A strategy run, an agent, and a position whose entry has filled and whose
    stop is resting. After STOP: both owners paused, the kill switch engaged,
    and the stop still exactly where it was - which is the whole reason STOP is
    safe to press without a dialog.
    """
    run_id = await a_running_strategy(conn, world)
    agent_id = await an_agent(conn, world, "live_confirm")
    await place(world)
    stops_before = await run(
        conn,
        "select client_order_id, state, stop_price from orders "
        "where user_id = :u and role = 'stop'",
        u=world["user"],
    )
    assert len(stops_before) == 1

    receipt = await world["svc"].stop_everything(world["user"])

    assert not receipt.repeat and not receipt.nothing_was_running
    assert {(o.kind, o.owner_id) for o in receipt.halted} == {
        ("strategy_run", run_id),
        ("agent", agent_id),
    }
    assert receipt.positions_kept == 1
    # Both protective orders are kept, not only the stop: the spec's first
    # "Discuss" question settles on the PRD's wording, which keeps stops AND
    # targets. A STOP that cancelled the target would leave the trade running
    # with no way out but a loss.
    kept_roles = {
        r.role: r.client_order_id
        for r in await run(
            conn,
            "select role, client_order_id from orders where user_id = :u "
            "and role in ('stop', 'target')",
            u=world["user"],
        )
    }
    assert set(receipt.kept_stops) == set(kept_roles.values())
    assert {"stop", "target"} <= set(kept_roles)

    assert (
        await run(
            conn,
            "select status, pause_reason from strategy_runs where id = :i",
            i=run_id,
        )
    )[0].status == "paused"
    assert (await run(conn, "select status from agents where id = :i", i=agent_id))[
        0
    ].status == "paused"
    assert (
        await run(
            conn,
            "select engaged from kill_switches where scope = 'user' and user_id = :u",
            u=world["user"],
        )
    )[0].engaged

    # Rule 2 and the point of K5: the stop is untouched, same id, same price.
    stops_after = await run(
        conn,
        "select client_order_id, state, stop_price from orders "
        "where user_id = :u and role = 'stop'",
        u=world["user"],
    )
    assert [(r.client_order_id, r.state, r.stop_price) for r in stops_after] == [
        (r.client_order_id, r.state, r.stop_price) for r in stops_before
    ]


async def test_stop_blocks_the_next_entry_and_the_block_is_the_kill_switch(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """ "Later entries fail STOPPED" - the spec's acceptance test 3, last clause."""
    await world["svc"].stop_everything(world["user"])
    c = await world["svc"].build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    assert not c.allowed
    assert "STOPPED" in c.block_codes or "KILL_SWITCH" in c.block_codes, c.block_codes


async def test_a_second_tap_returns_the_first_receipt_and_changes_nothing(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await a_running_strategy(conn, world)
    first = await world["svc"].stop_everything(world["user"])
    world["clock"].advance(seconds=3)
    second = await world["svc"].stop_everything(world["user"])

    assert second.repeat and not first.repeat
    assert second.engaged_at == first.engaged_at
    assert second.halted == first.halted
    assert second.cancelled_entries == first.cancelled_entries
    # One receipt row, not two: the unique index is doing its job.
    rows = await run(conn, "select id from stop_receipts where user_id = :u", u=world["user"])
    assert len(rows) == 1
    # And the run was not paused a second time with a later reason.
    assert (await run(conn, "select status from strategy_runs where id = :i", i=run_id))[
        0
    ].status == "paused"


async def test_a_restart_finds_stop_still_engaged_with_the_same_receipt(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The spec's acceptance test 4, and the reason none of this is in memory."""
    await a_running_strategy(conn, world)
    first = await world["svc"].stop_everything(world["user"])

    fresh = restarted(world, conn)  # nothing in memory at all
    state = await fresh.stop_state(world["user"])
    assert state.stopped and not state.by_platform
    assert state.receipt is not None
    assert state.receipt.engaged_at == first.engaged_at
    assert state.receipt.halted == first.halted

    again = await fresh.stop_everything(world["user"])
    assert again.repeat and again.engaged_at == first.engaged_at


async def test_nothing_running_says_so(conn: AsyncConnection, world: dict[str, Any]) -> None:
    """The spec's edge table: "Nothing was running"."""
    receipt = await world["svc"].stop_everything(world["user"])
    assert receipt.nothing_was_running
    assert receipt.halted == () and receipt.cancelled_entries == ()
    assert receipt.positions_kept == 0
    # It still halts: the switch is what stops the next entry.
    assert (await world["svc"].stop_state(world["user"])).stopped


async def test_a_platform_halt_is_reported_as_ours_not_his(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await run(
        conn,
        "insert into kill_switches (scope, engaged, reason, engaged_by, engaged_at) "
        "values ('global', true, 'maintenance', 'admin', :now)",
        now=START,
    )
    state = await world["svc"].stop_state(world["user"])
    assert state.stopped and state.by_platform and state.receipt is None


async def test_an_open_card_is_cancelled_so_nothing_can_be_approved_later(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    c = await world["svc"].build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    assert c.allowed
    receipt = await world["svc"].stop_everything(world["user"])
    # He started it himself, so it is withdrawn but not counted (see the receipt test below).
    assert receipt.cancelled_cards == ()
    assert (await run(conn, "select status from trade_cards where id = :c", c=c.card_id))[
        0
    ].status == "cancelled"
    with pytest.raises(TradeRefusal):
        await world["svc"].place_order(world["user"], c.card_id)


async def test_the_receipt_counts_a_proposal_made_for_him_but_not_his_own_previews(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """A card a rule or strategy proposed is counted; his own ticket cards are not."""
    mine = await world["svc"].build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    theirs = await world["svc"].build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    await run(conn, "update trade_cards set source_kind = 'rules' where id = :c", c=theirs.card_id)
    receipt = await world["svc"].stop_everything(world["user"])
    assert receipt.cancelled_cards == (str(theirs.card_id),)
    statuses = {
        r.id: r.status
        for r in await run(
            conn, "select id, status from trade_cards where user_id = :u", u=world["user"]
        )
    }
    assert statuses[mine.card_id] == "cancelled"  # withdrawn all the same
    assert statuses[theirs.card_id] == "cancelled"


async def test_the_receipt_counts_only_cards_that_could_still_be_approved(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """User testing: "Withdrawn: 22 cards waiting for you" with none waiting.

    Every ticket preview builds a card that lives ten minutes; one left past
    that is not waiting for anybody. It is marked expired, not counted.
    """
    old = []
    for _ in range(3):
        c = await world["svc"].build_card(
            world["user"],
            symbol=world["symbol"],
            side="long",
            stop=D("1990"),
            risk_paise=50_000,
            leverage=5,
        )
        old.append(c.card_id)
    world["clock"].advance(seconds=11 * 60)
    await run(
        conn,
        "update prices_latest set ts = :t where instrument_id = :i",
        t=world["clock"].now - timedelta(seconds=1),
        i=world["instr"],
    )
    await run(
        conn,
        "update orderbook_snapshots set ts = :t where instrument_id = :i",
        t=world["clock"].now - timedelta(seconds=1),
        i=world["instr"],
    )
    live = await world["svc"].build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    assert live.allowed, live.block_message
    receipt = await world["svc"].stop_everything(world["user"])
    # Both are his own, so none is counted: a preview and a reviewed card look alike.
    assert receipt.cancelled_cards == ()
    statuses = {
        r.id: r.status
        for r in await run(
            conn, "select id, status from trade_cards where user_id = :u", u=world["user"]
        )
    }
    assert all(statuses[c] == "expired" for c in old)
    assert statuses[live.card_id] == "cancelled"


# ---------------------------------------------------------------------------
# resume
# ---------------------------------------------------------------------------


async def test_resuming_one_owner_leaves_the_others_halted(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The spec's acceptance test 2."""
    run_id = await a_running_strategy(conn, world)
    other_id = await a_running_strategy(conn, world)
    agent_id = await an_agent(conn, world, "live_auto")
    await world["svc"].stop_everything(world["user"])

    resumed = await world["svc"].resume(world["user"], run_id)
    assert resumed.resumed == "strategy_run" and resumed.still_halted == 2

    assert (await run(conn, "select status from strategy_runs where id = :i", i=run_id))[
        0
    ].status == "running"
    assert (await run(conn, "select status from strategy_runs where id = :i", i=other_id))[
        0
    ].status == "paused"
    assert (await run(conn, "select status from agents where id = :i", i=agent_id))[
        0
    ].status == "paused"


async def test_an_agent_comes_back_as_what_it_was_not_as_paper(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Why the previous status is written down.

    ``app.pause_agent`` overwrites the status and records nothing, so a resume
    that guessed would quietly demote a live agent to paper - or, worse, the
    other way. The receipt carries what each owner was.
    """
    live = await an_agent(conn, world, "live_auto")
    confirm = await an_agent(conn, world, "live_confirm")
    paper = await an_agent(conn, world, "paper")
    await world["svc"].stop_everything(world["user"])

    for agent_id, was in ((live, "live_auto"), (confirm, "live_confirm"), (paper, "paper")):
        await world["svc"].resume(world["user"], agent_id)
        assert (await run(conn, "select status from agents where id = :i", i=agent_id))[
            0
        ].status == was


async def test_a_stopped_agent_is_never_resurrected_into_paused(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """``app.pause_agent`` refuses to touch a stopped agent, and so does STOP."""
    stopped = await an_agent(conn, world, "stopped")
    receipt = await world["svc"].stop_everything(world["user"])
    assert stopped not in {o.owner_id for o in receipt.halted}
    assert (await run(conn, "select status from agents where id = :i", i=stopped))[
        0
    ].status == "stopped"


async def test_resuming_the_trader_lifts_the_switch_and_lets_him_trade_again(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await world["svc"].stop_everything(world["user"])
    assert (await world["svc"].stop_state(world["user"])).stopped

    await world["svc"].resume(world["user"])
    state = await world["svc"].stop_state(world["user"])
    assert not state.stopped and state.receipt is None

    c = await world["svc"].build_card(
        world["user"],
        symbol=world["symbol"],
        side="long",
        stop=D("1990"),
        risk_paise=50_000,
        leverage=5,
    )
    assert c.allowed, c.block_message


async def test_resuming_something_this_stop_never_paused_is_refused(
    world: dict[str, Any],
) -> None:
    await world["svc"].stop_everything(world["user"])
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].resume(world["user"], uuid4())
    assert err.value.code == "NOT_HALTED"


# ---------------------------------------------------------------------------
# close all
# ---------------------------------------------------------------------------


async def test_close_all_prices_at_the_book_then_closes_on_the_token(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)
    preview = await world["svc"].close_all_preview(world["user"])
    assert preview.blocked is None
    assert preview.token != UUID(int=0)
    assert len(preview.per_position) == 1
    assert preview.expires_at == preview.issued_at + timedelta(seconds=60)

    outcome = await world["svc"].close_all_execute(world["user"], preview.token)
    assert outcome.positions_closed == 1
    assert not await world["svc"].positions(world["user"])
    row = (
        await run(
            conn,
            "select closed_at, exit_reason from positions where user_id = :u",
            u=world["user"],
        )
    )[0]
    # 0023 keeps the button apart from a stop the machine fired.
    assert row.closed_at is not None and row.exit_reason == "stop_button"


class LiveBooks:
    """The market-data seam answering with a book read now, as the venue would."""

    def __init__(self, clock: Any) -> None:
        self.clock = clock

    async def order_book(self, symbol: str, *, levels: int) -> OrderBook:
        return OrderBook(
            symbol=symbol,
            ts=self.clock.now,
            bids=(OrderBookLevel(D("2000.00"), D(500)), OrderBookLevel(D("1999.50"), D(500))),
            asks=(OrderBookLevel(D("2000.50"), D(500)), OrderBookLevel(D("2001.00"), D(500))),
        )


async def test_close_all_is_priced_on_the_live_book_when_no_snapshot_is_stored(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """User testing (P1): "Not enough on offer to close everything" with 1-2 trades open.

    Closing one position read the live book first; close-all priced only the
    stored snapshot, which the hermetic harness never writes (and production
    writes every 30 s). No stored book meant `no_book` and nothing closed,
    though a single close worked. Rule 11: nothing should block that exit.
    """
    svc = TradeService(
        OneConn(conn),
        env="testnet",
        clock=world["clock"],
        host=TradeHost(),
        live_books=LiveBooks(world["clock"]),
    )
    world["svc"] = svc
    await place(world)
    await run(conn, "delete from orderbook_snapshots where instrument_id = :i", i=world["instr"])
    preview = await svc.close_all_preview(world["user"])
    assert preview.blocked is None
    assert len(preview.per_position) == 1
    outcome = await svc.close_all_execute(world["user"], preview.token)
    assert outcome.positions_closed == 1
    assert not await svc.positions(world["user"])


async def test_the_close_all_figure_is_the_recorded_net(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The figure he confirms is the one the record keeps: both fees and GST in."""
    await place(world)
    preview = await world["svc"].close_all_preview(world["user"])
    outcome = await world["svc"].close_all_execute(world["user"], preview.token)
    row = (
        await run(
            conn,
            "select realised_paise - fees_paise - gst_paise - funding_paise as net "
            "from positions where user_id = :u and closed_at is not null",
            u=world["user"],
        )
    )[0]
    assert preview.result_paise == row.net
    assert outcome.result_paise == row.net


async def test_close_all_works_while_stopped_because_an_exit_is_never_blocked(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 11: nothing blocks a reduce-only close. Close-all is what follows STOP."""
    await place(world)
    await world["svc"].stop_everything(world["user"])
    preview = await world["svc"].close_all_preview(world["user"])
    assert preview.blocked is None
    outcome = await world["svc"].close_all_execute(world["user"], preview.token)
    assert outcome.positions_closed == 1


async def test_a_token_is_spendable_once(world: dict[str, Any]) -> None:
    """The spec's acceptance test 3 for close-all: no valid token, nothing happens."""
    await place(world)
    preview = await world["svc"].close_all_preview(world["user"])
    await world["svc"].close_all_execute(world["user"], preview.token)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].close_all_execute(world["user"], preview.token)
    assert err.value.code == "CLOSE_ALL_STALE"
    assert "moved" in err.value.message.lower()


async def test_an_unknown_token_closes_nothing(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].close_all_execute(world["user"], uuid4())
    assert err.value.code == "CLOSE_ALL_STALE"
    assert len(await world["svc"].positions(world["user"])) == 1


async def test_a_token_older_than_a_minute_is_refused(world: dict[str, Any]) -> None:
    """ "Prices moved. Check the new result.", because we will not stand behind it."""
    await place(world)
    preview = await world["svc"].close_all_preview(world["user"])
    world["clock"].advance(seconds=61)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].close_all_execute(world["user"], preview.token)
    assert err.value.code == "CLOSE_ALL_STALE"
    assert len(await world["svc"].positions(world["user"])) == 1


async def test_a_stale_price_blocks_the_preview_and_issues_no_token(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)
    await run(
        conn,
        "update prices_latest set ts = :t where instrument_id = :i",
        t=START - timedelta(seconds=31),
        i=world["instr"],
    )
    preview = await world["svc"].close_all_preview(world["user"])
    assert preview.blocked == "stale_price"
    assert preview.token == UUID(int=0) and preview.result_paise == 0
    with pytest.raises(TradeRefusal):
        await world["svc"].close_all_execute(world["user"], preview.token)


async def test_no_positions_previews_nothing_to_close(world: dict[str, Any]) -> None:
    preview = await world["svc"].close_all_preview(world["user"])
    assert preview.blocked is None and preview.per_position == ()
    assert preview.result_paise == 0 and preview.token == UUID(int=0)


async def test_one_traders_token_is_not_anothers(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)
    preview = await world["svc"].close_all_preview(world["user"])
    stranger = (
        await run(
            conn,
            "insert into users (display_name, phone_e164) "
            "values ('Stranger', '+919000000001') returning id",
        )
    )[0].id
    with pytest.raises(TradeRefusal):
        await world["svc"].close_all_execute(UUID(str(stranger)), preview.token)
    assert len(await world["svc"].positions(world["user"])) == 1


async def test_stop_completes_inside_its_two_second_budget(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The spec's "under 2 s end to end (p100 over 20 runs in test)".

    Wall clock, not the receipt's own `elapsed_ms`: the service is driven by a
    FakeClock here, so its figure would read zero however long this took. Twenty
    traders, each with a strategy run and a live agent to halt, and the slowest
    of the twenty is what is asserted - a budget that only holds on average is
    not a budget for a panic button.

    This runs against a local Postgres over a loopback socket, so it measures
    the work rather than a network. It would catch the thing worth catching: a
    query added here that walks every order, or a halt that waits on a price.
    """
    worst = 0.0
    for n in range(20):
        user = UUID(
            str(
                (
                    await run(
                        conn,
                        "insert into users (display_name, phone_e164) "
                        "values ('Halt', :p) returning id",
                        p=f"+9190000{n:05d}",
                    )
                )[0].id
            )
        )
        await run(
            conn,
            "insert into paper_accounts (user_id, starting_paise) values (:u, 2500000)",
            u=user,
        )
        await a_running_strategy(conn, {**world, "user": user})
        await an_agent(conn, {**world, "user": user}, "live_auto")

        started = time.monotonic()
        receipt = await world["svc"].stop_everything(user)
        worst = max(worst, time.monotonic() - started)

        assert len(receipt.halted) == 2, n

    assert worst < 2.0, f"slowest of 20 STOPs took {worst:.3f}s"


async def a_second_market(conn: AsyncConnection, w: dict[str, Any]) -> str:
    """A copy of the seed instrument under a new symbol, priced and fresh, so two
    positions can be open at once (one position per instrument)."""
    row = (
        await run(
            conn,
            "insert into instruments (venue, env, symbol, product_id, display_name, "
            "contract_value, quoting_asset, settling_asset, tick_size, min_size_contracts, "
            "maker_fee_rate, taker_fee_rate, max_leverage_venue, funding_interval_hours, "
            "market_hours_profile, listed, initial_margin_fraction, maintenance_margin_fraction) "
            "select venue, env, symbol || 'B', product_id + 1, 'Silver', contract_value, "
            "quoting_asset, settling_asset, tick_size, min_size_contracts, maker_fee_rate, "
            "taker_fee_rate, max_leverage_venue, funding_interval_hours, market_hours_profile, "
            "listed, initial_margin_fraction, maintenance_margin_fraction "
            "from instruments where id = :i returning id, symbol",
            i=w["instr"],
        )
    )[0]
    i2, symbol = row.id, row.symbol
    for sql in (
        "insert into prices_latest (instrument_id, mark, best_bid, best_ask, ts) "
        "select :j, mark, best_bid, best_ask, ts from prices_latest where instrument_id = :i",
        "insert into orderbook_snapshots (instrument_id, ts, bids, asks, bid_levels, ask_levels) "
        "select :j, ts, bids, asks, bid_levels, ask_levels from orderbook_snapshots "
        "where instrument_id = :i",
        "insert into funding_rates (instrument_id, ts, rate) "
        "select :j, ts, rate from funding_rates where instrument_id = :i",
    ):
        await run(conn, sql, i=w["instr"], j=i2)
    await run(
        conn,
        "insert into service_heartbeats (service, beat_at, detail) "
        "values (:s, :t, cast(:d as jsonb)) on conflict (service) do update "
        "set detail = excluded.detail, beat_at = excluded.beat_at",
        s=f"feed:{symbol}",
        t=START,
        d=json.dumps({"state": "fresh"}),
    )
    return str(symbol)


async def test_close_all_closes_two_positions_in_different_markets(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Persona testing could only ever open one market at once; this is the two-trade case."""
    second = await a_second_market(conn, world)
    # Two trades' margin needs more than the ₹25,000 the fixture starts with.
    await run(
        conn,
        "update paper_accounts set starting_paise = 25000000 where user_id = :u",
        u=world["user"],
    )
    await place(world, risk_paise=20_000)
    await place(world, symbol=second, risk_paise=20_000)
    assert len(await world["svc"].positions(world["user"])) == 2

    preview = await world["svc"].close_all_preview(world["user"])
    assert preview.blocked is None
    assert len(preview.per_position) == 2
    outcome = await world["svc"].close_all_execute(world["user"], preview.token)
    assert outcome.positions_closed == 2
    assert not await world["svc"].positions(world["user"])
    rows = await run(
        conn,
        "select exit_reason, realised_paise - fees_paise - gst_paise - funding_paise as net "
        "from positions where user_id = :u and closed_at is not null",
        u=world["user"],
    )
    assert [r.exit_reason for r in rows] == ["stop_button", "stop_button"]
    # The one figure he confirmed is the sum of both trades' recorded nets.
    assert outcome.result_paise == sum(r.net for r in rows)
