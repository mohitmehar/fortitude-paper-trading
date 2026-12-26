"""One position's exits over real Postgres: close it, move its stop, cancel an entry.

Why here and not against a double: every promise these three make is about
what the database ends up saying. That a moved stop is the *same* order at a
new price (no instant without one, rule 2); that a close is an engine order
with its transitions and audit rows in the same transaction (rule 6); that the
risk engine left rows for an exit too (rule 5); and that none of it is refused
for an old price (rule 11). A fake would remember whatever the test told it.

Each test runs inside one rolled-back ``fortitude_system`` transaction.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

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


async def make_prices_stale(conn: AsyncConnection, w: dict[str, Any]) -> None:
    """Older than rule 11's 30 seconds, for the price and the book alike."""
    old = START - timedelta(seconds=45)
    await run(
        conn, "update prices_latest set ts = :t where instrument_id = :i", t=old, i=w["instr"]
    )
    await run(
        conn, "update orderbook_snapshots set ts = :t where instrument_id = :i", t=old, i=w["instr"]
    )


async def stop_rows(conn: AsyncConnection, w: dict[str, Any]) -> list[Any]:
    rows: list[Any] = await run(
        conn,
        "select client_order_id, state, stop_price from orders "
        "where user_id = :u and role in ('stop', 'protective_stop') order by created_at",
        u=w["user"],
    )
    return rows


async def audit_actions(conn: AsyncConnection, w: dict[str, Any]) -> list[str]:
    return [
        r.action
        for r in await run(
            conn, "select action from audit_events where user_id = :u order by id", u=w["user"]
        )
    ]


# ----------------------------------------------------------------------
# close one position
# ----------------------------------------------------------------------


async def test_the_preview_prices_the_close_in_rupees_and_closes_nothing(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)
    preview = await world["svc"].close_position_preview(world["user"], world["symbol"])
    assert preview.result_paise is not None
    # Bought at the ask, sold back into the bid, fees on both sides: a loss.
    assert preview.result_paise < 0
    assert preview.price == D("2000.00") and preview.stale is False
    assert len(await world["svc"].positions(world["user"])) == 1


async def test_closing_a_position_is_an_engine_order_with_its_rows(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Reduce-only market, `-C` id, stop and target cancelled after the fill (spec 02)."""
    await place(world)
    before = await audit_actions(conn, world)

    closed = await world["svc"].close_position(world["user"], world["symbol"])

    assert closed.client_order_id.endswith("-C")
    assert closed.still_open == 0
    assert closed.result_paise < 0
    assert not await world["svc"].positions(world["user"])
    close = (
        await run(
            conn,
            "select role, order_type, reduce_only, state from orders where client_order_id = :c",
            c=closed.client_order_id,
        )
    )[0]
    assert (close.role, close.order_type, close.reduce_only) == ("close", "market", True)
    assert close.state == "filled"
    # No orphan stop or target is left on a flat position.
    children = await run(
        conn,
        "select state from orders where user_id = :u and role in ('stop', 'target')",
        u=world["user"],
    )
    assert children and all(r.state == "cancelled" for r in children)
    # The transitions are in the same transaction, one row per change (rule 6).
    transitions = await run(
        conn,
        "select t.to_state from order_transitions t join orders o on o.id = t.order_id "
        "where o.client_order_id = :c",
        c=closed.client_order_id,
    )
    assert {t.to_state for t in transitions} == {"checked", "approved", "sent", "filled"}
    after = (await audit_actions(conn, world))[len(before) :]
    assert "position.closed" in after and "order.transition" in after


async def test_the_preview_the_reply_and_the_record_are_one_figure(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """User testing: "Close for -Rs 5.07", then "Final result -Rs 0.90" on the why page.

    The preview took off the exit fee only; the why page showed the gross price
    move. Both now read the trade's net: the move less both fees, their GST and
    the funding paid, from one function.
    """
    await place(world)
    preview = await world["svc"].close_position_preview(world["user"], world["symbol"])
    closed = await world["svc"].close_position(world["user"], world["symbol"])
    row = (
        await run(
            conn,
            "select realised_paise, fees_paise, gst_paise, funding_paise from positions "
            "where user_id = :u and closed_at is not null",
            u=world["user"],
        )
    )[0]
    net = row.realised_paise - row.fees_paise - row.gst_paise - row.funding_paise
    assert row.fees_paise > 0  # both fees are in, so the gross and the net differ
    assert closed.result_paise == net
    assert preview.result_paise == net


async def test_a_close_runs_the_risk_engine_at_both_phases(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 5: on every order, a close included. An exit always passes it."""
    placed = await place(world)
    card = placed.card_id
    count = "select phase, passed, results from risk_checks where trade_card_id = :c"
    before = len(await run(conn, count, c=card))
    await world["svc"].close_position(world["user"], world["symbol"])
    rows = await run(conn, count, c=card)
    assert len(rows) == before + 2
    new = [r for r in rows if r.results and r.results[0]["name"] == "exit_is_never_blocked"]
    # `created_at` is the transaction time, the same for every row here, so the
    # two are told apart by phase rather than by order.
    assert sorted(r.phase for r in new) == ["card_build", "pre_send"]
    assert all(r.passed for r in new)
    names = {c["name"] for r in new for c in r.results}
    assert names == {"exit_is_never_blocked"}


async def test_a_stale_price_never_blocks_a_close(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 11, explicitly: the price is too old to open on, and he can still get out."""
    await place(world)
    await make_prices_stale(conn, world)
    # The same staleness refuses a new entry, so the test is about a real block.
    blocked = await world["svc"].build_card(
        world["user"],
        symbol=world["symbol"],
        side="short",
        stop=D("2010"),
        risk_paise=50_000,
        leverage=5,
    )
    assert not blocked.allowed

    preview = await world["svc"].close_position_preview(world["user"], world["symbol"])
    assert preview.stale is True and preview.price_age_seconds is not None
    assert preview.result_paise is not None  # shown with its age, not withheld

    closed = await world["svc"].close_position(world["user"], world["symbol"])
    assert closed.still_open == 0
    assert not await world["svc"].positions(world["user"])


async def test_a_close_works_while_stopped(conn: AsyncConnection, world: dict[str, Any]) -> None:
    await place(world)
    await world["svc"].stop_everything(world["user"])
    closed = await world["svc"].close_position(world["user"], world["symbol"])
    assert closed.still_open == 0


async def test_closing_what_is_not_open_is_refused_plainly(world: dict[str, Any]) -> None:
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].close_position(world["user"], world["symbol"])
    assert err.value.status == 404 and err.value.code == "NO_POSITION"


async def test_a_close_survives_a_restart(conn: AsyncConnection, world: dict[str, Any]) -> None:
    """The api's next process has nothing in memory; the database is the truth."""
    await place(world)
    fresh = restarted(world, conn)
    closed = await fresh.close_position(world["user"], world["symbol"])
    assert closed.still_open == 0
    assert not await fresh.positions(world["user"])


# ----------------------------------------------------------------------
# move the stop
# ----------------------------------------------------------------------


async def test_moving_the_stop_amends_the_same_order_in_place(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 2: never cancel-then-place. Same id, same open state, new price."""
    await place(world)
    [before] = await stop_rows(conn, world)

    moved = await world["svc"].move_stop(world["user"], world["symbol"], D("1995"))

    [after] = await stop_rows(conn, world)
    assert after.client_order_id == before.client_order_id
    assert after.state == before.state
    assert after.stop_price == D("1995")
    assert moved.previous_stop_price == D("1990") and moved.stop_price == D("1995")
    assert moved.direction == "tightened"
    # Tighter stop, smaller loss if it fills.
    assert moved.loss_at_stop_paise is not None and moved.previous_loss_at_stop_paise is not None
    assert moved.loss_at_stop_paise > moved.previous_loss_at_stop_paise
    [view] = await world["svc"].positions(world["user"])
    assert view.stop_price == D("1995") and view.protected
    assert "stop.moved" in await audit_actions(conn, world)


async def test_the_moved_stop_is_the_one_that_fires(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The venue moved too, not only the row: a mark at the new stop closes him."""
    await place(world)
    await world["svc"].move_stop(world["user"], world["symbol"], D("1995"))
    await run(
        conn,
        "update prices_latest set mark = 1994.75, best_bid = 1994.50, best_ask = 1995.00 "
        "where instrument_id = :i",
        i=world["instr"],
    )
    await run(
        conn,
        "update orderbook_snapshots set bids = cast(:b as jsonb), asks = cast(:a as jsonb) "
        "where instrument_id = :i",
        i=world["instr"],
        b=json.dumps([["1994.50", "200"], ["1994.00", "200"]]),
        a=json.dumps([["1995.00", "200"], ["1995.50", "200"]]),
    )
    await world["svc"].poll_sessions()
    assert not await world["svc"].positions(world["user"])


async def test_widening_inside_the_limits_is_allowed_and_said(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rs 200 at risk, widened half as far again: still inside the Rs 500 limit."""
    await place(world, risk_paise=20_000)
    moved = await world["svc"].move_stop(world["user"], world["symbol"], D("1985"))
    assert moved.direction == "widened"
    assert moved.loss_at_stop_paise is not None and moved.previous_loss_at_stop_paise is not None
    assert moved.loss_at_stop_paise < moved.previous_loss_at_stop_paise
    assert moved.at_risk_paise is not None and moved.previous_at_risk_paise is not None
    assert moved.previous_at_risk_paise < moved.at_risk_paise <= 50_000
    [view] = await world["svc"].positions(world["user"])
    assert view.loss_at_stop_paise == moved.at_risk_paise  # the Positions figure, exactly


async def test_widening_past_the_per_trade_limit_is_refused_and_the_old_stop_stays(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """The tester's P0: a stop moved far enough to risk eight times the limit."""
    await place(world)  # Rs 500 at risk, the whole per-trade limit
    [before] = await stop_rows(conn, world)
    [view] = await world["svc"].positions(world["user"])
    wider = (view.liquidation_price or D("1900")) + D("5")
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].move_stop(world["user"], world["symbol"], wider)
    assert err.value.code == "STOP_MOVE_BLOCKED"
    assert err.value.message.startswith("That stop would risk ₹")
    assert err.value.message.endswith("on this trade; your limit is ₹500.")
    assert await stop_rows(conn, world) == [before]
    [still] = await world["svc"].positions(world["user"])
    assert still.stop_price == D("1990") and still.protected
    # Rule 6: the refusal is on the trail, with both figures and the verdict.
    row = (
        await run(
            conn,
            "select inputs from audit_events where user_id = :u and action = 'stop.move_refused'",
            u=world["user"],
        )
    )[0]
    assert row.inputs["verdict"] == "refused"
    assert row.inputs["reason_code"] == "STOP_MOVE_BLOCKED"
    assert D(row.inputs["from"]) == D("1990") and row.inputs["direction"] == "widened"
    assert row.inputs["previous_at_risk_paise"] == view.loss_at_stop_paise
    assert row.inputs["at_risk_paise"] > 50_000
    assert "stop.moved" not in await audit_actions(conn, world)


async def test_a_refused_widen_stores_its_risk_rows(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    placed = await place(world)
    q = "select phase, passed, results from risk_checks where trade_card_id = :c"
    before = len(await run(conn, q, c=placed.card_id))
    with pytest.raises(TradeRefusal):
        await world["svc"].move_stop(world["user"], world["symbol"], D("1960"))
    every = await run(conn, q, c=placed.card_id)
    assert len(every) == before + 2
    # Same transaction, same created_at: told apart by verdict, not by order.
    rows = [r for r in every if not r.passed]
    assert sorted(r.phase for r in rows) == ["card_build", "pre_send"]
    codes = {c["reason_code"] for r in rows for c in r.results if not c["passed"]}
    assert "OVER_PER_TRADE_LIMIT" in codes


async def test_a_stale_price_refuses_a_widen_but_not_a_tighten(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 11 cuts both ways: fail closed for more risk, never for less."""
    await place(world, risk_paise=20_000)
    await make_prices_stale(conn, world)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].move_stop(world["user"], world["symbol"], D("1985"))
    assert err.value.code == "STOP_MOVE_BLOCKED"
    assert "closer to the price" in err.value.message
    moved = await world["svc"].move_stop(world["user"], world["symbol"], D("1995"))
    assert moved.direction == "tightened"


async def test_a_moved_stop_records_both_figures_and_the_verdict(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)
    moved = await world["svc"].move_stop(world["user"], world["symbol"], D("1995"))
    row = (
        await run(
            conn,
            "select inputs from audit_events where user_id = :u and action = 'stop.moved'",
            u=world["user"],
        )
    )[0]
    assert D(row.inputs["from"]) == D("1990") and D(row.inputs["to"]) == D("1995")
    assert row.inputs["verdict"] == "passed" and row.inputs["direction"] == "tightened"
    assert row.inputs["at_risk_paise"] == moved.at_risk_paise
    assert row.inputs["previous_at_risk_paise"] == moved.previous_at_risk_paise


async def test_a_stop_on_the_wrong_side_is_refused_and_the_old_stop_stays(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)
    before = await stop_rows(conn, world)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].move_stop(world["user"], world["symbol"], D("2005"))
    assert err.value.code == "STOP_ON_WRONG_SIDE"
    assert "below the price" in err.value.message and "not moved" in err.value.message
    assert await stop_rows(conn, world) == before
    [view] = await world["svc"].positions(world["user"])
    assert view.protected and view.stop_price == D("1990")


async def test_a_stop_past_the_forced_close_is_refused(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """A stop the forced close would beat to it protects nothing."""
    await place(world)
    [view] = await world["svc"].positions(world["user"])
    assert view.liquidation_price is not None
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].move_stop(
            world["user"], world["symbol"], view.liquidation_price - D("1")
        )
    assert err.value.code == "STOP_PAST_FORCED_CLOSE"
    [still] = await stop_rows(conn, world)
    assert still.stop_price == D("1990")


async def test_a_stale_price_never_blocks_a_stop_move(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 11, explicitly. Checked against the last mark it has, and allowed."""
    await place(world)
    await make_prices_stale(conn, world)
    moved = await world["svc"].move_stop(world["user"], world["symbol"], D("1996"))
    assert moved.stop_price == D("1996")
    [row] = await stop_rows(conn, world)
    assert row.stop_price == D("1996")


async def test_a_stop_move_runs_the_risk_engine(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    placed = await place(world)
    q = "select phase, results from risk_checks where trade_card_id = :c"
    before = len(await run(conn, q, c=placed.card_id))
    await world["svc"].move_stop(world["user"], world["symbol"], D("1995"))
    rows = await run(conn, q, c=placed.card_id)
    assert len(rows) == before + 2
    closer = [r.phase for r in rows if r.results[0]["name"] == "stop_closer_never_blocked"]
    assert sorted(closer) == ["card_build", "pre_send"]


async def test_the_same_stop_is_not_a_move(conn: AsyncConnection, world: dict[str, Any]) -> None:
    await place(world)
    moved = await world["svc"].move_stop(world["user"], world["symbol"], D("1990"))
    assert moved.direction == "unchanged"
    assert "stop.moved" not in await audit_actions(conn, world)


async def test_a_stop_move_survives_a_restart(conn: AsyncConnection, world: dict[str, Any]) -> None:
    await place(world)
    await world["svc"].move_stop(world["user"], world["symbol"], D("1995"))
    fresh = restarted(world, conn)
    [view] = await fresh.positions(world["user"])
    assert view.stop_price == D("1995")
    again = await fresh.move_stop(world["user"], world["symbol"], D("1996"))
    assert again.previous_stop_price == D("1995")


# ----------------------------------------------------------------------
# the stop preview: the move's figures and verdict, nothing written
# ----------------------------------------------------------------------


async def trail(conn: AsyncConnection, w: dict[str, Any]) -> tuple[int, int, list[Any]]:
    audits = await run(
        conn, "select count(*) as n from audit_events where user_id = :u", u=w["user"]
    )
    checks = await run(
        conn, "select count(*) as n from risk_checks where user_id = :u", u=w["user"]
    )
    return int(audits[0].n), int(checks[0].n), await stop_rows(conn, w)


async def test_the_stop_preview_is_the_moves_own_figures_and_writes_nothing(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world, risk_paise=20_000)
    before = await trail(conn, world)
    preview = await world["svc"].stop_preview(world["user"], world["symbol"], D("1985"))
    assert await trail(conn, world) == before  # no audit row, no risk row, the stop unmoved
    assert preview.allowed and preview.refusal is None and preview.direction == "widened"
    moved = await world["svc"].move_stop(world["user"], world["symbol"], D("1985"))
    assert preview.at_risk_paise == moved.at_risk_paise
    assert preview.previous_at_risk_paise == moved.previous_at_risk_paise
    assert preview.loss_at_stop_paise == moved.loss_at_stop_paise


async def test_the_stop_preview_gives_the_refusal_the_move_would(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)  # Rs 500 at risk, the whole per-trade limit
    [view] = await world["svc"].positions(world["user"])
    wider = (view.liquidation_price or D("1900")) + D("5")
    before = await trail(conn, world)
    preview = await world["svc"].stop_preview(world["user"], world["symbol"], wider)
    assert await trail(conn, world) == before
    assert not preview.allowed and preview.refusal_code == "STOP_MOVE_BLOCKED"
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].move_stop(world["user"], world["symbol"], wider)
    assert preview.refusal == err.value.message


async def test_the_stop_preview_refuses_the_wrong_side_and_the_forced_close(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await place(world)
    [view] = await world["svc"].positions(world["user"])
    assert view.liquidation_price is not None
    wrong = await world["svc"].stop_preview(world["user"], world["symbol"], D("2005"))
    assert not wrong.allowed and wrong.refusal_code == "STOP_ON_WRONG_SIDE"
    past = await world["svc"].stop_preview(
        world["user"], world["symbol"], view.liquidation_price - D("1")
    )
    assert not past.allowed and past.refusal_code == "STOP_PAST_FORCED_CLOSE"
    same = await world["svc"].stop_preview(world["user"], world["symbol"], D("1990"))
    assert same.allowed and same.direction == "unchanged"


async def test_could_make_is_the_stop_formula_at_the_target(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """gain_at_target_paise: net of both fees, GST and funding, as the stop's figure is."""
    from fortitude_engine.risk.stoprisk import loss_at_stop_paise

    await place(world, target=D("2020"))
    [view] = await world["svc"].positions(world["user"])
    assert view.target_price == D("2020") and view.gain_at_target_paise is not None
    specs = await world["svc"]._specs(conn)
    spec = specs[world["instr"]]
    expected = -int(
        loss_at_stop_paise(
            side="long",
            contracts=view.contracts,
            entry=view.average_entry,
            stop=D("2020"),
            spec=spec,
            hold_days=D(1),
            funding_rate=D("0.0001"),
            fx_rate=D(84),
        )
    )
    assert view.gain_at_target_paise == expected > 0
    # Costs come off: less than the bare price move to the target.
    gross = (D("2020") - view.average_entry) * spec.contract_value * view.contracts * 84 * 100
    assert view.gain_at_target_paise < gross


# ----------------------------------------------------------------------
# cancel an entry that has not filled
# ----------------------------------------------------------------------


async def resting(w: dict[str, Any]) -> Any:
    """A limit he set below the market, so it rests unfilled."""
    return await place(w, entry=D("1980"), stop=D("1970"))


async def test_cancelling_a_resting_entry_leaves_no_orphan(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    placed = await resting(world)
    assert placed.filled_contracts == 0

    done = await world["svc"].cancel_entry(world["user"], placed.entry_order_id)

    assert done.filled_contracts == 0
    rows = {
        r.role: r
        for r in await run(
            conn,
            "select role, state, state_reason from orders where user_id = :u",
            u=world["user"],
        )
    }
    assert rows["entry"].state == "cancelled"
    assert rows["entry"].state_reason == "CANCELLED_BY_TRADER"
    assert all(r.state not in ("sent", "approved") for r in rows.values())
    assert not await world["svc"].positions(world["user"])
    assert "order.transition" in await audit_actions(conn, world)


async def test_a_stale_price_never_blocks_a_cancel(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 11, explicitly."""
    placed = await resting(world)
    await make_prices_stale(conn, world)
    done = await world["svc"].cancel_entry(world["user"], placed.entry_order_id)
    assert done.client_order_id == placed.entry_order_id
    state = (
        await run(
            conn, "select state from orders where client_order_id = :c", c=placed.entry_order_id
        )
    )[0].state
    assert state == "cancelled"


async def test_a_filled_entry_cannot_be_cancelled_and_he_is_told_why(
    world: dict[str, Any],
) -> None:
    placed = await place(world)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].cancel_entry(world["user"], placed.entry_order_id)
    assert err.value.code == "ALREADY_FILLED"
    assert "protected by its stop" in err.value.message


async def test_a_stop_cannot_be_cancelled_through_the_entry_route(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    """Rule 2: there is no route that removes a stop."""
    await place(world)
    [stop] = await stop_rows(conn, world)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].cancel_entry(world["user"], stop.client_order_id)
    assert err.value.code == "UNKNOWN_ORDER"
    [still] = await stop_rows(conn, world)
    assert still.state == stop.state


async def test_another_traders_order_is_not_found(
    conn: AsyncConnection, world: dict[str, Any], seed: dict[str, UUID]
) -> None:
    placed = await resting(world)
    other = (
        await run(
            conn,
            "insert into users (display_name, phone_e164) values ('other', '+919999000111') "
            "returning id",
        )
    )[0].id
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].cancel_entry(other, placed.entry_order_id)
    assert err.value.code == "UNKNOWN_ORDER"
