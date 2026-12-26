"""A switched-on run trades on paper, and only as it was told to (ADR 0015).

Real Postgres, one rolled-back transaction per test, the real trade service.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from pg_world import card, move_price, restarted, run
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_engine.testing import START
from fortitude_engine.trading.models import TradeRefusal
from fortitude_engine.trading.runs import wait_until
from fortitude_engine.trading.strategy_runs import StrategyRunner

pytestmark = pytest.mark.db
D = Decimal


async def switch_on(
    conn: AsyncConnection,
    w: dict[str, Any],
    *,
    approval: str = "automatic",
    timeframe: str = "1h",
    mandate: dict[str, Any] | None = None,
    signed: bool = True,
    **limits: Any,
) -> UUID:
    """A catalogue strategy, its limits, its run and the mandate he signed."""
    cat = (
        await run(
            conn,
            "insert into strategy_catalogue (slug, version, name, one_liner, spec) values "
            "(:s, 1, 'Test trend', 'x', cast(:spec as jsonb)) returning id",
            s=f"t-{uuid4().hex[:8]}",
            spec=json.dumps({"timeframe": timeframe}),
        )
    )[0].id
    run_id = uuid4()
    values = {
        "budget": 2_500_000,
        "per_trade": 200,
        "daily": 500,
        "total": 1500,
        "lev": 5,
        "trades": 5,
        **limits,
    }
    lim = (
        await run(
            conn,
            "insert into risk_limits (user_id, scope, scope_id, budget_paise, per_trade_loss_bps, "
            "daily_loss_bps, total_loss_bps, max_leverage, max_trades_per_day, signed_at) values "
            "(:u, 'strategy_run', :r, :budget, :per_trade, :daily, :total, :lev, :trades, :t) "
            "returning id",
            u=w["user"],
            r=run_id,
            t=START,
            **values,
        )
    )[0].id
    await run(
        conn,
        "insert into strategy_runs (id, user_id, catalogue_id, instrument_id, mode, approval_mode, "
        "risk_limits_id, started_at) values (:id, :u, :c, :i, 'paper', :a, :l, :t)",
        id=run_id,
        u=w["user"],
        c=cat,
        i=w["instr"],
        a=approval,
        l=lim,
        t=START - timedelta(days=1),
    )
    if signed:
        body = {"approval": approval, "max_leverage": "5", **(mandate or {})}
        await run(
            conn,
            "insert into mandates (user_id, strategy_run_id, body, status, signed_at, signed_via) "
            "values (:u, :r, cast(:b as jsonb), 'signed', :t, 'app_tap')",
            u=w["user"],
            r=run_id,
            b=json.dumps(body),
            t=START,
        )
    return run_id


async def signal(
    conn: AsyncConnection, w: dict[str, Any], run_id: UUID, kind: str = "entry", **kw: Any
) -> UUID:
    now = w["clock"].now
    v: dict[str, Any] = {
        "side": "long",
        "stop": D("1") if kind == "entry" else None,
        "target": None,
        "risk": None,
        "exit": None if kind == "entry" else "signal",
        "decided": now,
        "bar": now - timedelta(hours=1),
        **kw,
    }
    rows = await run(
        conn,
        "insert into strategy_signals (user_id, run_id, instrument_id, case_id, case_label, kind, "
        "side, stop_pct, target_pct, risk_paise, exit_reason, bar_ts, decided_at) values "
        "(:u, :r, :i, 'a', 'Trend', :k, :side, :stop, :target, :risk, :exit, :bar, :decided) "
        "returning id",
        u=w["user"],
        r=run_id,
        i=w["instr"],
        k=kind,
        **v,
    )
    return UUID(str(rows[0].id))


async def state(conn: AsyncConnection, signal_id: UUID) -> Any:
    return (await run(conn, "select * from strategy_signals where id = :i", i=signal_id))[0]


async def entries(conn: AsyncConnection, w: dict[str, Any]) -> list[Any]:
    rows: list[Any] = await run(
        conn,
        "select * from orders where user_id = :u and role = 'entry' and state not in "
        "('rejected', 'checked')",
        u=w["user"],
    )
    return rows


async def position(conn: AsyncConnection, w: dict[str, Any]) -> Any:
    rows = await run(
        conn, "select * from positions where user_id = :u order by opened_at desc", u=w["user"]
    )
    return rows[0] if rows else None


async def later(
    conn: AsyncConnection, w: dict[str, Any], price: str = "2000.50", **by: Any
) -> None:
    w["clock"].advance(**by)
    await move_price(conn, w, price)
    await run(
        conn,
        "update service_heartbeats set beat_at = :t where service = :s",
        t=w["clock"].now,
        s=f"feed:{w['symbol']}",
    )


async def test_automatic_places_one_trade_with_the_strategys_stop_and_no_target(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world)
    sid = await signal(conn, world, run_id)
    assert await StrategyRunner(world["svc"]).run_pass() == 1

    s = await state(conn, sid)
    assert (s.status, s.reason_code) == ("placed", None), s.note
    p = await position(conn, world)
    assert (p.owner_kind, p.owner_id) == ("strategy_run", run_id)
    c = (await run(conn, "select * from trade_cards where id = :c", c=s.trade_card_id))[0]
    assert (c.source_kind, c.source_ref_id, c.owner_id) == ("strategy", sid, run_id)
    assert c.approval_kind == "mandate" and c.approval_ref is not None
    (receipt,) = await run(
        conn, "select * from intent_receipts where trade_card_id = :c", c=s.trade_card_id
    )
    assert (receipt.approval_kind, receipt.approval_ref) == ("mandate", c.approval_ref)
    roles = {
        r.role: r
        for r in await run(conn, "select * from orders where user_id = :u", u=world["user"])
    }
    assert set(roles) == {"entry", "stop"}, "a strategy without a target gets none"
    stop = roles["stop"].stop_price
    assert abs(stop / D("2000.5") - D("0.99")) < D("0.0005")
    phases = {
        r.phase
        for r in await run(
            conn, "select phase from risk_checks where trade_card_id = :c", c=s.trade_card_id
        )
    }
    assert phases == {"card_build", "pre_send"}


async def test_the_same_signal_is_never_acted_on_twice(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world)
    await signal(conn, world, run_id)
    await StrategyRunner(world["svc"]).run_pass()
    assert await StrategyRunner(world["svc"]).run_pass() == 0
    assert await StrategyRunner(restarted(world, conn)).run_pass() == 0
    assert len(await entries(conn, world)) == 1


async def test_the_loss_is_the_smallest_of_the_limits(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world, per_trade=100)  # 1% of 25,000 rupees = 250 rupees
    sid = await signal(conn, world, run_id, risk=20_000)
    await StrategyRunner(world["svc"]).run_pass()
    s = await state(conn, sid)
    c = (
        await run(conn, "select max_loss_paise from trade_cards where id = :c", c=s.trade_card_id)
    )[0]
    assert 0 < c.max_loss_paise <= 20_000


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("update strategy_runs set status = 'paused' where id = :r", "NOT_RUNNING"),
        ("update strategy_runs set expires_at = :t where id = :r", "NOT_RUNNING"),
        (
            "update mandates set status = 'superseded', signed_at = null, signed_via = null "
            "where strategy_run_id = :r",
            "NO_MANDATE",
        ),
        ("update mandates set expires_at = :t where strategy_run_id = :r", "NO_MANDATE"),
        (
            'update mandates set body = \'{"approval": "confirm_each"}\' '
            "where strategy_run_id = :r",
            "NO_MANDATE",
        ),
        (
            "insert into kill_switches (scope, user_id, engaged, reason, engaged_by, engaged_at) "
            "select 'user', user_id, true, 'x', 'trader', :t from strategy_runs where id = :r",
            None,
        ),
    ],
)
async def test_automatic_is_refused(
    conn: AsyncConnection, world: dict[str, Any], change: str, code: str | None
) -> None:
    run_id = await switch_on(conn, world)
    sid = await signal(conn, world, run_id)
    params = {"r": run_id} | ({"t": START} if ":t" in change else {})
    await conn.execute(text(change), params)
    await StrategyRunner(world["svc"]).run_pass()
    s = await state(conn, sid)
    assert s.status == "skipped" and s.note.startswith("Skipped")
    assert code is None or s.reason_code == code
    assert not await entries(conn, world)


async def test_a_run_past_its_own_daily_loss_is_skipped(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world)
    await run(
        conn,
        "insert into positions (user_id, instrument_id, env, owner_kind, owner_id, "
        "size_contracts, avg_entry, opened_at, closed_at, realised_paise, exit_reason) values "
        "(:u, :i, 'paper', 'strategy_run', :r, 0, 2000, :t, :t, -200000, 'stop')",
        u=world["user"],
        i=world["instr"],
        r=run_id,
        t=START - timedelta(minutes=5),
    )
    sid = await signal(conn, world, run_id)
    await StrategyRunner(world["svc"]).run_pass()
    s = await state(conn, sid)
    assert s.status == "skipped" and "LOSS" in s.reason_code, s.reason_code
    assert not await entries(conn, world)


async def test_stale_prices_are_waited_out_until_it_is_too_late(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world)
    sid = await signal(conn, world, run_id)
    runner = StrategyRunner(world["svc"])
    world["clock"].advance(minutes=2)  # the price is now two minutes old
    assert await runner.run_pass() == 0
    assert (await state(conn, sid)).status == "pending"
    world["clock"].advance(minutes=9)
    assert await runner.run_pass() == 1
    s = await state(conn, sid)
    assert (s.status, s.reason_code) == ("skipped", "LATE")
    assert not await entries(conn, world)


async def test_ask_me_waits_alerts_and_places_on_his_slide(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world, approval="confirm_each")
    sid = await signal(conn, world, run_id)
    await StrategyRunner(world["svc"]).run_pass()
    s = await state(conn, sid)
    assert s.status == "waiting" and s.wait_until == START + timedelta(minutes=10)
    assert not await entries(conn, world)
    alert = (await run(conn, "select * from alerts where user_id = :u", u=world["user"]))[0]
    assert alert.kind == "strategy_signal" and alert.deep_link == f"/automate/review/{sid}"

    first = await world["svc"].review_signal(world["user"], sid)
    second = await world["svc"].review_signal(world["user"], sid)
    assert second.allowed, second.block_message
    with pytest.raises(TradeRefusal):  # the first card was withdrawn when he opened it again
        await world["svc"].place_order(world["user"], first.card_id)
    placed = await world["svc"].place_order(world["user"], second.card_id)
    assert placed.placed, placed.block_message
    assert (await state(conn, sid)).status == "placed"
    assert (await position(conn, world)).owner_id == run_id
    c = (await run(conn, "select approval_kind from trade_cards where id = :c", c=second.card_id))[
        0
    ]
    assert c.approval_kind == "tap"


async def test_a_card_is_refused_once_the_run_is_paused(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world, approval="confirm_each")
    sid = await signal(conn, world, run_id)
    await StrategyRunner(world["svc"]).run_pass()
    built = await world["svc"].review_signal(world["user"], sid)
    await run(conn, "update strategy_runs set status = 'paused' where id = :r", r=run_id)
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].place_order(world["user"], built.card_id)
    assert err.value.code == "RUN_NOT_RUNNING"


async def test_someone_elses_signal_is_not_found(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world, approval="confirm_each")
    sid = await signal(conn, world, run_id)
    await StrategyRunner(world["svc"]).run_pass()
    other = (
        await run(
            conn,
            "insert into users (display_name, phone_e164) values ('other', :p) returning id",
            p="9" + str(uuid4().int)[:9],
        )
    )[0].id
    await run(
        conn, "insert into paper_accounts (user_id, starting_paise) values (:u, 2500000)", u=other
    )
    with pytest.raises(TradeRefusal) as err:
        await world["svc"].review_signal(UUID(str(other)), sid)
    assert err.value.status == 404


async def test_an_unopened_signal_expires(conn: AsyncConnection, world: dict[str, Any]) -> None:
    run_id = await switch_on(conn, world, approval="confirm_each")
    sid = await signal(conn, world, run_id)
    runner = StrategyRunner(world["svc"])
    await runner.run_pass()
    await later(conn, world, minutes=11)
    await runner.run_pass()
    assert (await state(conn, sid)).status == "expired"


@pytest.mark.parametrize("why", ["running", "paused", "expired", "stop_pressed", "stale"])
async def test_an_exit_is_never_blocked(
    conn: AsyncConnection, world: dict[str, Any], why: str
) -> None:
    run_id = await switch_on(conn, world)
    await signal(conn, world, run_id)
    runner = StrategyRunner(world["svc"])
    await runner.run_pass()
    if why == "stale":
        world["clock"].advance(minutes=5)
    else:
        await later(conn, world, minutes=5)
    if why == "paused":
        await run(conn, "update strategy_runs set status = 'paused' where id = :r", r=run_id)
    if why == "expired":
        await run(conn, "update strategy_runs set expires_at = :t where id = :r", r=run_id, t=START)
    if why == "stop_pressed":
        await world["svc"].stop_everything(world["user"])
        assert (await position(conn, world)).closed_at is None, "STOP leaves the trade open"
    sid = await signal(conn, world, run_id, "exit")
    assert await runner.run_pass() == 1
    assert (await state(conn, sid)).status == "closed"
    p = await position(conn, world)
    assert p.closed_at is not None and p.exit_reason == "strategy"
    alerts = await run(conn, "select kind from alerts where user_id = :u", u=world["user"])
    assert "strategy_exit" in {a.kind for a in alerts}
    live = await run(
        conn,
        "select 1 from orders where user_id = :u and role = 'stop' and state = 'sent'",
        u=world["user"],
    )
    assert not live, "the stop goes with the trade"


async def test_an_exit_leaves_his_own_trade_alone(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world)
    mine = await card(world)
    await world["svc"].place_order(world["user"], mine.card_id)
    sid = await signal(conn, world, run_id, "exit")
    await StrategyRunner(world["svc"]).run_pass()
    assert (await state(conn, sid)).reason_code == "ALREADY_CLOSED"
    assert (await position(conn, world)).closed_at is None


async def test_a_manual_trade_blocks_the_strategy_until_it_is_closed(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world)
    mine = await card(world)
    await world["svc"].place_order(world["user"], mine.card_id)
    runner = StrategyRunner(world["svc"])
    blocked = await signal(conn, world, run_id)
    await runner.run_pass()
    assert (await state(conn, blocked)).status == "skipped"

    await world["svc"].close_position(world["user"], world["symbol"])
    await later(conn, world, hours=1)
    free = await signal(conn, world, run_id)
    await runner.run_pass()
    s = await state(conn, free)
    assert s.status == "placed", s.note


async def test_a_strategy_trade_blocks_his_own_until_it_is_closed(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world)
    await signal(conn, world, run_id)
    runner = StrategyRunner(world["svc"])
    await runner.run_pass()
    assert "WRONG_OWNER" in (await card(world)).block_codes
    await later(conn, world, hours=1)
    await signal(conn, world, run_id, "exit")
    await runner.run_pass()
    assert "WRONG_OWNER" not in (await card(world)).block_codes


async def test_stop_withdraws_what_is_waiting(conn: AsyncConnection, world: dict[str, Any]) -> None:
    run_id = await switch_on(conn, world, approval="confirm_each")
    sid = await signal(conn, world, run_id)
    await StrategyRunner(world["svc"]).run_pass()
    await world["svc"].stop_everything(world["user"])
    assert (await state(conn, sid)).status == "withdrawn"


async def test_resuming_after_stop_never_revives_a_run_he_switched_off(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    run_id = await switch_on(conn, world)
    await world["svc"].stop_everything(world["user"])
    await run(
        conn, "update strategy_runs set status = 'stopped' where id = :i returning id", i=run_id
    )
    with pytest.raises(TradeRefusal) as refused:
        await world["svc"].resume(world["user"], run_id)
    assert refused.value.code == "SWITCHED_OFF"
    now = await run(conn, "select status from strategy_runs where id = :i", i=run_id)
    assert now[0].status == "stopped"


async def test_the_owner_survives_a_restart(conn: AsyncConnection, world: dict[str, Any]) -> None:
    run_id = await switch_on(conn, world)
    await signal(conn, world, run_id)
    await StrategyRunner(world["svc"]).run_pass()
    await later(conn, world, hours=1)
    sid = await signal(conn, world, run_id, "exit")
    await StrategyRunner(restarted(world, conn)).run_pass()
    assert (await state(conn, sid)).status == "closed"


@pytest.mark.parametrize(
    ("at", "daily", "until"),
    [
        # 05:30 IST: the daily close, inside quiet hours -> 09:00 IST the same morning.
        (datetime(2026, 11, 25, 0, 0, tzinfo=UTC), True, datetime(2026, 11, 25, 3, 30, tzinfo=UTC)),
        # 23:30 IST -> 09:00 IST the next morning.
        (
            datetime(2026, 11, 25, 18, 0, tzinfo=UTC),
            False,
            datetime(2026, 11, 26, 3, 30, tzinfo=UTC),
        ),
        # Midday: a card's own life.
        (
            datetime(2026, 11, 25, 6, 30, tzinfo=UTC),
            False,
            datetime(2026, 11, 25, 6, 40, tzinfo=UTC),
        ),
    ],
)
def test_how_long_a_signal_waits(at: datetime, daily: bool, until: datetime) -> None:
    assert wait_until(at, daily=daily) == until
