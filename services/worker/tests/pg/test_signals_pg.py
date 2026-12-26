"""The signal store against real Postgres: what it reads, and that a pass is written once."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.pg import capability
from fortitude_worker.pg.signals import LiveRun, NewSignal, PgSignalStore

pytestmark = pytest.mark.db
BAR = datetime(2026, 12, 1, tzinfo=UTC)
NOW = BAR + timedelta(days=1, minutes=1)


async def seed_run(engine: AsyncEngine, status: str = "running") -> UUID:
    async with as_system(engine) as conn:

        async def one(sql: str, **p: object) -> UUID:
            return UUID(str((await conn.execute(text(sql), p)).scalar_one()))

        user = await one(
            "insert into users (display_name, phone_e164) values ('sig', :p) returning id",
            p="9" + str(uuid4().int)[:9],
        )
        instrument = await one(
            "insert into instruments (venue, env, symbol, product_id, display_name, "
            "contract_value, quoting_asset, settling_asset, tick_size, min_size_contracts, "
            "maker_fee_rate, taker_fee_rate, max_leverage_venue, funding_interval_hours, "
            "market_hours_profile, listed) values ('delta_india', 'testnet', :s, :p, 'Gold', "
            "0.01, 'USD', 'USD', 0.05, 1, 0.0002, 0.0005, 20, 8, 'gold_24x5', false) returning id",
            s=f"SIG{uuid4().hex[:8].upper()}",
            p=uuid4().int % 2_000_000_000,
        )
        catalogue = await one(
            "insert into strategy_catalogue (slug, version, name, one_liner, spec) "
            "values (:s, 1, 'Trend', 'x', cast(:j as jsonb)) returning id",
            s=f"sig-{uuid4().hex[:8]}",
            j=json.dumps({"instrument": "NOWHERE", "timeframe": "1d"}),
        )
        limits = await one(
            "insert into risk_limits (user_id, scope, budget_paise) "
            "values (:u, 'account', 100000) returning id",
            u=user,
        )
        return await one(
            "insert into strategy_runs (user_id, catalogue_id, instrument_id, mode, status, "
            "risk_limits_id) values (:u, :c, :i, 'paper', :s, :l) returning id",
            u=user,
            c=catalogue,
            i=instrument,
            s=status,
            l=limits,
        )


async def find(store: PgSignalStore, run_id: UUID) -> LiveRun | None:
    return next((r for r in await store.runs() if r.id == run_id), None)


async def finish(engine: AsyncEngine, run_id: UUID) -> None:
    async with as_system(engine) as conn:
        await conn.execute(
            text("update strategy_runs set status = 'stopped' where id = :r"), {"r": run_id}
        )


def entry() -> NewSignal:
    return NewSignal("a", "Trend", "entry", "long", BAR, NOW, stop_pct=Decimal("2.5"))


async def test_the_schema_is_there(engine: AsyncEngine) -> None:
    await capability.require(engine, "strategy_signals")


async def test_a_pass_is_written_once_and_read_back(engine: AsyncEngine) -> None:
    run_id = await seed_run(engine)
    store = PgSignalStore(engine)
    try:
        run = await find(store, run_id)
        assert run is not None and run.last_bar_ts is None and not run.is_rule

        async def save(r: LiveRun) -> bool:
            return await store.save(
                r, now=NOW, last_bar_ts=BAR, armed={"a": False}, signals=[entry()], withdraw=None
            )

        assert await save(run)
        assert not await save(run), "a second worker on the same candle writes nothing"
        again = await find(store, run_id)
        assert again is not None
        assert (again.last_bar_ts, again.armed) == (BAR, {"a": False})
        assert (again.waiting_case, again.waiting_bar_ts) == ("a", BAR)

        await store.save(
            again,
            now=NOW,
            last_bar_ts=BAR + timedelta(days=1),
            armed={},
            signals=[],
            withdraw="Withdrawn.",
        )
        last = await find(store, run_id)
        assert last is not None and last.waiting_case is None
    finally:
        await finish(engine, run_id)


async def test_a_problem_does_not_touch_the_latch(engine: AsyncEngine) -> None:
    run_id = await seed_run(engine)
    store = PgSignalStore(engine)
    try:
        run = await find(store, run_id)
        assert run is not None
        await store.problem(run, now=NOW, problem="No data.")
        after = await find(store, run_id)
        assert after == replace(run)
    finally:
        await finish(engine, run_id)


@pytest.mark.parametrize(("status", "read"), [("paused", True), ("stopped", False)])
async def test_a_stopped_run_with_nothing_open_is_left_alone(
    engine: AsyncEngine, status: str, read: bool
) -> None:
    run_id = await seed_run(engine, status)
    try:
        assert (await find(PgSignalStore(engine), run_id) is not None) is read
    finally:
        await finish(engine, run_id)


async def test_an_unknown_market_has_no_closed_candle(engine: AsyncEngine) -> None:
    assert await PgSignalStore(engine).newest_closed("NOWHERE", "1d") is None
