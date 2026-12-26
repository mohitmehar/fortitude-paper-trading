"""What the engine process runs, without a database or a network."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from fortitude_core.config import Settings
from fortitude_engine.marketdata.jobs import JOBS
from fortitude_engine.runtime import (
    CONSECUTIVE_FAILURES_BEFORE_ESCALATING,
    build_components,
    periodic,
)


def settings(**env: str) -> Settings:
    return Settings(
        {
            "SERVICE_NAME": "engine",
            "DATABASE_URL_SYSTEM": "postgresql+psycopg://u:p@localhost/db",
            "MARKET_DATA_HOST": "production",
            **env,
        }
    )


class _Trading:
    async def poll_sessions(self) -> int:
        return 0

    async def reconcile_sessions(self) -> int:
        return 0


def test_the_engine_runs_the_fast_feeds_the_stop_watcher_and_the_reconciler() -> None:
    parts = build_components(settings(), object(), _Trading())  # type: ignore[arg-type]
    names = [c.name for c in parts]
    assert names == [
        "ingest:marketdata.prices",
        "ingest:marketdata.orderbooks",
        "ingest:marketdata.candles_recent",
        "stop_watcher",
        "reconciler",
        "heartbeat",
    ]
    # The slow jobs are the worker's, so nothing runs in both places.
    engine_kinds = {n.removeprefix("ingest:") for n in names if n.startswith("ingest:")}
    assert engine_kinds == {k for k, spec in JOBS.items() if spec.home == "engine"}


async def test_a_finished_stop_pass_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    beats: list[str] = []

    async def beat(engine: Any, service: str, detail: Any, **_: Any) -> None:
        beats.append(service)
        stop.set()

    monkeypatch.setattr("fortitude_engine.runtime._beat", beat)
    stop = asyncio.Event()
    parts = build_components(settings(), object(), _Trading())  # type: ignore[arg-type]
    watcher = next(c for c in parts if c.name == "stop_watcher")
    await asyncio.wait_for(watcher.run(stop), 5)
    assert beats == ["stop_watcher"]


def test_the_strategy_loop_runs_only_while_the_setting_is_on() -> None:
    on = settings(STRATEGY_RUNS_ENABLED="true")
    names = [c.name for c in build_components(on, object(), _Trading())]  # type: ignore[arg-type]
    assert names.index("strategy_signals") == names.index("heartbeat") - 1


def test_reading_the_production_host_does_not_enable_trading() -> None:
    s = settings()
    assert s.market_data_env == "live"  # which host the prices come from
    assert s.is_live is False  # whether anything can trade: it cannot


async def test_a_loop_survives_a_few_bad_passes_and_escalates_after_too_many() -> None:
    calls = 0

    async def body() -> Any:
        nonlocal calls
        calls += 1
        raise ConnectionError("the database went away")

    stop = asyncio.Event()
    run = periodic("t", body, every=0.0)
    with pytest.raises(ConnectionError):
        await run(stop)
    assert calls == CONSECUTIVE_FAILURES_BEFORE_ESCALATING

    calls = 0

    async def recovers() -> Any:
        nonlocal calls
        calls += 1
        if calls < CONSECUTIVE_FAILURES_BEFORE_ESCALATING:
            raise ConnectionError("blip")
        if calls > CONSECUTIVE_FAILURES_BEFORE_ESCALATING + 2:
            stop.set()

    stop = asyncio.Event()
    await periodic("t", recovers, every=0.0)(stop)  # the blips never reached the supervisor
