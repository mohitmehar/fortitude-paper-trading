"""One callable per ingest job, each complete with its feed, transaction and schedule.

RECONCILE item 6b: several modules wrote job bodies that no scheduler calls,
because each agent could only see its own half. These are the market-data ones,
packaged so that registering them in ``services/worker``'s
``jobs/registry.py`` is a line per job and not a wiring exercise - the worker
needs no ``httpx``, no adapter and no SQL of its own.

Each entry carries its own interval, from config rather than from a literal, so
the schedule and the body cannot drift apart: D7's 30-second books, spec 01's
hourly product sync and hourly spread check, the 2-second price poll the PRD
names as the fallback while the socket address is unconfirmed (spec 01's own
"Discuss with Claude" default).

**What is NOT here: the WebSocket.** Spec 01 wants one public socket for the
eight instruments, with REST polling as the fallback; the socket address is
marked [confirm] in ``.env.example`` and the default is explicitly "start on
2 s polling, because the PRD already names that fallback". These jobs are that
polling path. The socket is an optimisation on top of a feed that works, and it
cannot be written against an unconfirmed address without inventing the frame
shapes too.

**Every job runs in one transaction and commits once.** ``as_system`` is used
rather than ``as_user`` because market data belongs to nobody: every table
these touch is reference data with no ``user_id`` column (0013, 0019, 0023).
That is the one case where the "every query needs an explicit ``user_id``
scope" warning does not apply - and it is visible at the call site, which is
why ``fortitude_core.db`` makes the two separate functions.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

import structlog
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from fortitude_core.config import Settings
from fortitude_core.db import as_system
from fortitude_core.venues.base import Resolution
from fortitude_core.venues.factory import open_market_data
from fortitude_engine.marketdata.ingest import MarketDataIngest

__all__ = ["JOBS", "JobSpec", "run_job", "run_loop"]

log = structlog.get_logger(__name__)

#: Assumption (platform review, 26 Nov 2026). How often the newest intraday
#: bars are re-read, and how many of each. Three bars covers a missed pass and
#: the bar that was still forming last time; 8 instruments x 4 resolutions is
#: 32 public reads a minute. Daily bars are here because a daily strategy decides
#: when the day closes: from the hourly backfill it could see that close an hour
#: late (ADR 0015). The engine's own loop runs it, not the queue, so
#: it costs no job rows.
RECENT_CANDLE_INTERVAL_SECONDS: Final = 60
RECENT_CANDLE_BARS: Final = 3
RECENT_RESOLUTIONS: Final = (
    Resolution.MINUTE,
    Resolution.QUARTER_HOUR,
    Resolution.HOUR,
    Resolution.DAY,
)

JobBody = Callable[[MarketDataIngest, AsyncConnection], Awaitable[object]]


@dataclass(frozen=True, slots=True)
class JobSpec:
    """One job kind: what it does, how often, and why that often."""

    kind: str
    body: JobBody
    interval_seconds: Callable[[Settings], int]
    why: str
    #: Who runs it. ``"worker"``: a row in the Postgres queue, scheduled by the
    #: worker at ``interval_seconds``. ``"engine"``: the engine's own ingest loop,
    #: at the same interval. Both read this one spec, so the schedule and the body
    #: cannot drift. The two fast feeds are the engine's because a stop is only as
    #: good as the last price: a queue row every two seconds is 43,000 rows a day
    #: and the worker's own poll is two seconds, so the queue would add its latency
    #: to the number stops fire on.
    home: Literal["engine", "worker"] = "worker"


JOBS: Final[Mapping[str, JobSpec]] = {
    "marketdata.instrument_sync": JobSpec(
        kind="marketdata.instrument_sync",
        body=lambda ingest, conn: ingest.sync_instruments(conn),
        interval_seconds=lambda s: s.delta_product_sync_interval_minutes * 60,
        why=(
            "Spec 01: product specs read hourly, and the spread check runs at each "
            "sync. Nothing else can set `listed`, so this is also what makes an "
            "instrument tradeable at all."
        ),
    ),
    "marketdata.prices": JobSpec(
        kind="marketdata.prices",
        body=lambda ingest, conn: ingest.ingest_latest_prices(conn),
        interval_seconds=lambda s: s.delta_ws_fallback_poll_seconds,
        why=(
            "The REST fallback the PRD names, 2 s by default. Rule 11 marks a price "
            "stale at 10 s and blocks entries at 30 s, so the poll has to be well "
            "inside the first of those or every quiet moment reads as stale."
        ),
        home="engine",
    ),
    "marketdata.orderbooks": JobSpec(
        kind="marketdata.orderbooks",
        body=lambda ingest, conn: ingest.snapshot_order_books(conn),
        interval_seconds=lambda s: s.orderbook_snapshot_interval_seconds,
        why="D7: 20 levels every 30 s. Module 2's replay needs book shape, not every tick.",
        home="engine",
    ),
    "marketdata.candles": JobSpec(
        kind="marketdata.candles",
        body=lambda ingest, conn: ingest.ingest_candles(conn),
        interval_seconds=lambda s: s.delta_product_sync_interval_minutes * 60,
        why=(
            "Backfill, not the live bar: the chart reads `candles` and the "
            "backtester reads it harder. Hourly is enough because a re-run writes "
            "nothing twice and the 1m window is 500 bars wide."
        ),
    ),
    "marketdata.candles_recent": JobSpec(
        kind="marketdata.candles_recent",
        body=lambda ingest, conn: ingest.ingest_candles(
            conn, resolutions=RECENT_RESOLUTIONS, bars=RECENT_CANDLE_BARS
        ),
        interval_seconds=lambda _s: RECENT_CANDLE_INTERVAL_SECONDS,
        why=(
            "The live end of the chart. The hourly backfill left the newest 1m bar "
            "up to an hour old, so a chart opened at minute 50 started 50 minutes "
            "behind its own price. A few bars of each resolution every "
            "minute keeps the stored series current; the upsert finishes a bar that "
            "was still forming at the last pass."
        ),
        home="engine",
    ),
    "marketdata.funding": JobSpec(
        kind="marketdata.funding",
        body=lambda ingest, conn: ingest.ingest_funding(conn),
        interval_seconds=lambda s: s.delta_product_sync_interval_minutes * 60,
        why=(
            "Funding settles every few hours and is usually the larger cost on "
            "anything held overnight, so it is read hourly and the window covers a "
            "weekend plus one missed run."
        ),
    ),
    "marketdata.fx": JobSpec(
        kind="marketdata.fx",
        body=lambda ingest, conn: ingest.ingest_fx_rate(conn),
        interval_seconds=lambda _s: 60 * 60,
        why=(
            "Spec 01 says the rupee rate is refreshed daily and that one over 48 h "
            "old blocks sizing. Hourly rather than daily (Assumption) so a single "
            "failed read is not most of that budget."
        ),
    ),
    "marketdata.orderbook_sweep": JobSpec(
        kind="marketdata.orderbook_sweep",
        body=lambda ingest, conn: ingest.sweep_orderbook_snapshots(conn),
        interval_seconds=lambda _s: 24 * 60 * 60,
        why=(
            "D7's retention half (Assumption: 30 days, OPEN-QUESTIONS Q10). Roughly "
            "700k snapshots a month at eight instruments, and reference data is the "
            "only kind this system has DELETE on."
        ),
    ),
}


async def run_job(
    kind: str,
    *,
    settings: Settings,
    engine: AsyncEngine,
    clock: Callable[[], datetime] | None = None,
) -> object:
    """Run one ingest job end to end: open the feed, one transaction, commit.

    This is the whole of what a scheduler has to call. The feed is built by
    ``fortitude_core.venues.factory`` from settings, so which feed it is -
    the venue, a recorded pack, or the scriptable fake - is configuration and
    not a code path, and the caller never names a concrete adapter.

    The connection is opened *inside* the feed's context and closed before it,
    so a job that fails mid-run rolls back its rows and still closes its
    connection pool. Nothing is written outside the transaction, which is what
    makes a partially ingested run impossible rather than merely unlikely.
    """
    spec = JOBS.get(kind)
    if spec is None:
        raise KeyError(f"no market-data job called {kind!r}; known: {', '.join(sorted(JOBS))}")

    async with open_market_data(settings, clock=clock) as feed:
        ingest = MarketDataIngest(feed, settings, clock=clock)
        async with as_system(engine) as conn:
            result = await spec.body(ingest, conn)

    log.info("marketdata.job_ran", kind=kind, feed=settings.market_data_feed)
    return result


async def run_loop(
    kind: str,
    *,
    settings: Settings,
    engine: AsyncEngine,
    stop: asyncio.Event,
    clock: Callable[[], datetime] | None = None,
) -> None:
    """Run one ingest job forever, at its own interval, until ``stop`` is set.

    The feed is opened **once** and every pass takes its own transaction, so a
    two-second poll is not a new HTTP client every two seconds. A failed pass is
    logged with its reason and the next one still runs at the normal interval:
    one bad read (a timeout, a 429) must not end the loop, and a loop that ends
    for any other reason is the supervisor's to restart, with the feed reopened.
    """
    spec = JOBS.get(kind)
    if spec is None:
        raise KeyError(f"no market-data job called {kind!r}; known: {', '.join(sorted(JOBS))}")
    interval = float(spec.interval_seconds(settings))
    failures = 0
    async with open_market_data(settings, clock=clock) as feed:
        ingest = MarketDataIngest(feed, settings, clock=clock)
        log.info("marketdata.loop_started", kind=kind, every_seconds=interval)
        while not stop.is_set():
            started = time.monotonic()
            try:
                async with as_system(engine) as conn:
                    await spec.body(ingest, conn)
                if failures:
                    log.info("marketdata.loop_recovered", kind=kind, after_failures=failures)
                failures = 0
            except Exception as error:
                failures += 1
                # Log the first failure and then every tenth: a venue that is down
                # for an hour would otherwise write 1,800 identical lines.
                if failures == 1 or failures % 10 == 0:
                    log.warning(
                        "marketdata.loop_pass_failed",
                        kind=kind,
                        consecutive_failures=failures,
                        error_type=type(error).__name__,
                        error=str(error),
                    )
            wait = max(0.0, interval - (time.monotonic() - started))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=wait)
