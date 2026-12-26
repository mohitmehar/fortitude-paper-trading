"""What the engine process actually runs.

``python -m fortitude_engine`` used to start a health check. This is the rest of
it: the loops that keep prices flowing, stops firing and the paper account
true, each as its own supervised component (see :mod:`fortitude_engine.supervisor`
for the isolation guarantee).

- ``ingest:marketdata.*``: the fast market-data jobs (prices, order books), each at
  the interval its ``JobSpec`` carries from config.
- ``stop_watcher``: advances every exposed paper session so a crossed stop fires;
  its first pass also recovers sessions after a restart.
- ``reconciler``: O4's ten-second beat. Pulls the venue's state, fixes drift,
  protects or closes an unprotected position.
- ``strategy_signals``: turns what a switched-on run decided into a card and a paper
  trade, or an exit (ADR 0015). Only while ``STRATEGY_RUNS_ENABLED`` is on.
- ``heartbeat``: ``service_heartbeats`` rows for ``engine`` and every component.

The slow jobs (instrument sync, candles, funding, FX, the book sweep) are the
worker's: they run from the Postgres queue at the interval their ``JobSpec``
carries. Which side owns which is ``JobSpec.home``, so no job is run by both and
none by neither (a test pins it).

**Rule 11.** Nothing here gates an exit. The stop watcher and the reconciler do
not look at feed freshness; when there is no price the venue has nothing to
trigger on and the stop simply waits for one. A stale price blocks a *new entry*
in the risk engine, which is not in this file.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from fortitude_core.config import Settings
from fortitude_core.db import as_system, as_trade_writer
from fortitude_core.timeutil import utc_now
from fortitude_engine.marketdata.jobs import JOBS, run_loop
from fortitude_engine.orders.persistence import PostgresJournal
from fortitude_engine.reconcile import RECONCILE_INTERVAL_SECONDS
from fortitude_engine.supervisor import Component, Supervisor
from fortitude_engine.trading.livebook import LazyMarketDataBooks
from fortitude_engine.trading.service import TradeService
from fortitude_engine.trading.strategy_runs import StrategyRunner

__all__ = ["SystemTradeDb", "build_components", "build_supervisor"]

log = structlog.get_logger(__name__)

#: A loop that fails this many passes in a row stops pretending to be fine and
#: raises, so the supervisor shows it as restarting instead of "running" over a
#: database that is not there.
CONSECUTIVE_FAILURES_BEFORE_ESCALATING: Final = 5

HEARTBEAT_SECONDS: Final = 10
#: How soon after a decision the engine acts on it. (Assumption)
STRATEGY_SIGNALS_SECONDS: Final = 5.0
_NOBODY: Final = UUID(int=0)


class SystemTradeDb:
    """``TradeDb`` for the engine process: ``fortitude_system`` for everything.

    The api scopes its reads to the signed-in trader through ``fortitude_app``
    and row-level security. The engine serves no trader, only the watchers, so
    both halves are the one system role, and every statement the service issues
    already carries an explicit ``user_id``.
    """

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    def reader(self, user_id: UUID) -> AbstractAsyncContextManager[AsyncConnection]:
        return as_system(self._engine)

    def writer(self) -> AbstractAsyncContextManager[AsyncConnection]:
        return as_trade_writer(self._engine)


async def _wait(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)


def periodic(
    name: str,
    body: Callable[[], Awaitable[object]],
    *,
    every: float,
    after_pass: Callable[[], Awaitable[None]] | None = None,
) -> Callable[[asyncio.Event], Awaitable[None]]:
    """Run ``body`` every ``every`` seconds until stopped.

    A single failed pass is logged with its reason and retried on the next beat
    (a dropped connection must not cost a restart delay on something that guards
    money); several in a row escalate to the supervisor.
    """

    async def run(stop: asyncio.Event) -> None:
        failures = 0
        while not stop.is_set():
            began = asyncio.get_running_loop().time()
            try:
                await body()
                if after_pass is not None:
                    await after_pass()
                if failures:
                    log.info("engine.loop_recovered", loop=name, after_failures=failures)
                failures = 0
            except Exception as error:
                failures += 1
                log.warning(
                    "engine.loop_pass_failed",
                    loop=name,
                    consecutive_failures=failures,
                    error_type=type(error).__name__,
                    error=str(error),
                )
                if failures >= CONSECUTIVE_FAILURES_BEFORE_ESCALATING:
                    raise
            await _wait(stop, max(0.0, every - (asyncio.get_running_loop().time() - began)))

    return run


async def _beat(
    engine: AsyncEngine, service: str, detail: dict[str, Any], *, now: datetime | None = None
) -> None:
    async with as_system(engine) as conn:
        await PostgresJournal(conn, user_id=_NOBODY).beat(
            service, at=now or utc_now(), detail=detail
        )


def build_components(
    settings: Settings,
    engine: AsyncEngine,
    trading: TradeService,
    *,
    supervisor_status: Callable[[], dict[str, Any]] | None = None,
) -> list[Component]:
    components: list[Component] = []

    # 1. Ingest: every job the engine owns, at the interval its spec carries.
    for kind, spec in JOBS.items():
        if spec.home != "engine":
            continue

        async def ingest(stop: asyncio.Event, _kind: str = kind) -> None:
            await run_loop(_kind, settings=settings, engine=engine, stop=stop)

        components.append(Component(f"ingest:{kind}", ingest, max_backoff=15.0))

    # 2. The stop watcher: stops fire on the price, not on someone opening a screen.
    # Each finished pass is recorded (at most every HEARTBEAT_SECONDS), so a watcher
    # that is running but stuck shows on the api's /readyz, not only as silence.
    watch_every = float(max(1, settings.delta_ws_fallback_poll_seconds))
    last_beat = float("-inf")

    async def watched() -> None:
        nonlocal last_beat
        now = asyncio.get_running_loop().time()
        if now - last_beat >= HEARTBEAT_SECONDS:
            await _beat(engine, "stop_watcher", {"ok": True, "every_seconds": watch_every})
            last_beat = now

    components.append(
        Component(
            "stop_watcher",
            periodic("stop_watcher", trading.poll_sessions, every=watch_every, after_pass=watched),
            max_backoff=5.0,
        )
    )

    # 3. The reconciler, on O4's beat.
    async def reconciled() -> None:
        await _beat(engine, "reconciler", {"ok": True, "every_seconds": RECONCILE_INTERVAL_SECONDS})

    components.append(
        Component(
            "reconciler",
            periodic(
                "reconciler",
                trading.reconcile_sessions,
                every=float(RECONCILE_INTERVAL_SECONDS),
                after_pass=reconciled,
            ),
            max_backoff=15.0,
        )
    )

    # 4. Switched-on strategies and rules (ADR 0015): act on what the worker decided.
    if settings.strategy_runs_enabled:
        components.append(
            Component(
                "strategy_signals",
                periodic(
                    "strategy_signals",
                    StrategyRunner(trading).run_pass,
                    every=STRATEGY_SIGNALS_SECONDS,
                ),
                max_backoff=15.0,
            )
        )

    # 5. A heartbeat that says what the supervisor sees.
    async def heartbeat() -> None:
        detail = supervisor_status() if supervisor_status is not None else {}
        await _beat(engine, "engine", {"ok": True, "components": detail})

    components.append(
        Component("heartbeat", periodic("heartbeat", heartbeat, every=float(HEARTBEAT_SECONDS)))
    )
    return components


def build_supervisor(settings: Settings, engine: AsyncEngine) -> tuple[Supervisor, TradeService]:
    trading = TradeService(
        SystemTradeDb(engine),
        # market_data_env, not delta_env: which host the PRICES come from is a
        # separate question from what enables trading (see the api's wiring).
        env=settings.market_data_env,
        cross_reserve_bps=settings.risk_cross_reserve_bps,
        # Resting entries are watched against the live book (see TradeService).
        live_books=LazyMarketDataBooks(settings),
        book_levels=settings.orderbook_snapshot_levels,
        # Off unless the owner sets it. See Q27: whether a count derived from a
        # backup series may reach a screen is a licence question, not ours.
        allow_backup_stop_odds=settings.stop_odds_allow_backup_source,
    )
    holder: list[Supervisor] = []

    def status() -> dict[str, Any]:
        if not holder:
            return {}
        return {
            name: {"state": s.state, "restarts": s.restarts, "last_error": s.last_error}
            for name, s in holder[0].status.items()
        }

    supervisor = Supervisor(build_components(settings, engine, trading, supervisor_status=status))
    holder.append(supervisor)
    return supervisor, trading
