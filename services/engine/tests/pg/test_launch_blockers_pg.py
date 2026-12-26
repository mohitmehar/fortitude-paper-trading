"""The four faults the pre-launch audit of 25 Dec 2026 reproduced, each pinned.

One trader stuck must not stop anyone else; a stop-out must arm the guards; an
unlisted market must not hide the trade in it; a practice reset must start the
total loss limit again.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from pg_world import card, move_price, restarted, run
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from fortitude_core.db import as_trade_writer
from fortitude_engine.testing import START, FakeClock
from fortitude_engine.trading.models import TradeRefusal
from fortitude_engine.trading.service import TradeHost, TradeService, _DbSequencer

pytestmark = pytest.mark.db
D = Decimal


# ----------------------------------------------------------------------
# one stuck trader
# ----------------------------------------------------------------------
class RolledBack:
    """A real connection per call, as in the engine, and nothing kept."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    def reader(self, user_id: UUID) -> Any:
        return self.writer()

    @asynccontextmanager
    async def writer(self) -> AsyncIterator[AsyncConnection]:
        async with as_trade_writer(self.engine) as conn:
            try:
                yield conn
            finally:
                await conn.rollback()


@pytest.fixture
async def engine(pg: dict[str, str]) -> AsyncIterator[AsyncEngine]:
    made = create_async_engine(pg["system"], pool_size=5)
    yield made
    await made.dispose()


async def test_a_stuck_trader_does_not_hold_up_another(engine: AsyncEngine) -> None:
    """The deadlock's effect: one trader's wait used to be everybody's.

    Someone holds the first trader's lock, and the first trader's close waits
    behind it. The second trader's close has to run straight through.
    """
    svc = TradeService(RolledBack(engine), env="testnet", clock=FakeClock(), host=TradeHost())
    stuck, other = uuid4(), uuid4()
    async with engine.connect() as holder:
        await svc._lock_trader(holder, stuck)
        waiting = asyncio.create_task(svc.close_position(stuck, "NONE"))
        await asyncio.sleep(0.5)
        assert not waiting.done()
        with pytest.raises(TradeRefusal):  # answered: this trader holds nothing to close
            await asyncio.wait_for(svc.close_position(other, "NONE"), 5)
        await holder.rollback()
    with pytest.raises(TradeRefusal):
        await asyncio.wait_for(waiting, 5)


async def test_a_trade_transaction_cannot_wait_for_ever(engine: AsyncEngine) -> None:
    async with as_trade_writer(engine) as conn:
        for name in ("lock_timeout", "statement_timeout", "idle_in_transaction_session_timeout"):
            assert (await run(conn, f"show {name}"))[0][0] not in ("0", "")
    async with engine.connect() as conn:  # and the limits do not leak into the pool
        assert (await run(conn, "show lock_timeout"))[0][0] == "0"


async def test_a_trader_stuck_in_a_pass_is_left_behind_and_rebuilt(
    conn: AsyncConnection, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    svc: TradeService = world["svc"]
    placed = await svc.place_order(world["user"], (await card(world)).card_id)
    assert placed.placed
    svc.trader_pass_seconds = 0.2

    async def never(session: Any) -> None:
        await asyncio.sleep(60)

    with monkeypatch.context() as m:
        m.setattr(svc, "_advance", never)
        assert await asyncio.wait_for(svc.poll_sessions(), 5) == 0
        assert await asyncio.wait_for(svc.reconcile_sessions(), 5) == 0
    assert world["user"] not in svc.host.sessions

    svc.trader_pass_seconds = 20.0
    await move_price(conn, world, "1985")
    assert await svc.poll_sessions() == 1  # rebuilt, and the stop still fires
    assert await svc.positions(world["user"]) == []


async def test_two_traders_minting_at_once_never_share_an_id(conn: AsyncConnection) -> None:
    """The first trader's id is not in ``orders`` until commit, so the second cannot read it."""
    sequencer, day = _DbSequencer(), date(2031, 1, 1)
    await sequencer.prime(conn, day)
    first = sequencer.next_counter(day)
    await sequencer.prime(conn, day)
    assert sequencer.next_counter(day) == first + 1


# ----------------------------------------------------------------------
# the guards after a stop (K2)
# ----------------------------------------------------------------------
async def _price(conn: AsyncConnection, w: dict[str, Any], price: str) -> None:
    w["clock"].advance(1)  # one book per market per instant
    await move_price(conn, w, price)


async def _stopped_out(conn: AsyncConnection, w: dict[str, Any]) -> None:
    await _price(conn, w, "2000.50")
    placed = await w["svc"].place_order(w["user"], (await card(w, risk_paise=10_000)).card_id)
    assert placed.placed, placed.block_message
    await _price(conn, w, "1985")
    await w["svc"].poll_sessions()
    assert await w["svc"].positions(w["user"]) == []
    await _price(conn, w, "2000.50")


async def _guards(conn: AsyncConnection, w: dict[str, Any]) -> list[Any]:
    return await run(
        conn,
        "select trading_day, last_stop_at, stopouts_today from guard_state where user_id = :u",
        u=w["user"],
    )


async def test_a_stop_out_starts_the_cooldown_and_the_second_ends_the_day(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    await _stopped_out(conn, world)
    assert [g.stopouts_today for g in await _guards(conn, world)] == [1]
    refused = await card(world, risk_paise=10_000)
    assert not refused.allowed and "COOLDOWN" in "".join(refused.block_codes)

    world["clock"].advance(31 * 60)
    await _stopped_out(conn, world)
    assert [g.stopouts_today for g in await _guards(conn, world)] == [2]
    world["clock"].advance(31 * 60)
    await _price(conn, world, "2000.50")
    refused = await card(world, risk_paise=10_000)
    assert "TOO_MANY_STOPOUTS" in refused.block_codes


async def test_a_stop_out_on_another_market_counts_towards_the_day(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    other = (
        await run(
            conn,
            "insert into instruments (venue, env, symbol, product_id, display_name, "
            "contract_value, quoting_asset, settling_asset, tick_size, min_size_contracts, "
            "maker_fee_rate, taker_fee_rate, max_leverage_venue, funding_interval_hours, "
            "market_hours_profile, listed) select venue, env, symbol || 'B', product_id + 1, "
            "'Silver', contract_value, quoting_asset, settling_asset, tick_size, "
            "min_size_contracts, maker_fee_rate, taker_fee_rate, max_leverage_venue, "
            "funding_interval_hours, market_hours_profile, false "
            "from instruments where id = :i returning id",
            i=world["instr"],
        )
    )[0].id
    await run(
        conn,
        "insert into guard_state (user_id, instrument_id, trading_day, last_stop_at, "
        "stopouts_today) values (:u, :i, :d, :t, 2)",
        u=world["user"],
        i=other,
        d=START.date(),
        t=START - timedelta(hours=1),
    )
    refused = await card(world)
    assert "TOO_MANY_STOPOUTS" in refused.block_codes
    assert "COOLDOWN" not in "".join(refused.block_codes)  # that is the other market's


async def test_closing_by_hand_at_a_loss_is_not_a_stop_out(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    placed = await world["svc"].place_order(world["user"], (await card(world)).card_id)
    assert placed.placed
    await move_price(conn, world, "1995")
    closed = await world["svc"].close_position(world["user"], world["symbol"])
    assert closed.result_paise < 0
    assert await _guards(conn, world) == []


# ----------------------------------------------------------------------
# a trade in a market that was unlisted
# ----------------------------------------------------------------------
async def test_an_open_trade_stays_on_screen_when_its_market_is_unlisted(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    svc: TradeService = world["svc"]
    assert (await svc.place_order(world["user"], (await card(world)).card_id)).placed
    before = await svc.positions(world["user"])
    await run(conn, "update instruments set listed = false where id = :i", i=world["instr"])

    for service in (svc, restarted(world, conn)):
        assert await service.positions(world["user"]) == before
        assert {o.symbol for o in await service.orders(world["user"], 10)} == {world["symbol"]}
    closed = await svc.close_position(world["user"], world["symbol"])
    assert closed.still_open == 0


# ----------------------------------------------------------------------
# the total loss limit and a practice reset
# ----------------------------------------------------------------------
async def test_a_practice_reset_starts_the_total_loss_limit_again(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    svc: TradeService = world["svc"]
    assert (await svc.place_order(world["user"], (await card(world)).card_id)).placed
    await svc.close_position(world["user"], world["symbol"])
    await run(
        conn,
        "update positions set realised_paise = -360000, opened_at = opened_at - interval '9 days', "
        "closed_at = closed_at - interval '9 days' where user_id = :u",
        u=world["user"],
    )
    assert "TOTAL_LOSS_LIMIT" in (await card(world)).block_codes

    await svc.reset_account(world["user"], 2_500_000)
    after = await card(world)
    assert after.allowed, after.block_message


async def test_a_practice_reset_does_not_clear_the_days_losses(
    conn: AsyncConnection, world: dict[str, Any]
) -> None:
    svc: TradeService = world["svc"]
    assert (await svc.place_order(world["user"], (await card(world)).card_id)).placed
    await svc.close_position(world["user"], world["symbol"])
    await run(
        conn,
        "update positions set realised_paise = -120000 where user_id = :u",
        u=world["user"],
    )
    await svc.reset_account(world["user"], 2_500_000)
    assert "DAILY_LOSS_LIMIT" in (await card(world)).block_codes
