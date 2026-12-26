"""Load the backup daily series for the instruments whose own history is too short.

**The problem this exists for.** The leverage ladder asks, for a stop this far
away, how often the last 90 days would have reached it. Seven of the eight beta
instruments answer that from the venue's own stored candles. Oil cannot: the
venue lists it with 44 daily bars, so the question returned
``not_enough_history`` for the one instrument whose traders most want it, and no
amount of waiting fixed it inside the beta.

So oil gets a second series, from Binance's USD-M futures (``CLUSDT``, WTI), and
this module is what stores it.

**Three things it is careful about.**

*It never pretends to be the venue.* Rows go in with ``series.source =
'binance'`` and the plan's own ``licence_tag``, which is ``internal`` for oil -
R16's "may feed a calculation and may never reach a screen" - through
:meth:`~fortitude_engine.marketdata.store.MarketDataStore.ensure_backup_series`,
which refuses to write ``delta``. Migration 0032 added that source value for
this and says in a column comment why. The precedent is 0029's ``fixed_config``
rupee rate: a provenance column exists so that a stand-in cannot pass as the
real thing.

*It never learns whose data this is.* The loader works from
:class:`~fortitude_core.venues.base.BackupSeriesPlan` and a
:class:`~fortitude_core.venues.base.BackupHistory` protocol, both handed over by
the seam. ``fortitude_engine`` may not import ``fortitude_core.venues.binance``
at all - ``concrete-adapters-are-private-to-the-seam`` counts chains - and
nothing here needs to.

*It never prices anything.* Daily bars only, and the protocol it is given has
one method. ``paper-fills-never-use-backup-history`` keeps the paper venue away
from the concrete client; what keeps it away from these *rows* is that the paper
venue reads the order book, and the reader in ``trading/service.py`` filters on
``source = 'delta'`` for every price and chart path. Oil's backup bars sit at
about 60% of the venue's oil price (ADR 0006), so a fill priced from them would
be wrong by that much, in a direction nobody could see from the result.

**Why daily only, and why no agreement check.** Spec 01 gates a backup series on
``check_agreement``: 15-minute return correlation at least 0.95 and median gap
at most 50 bps. Oil's backup passes the first bar (0.980 on daily returns) and
fails the second by two orders of magnitude, because the median gap is that 60%
level offset. That is the correct verdict for the thing the check guards - a
backup *chart* - and it is why oil's row carries ``levels_track=False`` and can
never be displayable. The stop-odds count is a different use: it reads
``(open - low) / open`` and ``(high - open) / open``, which are scale-free, so
the level offset cancels out of it entirely. Measured over the 44 days the two
series overlap, the counts agree within a few days at every stop distance from
0.5% to 3%. The numbers are in ADR 0006 and OPEN-QUESTIONS Q27.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from fortitude_core.config import Settings
from fortitude_core.db import as_system
from fortitude_core.venues.base import (
    BackupHistory,
    BackupSeriesPlan,
    Candle,
    Resolution,
    VenueError,
)
from fortitude_core.venues.factory import backup_history_plan, open_backup_history_for
from fortitude_engine.marketdata.store import MarketDataStore

__all__ = ["BackupHistoryIngest", "BackupHistoryReport", "run_backup_history_job"]

log = structlog.get_logger(__name__)

#: Binance caps a klines request at 1000 bars. The default 400-day window fits
#: in one page; the desk's gold window (years, ADR 0009) does not, so
#: :meth:`BackupHistoryIngest._fetch` pages forward from the last bar it got.
MAX_BARS_PER_PAGE = 1_000

#: A ceiling on pages per plan, so a source that keeps answering full pages
#: cannot keep a run going for ever. Five pages is about 13 years of daily
#: bars, more than any series the desk reads.
MAX_PAGES = 5


@dataclass(frozen=True, slots=True)
class BackupHistoryReport:
    """What one run did, per instrument.

    ``written`` and ``failed`` are named to match what the worker's generic
    market-data handler reads off a report, so this job needs no special
    handler of its own: it raises when nothing was written and something broke,
    and stays quiet when there was simply nothing to do.

    ``skipped`` is a third state and not a failure. A process with
    ``MARKET_DATA_FEED`` set to ``fake`` or ``recorded`` has no Binance pack to
    replay and must not open a socket, so it stores nothing on purpose; a local
    ``make dev`` should not have one job crash-looping over data it was never
    going to have.
    """

    written: int = 0
    refused: int = 0
    series: Mapping[str, UUID] = field(default_factory=dict)
    bars_seen: Mapping[str, int] = field(default_factory=dict)
    skipped: Mapping[str, str] = field(default_factory=dict)
    failed: Mapping[str, str] = field(default_factory=dict)


class BackupHistoryIngest:
    """Fetch and store daily bars for every instrument with a backup plan.

    Built around an injected :class:`BackupHistory` factory rather than opening
    its own, for the same reason the rest of the ingest is: a test runs it
    against bars it wrote itself, and CI never calls the network.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        open_history: Callable[[BackupSeriesPlan], AbstractAsyncContextManager[BackupHistory]],
        plans: Sequence[BackupSeriesPlan],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self._open_history = open_history
        self._plans = tuple(plans)
        self._clock = clock

    def now(self) -> datetime:
        return self._clock() if self._clock else datetime.now(UTC)

    def window(
        self, now: datetime, plan: BackupSeriesPlan | None = None
    ) -> tuple[datetime, datetime]:
        """How far back to ask for, from config, or from the plan.

        A plan the strategy desk reads (gold) carries its own, longer
        ``history_days`` (``BINANCE_DESK_HISTORY_DAYS_1D``, ADR 0009); every
        other plan takes the default below.

        Sized by what the leverage ladder asks (90 days) with room for a long
        gap, not by spec 01's three-year figure: this series is counted in, not
        charted, and three years of a stand-in nobody draws is work no reader
        has. ``BINANCE_BACKUP_HISTORY_DAYS_1D``, 400 by default (Assumption).

        The end is pushed to tomorrow because the half-open ``[start, end)``
        range would otherwise drop today's bar, and
        ``count_stop_odds`` refuses an answer whose newest day is over a week
        old - so losing the newest bar every run is the one gap that matters.
        """
        days = self.settings.binance_backup_history_days_1d
        if plan is not None and plan.history_days is not None:
            days = plan.history_days
        return now - timedelta(days=days), now + timedelta(days=1)

    async def load(self, conn: AsyncConnection) -> BackupHistoryReport:
        """One pass: every plan, each fetched and stored, failures isolated.

        A failure on one instrument does not stop the others. The caller's
        transaction covers the whole pass, so a run that dies part-way writes
        nothing - but a run where one symbol 404s should still store the rest,
        which is why the exception is caught per plan and reported rather than
        raised.
        """
        store = MarketDataStore(conn, env=self.settings.market_data_env)
        ids = await store.instrument_ids()
        now = self.now()

        written = refused = 0
        series: dict[str, UUID] = {}
        bars_seen: dict[str, int] = {}
        skipped: dict[str, str] = {}
        failed: dict[str, str] = {}

        for plan in self._plans:
            instrument_id = ids.get(plan.symbol)
            if instrument_id is None:
                # Not an error: the instrument sync has not listed it yet, or
                # the owner trimmed BETA_SYMBOLS. Candles need an instrument
                # row to hang off.
                skipped[plan.symbol] = "no instrument row yet; run the instrument sync first"
                continue
            start, end = self.window(now, plan)
            try:
                candles = await self._fetch(plan, start, end)
            except (VenueError, RuntimeError, OSError) as error:
                failed[plan.symbol] = f"{type(error).__name__}: {error}"
                log.warning(
                    "backup_history.fetch_failed",
                    symbol=plan.symbol,
                    source_symbol=plan.source_symbol,
                    error=str(error),
                )
                continue

            bars_seen[plan.symbol] = len(candles)
            if not candles:
                skipped[plan.symbol] = "the backup source returned no bars for this window"
                continue

            series_id = await store.ensure_backup_series(
                instrument_id,
                symbol=plan.source_symbol,
                source=plan.series_source,
                licence_tag=plan.licence_tag,
            )
            result = await store.write_candles(series_id, Resolution.DAY, candles)
            series[plan.symbol] = series_id
            written += result.written
            refused += len(result.refused)
            log.info(
                "backup_history.stored",
                symbol=plan.symbol,
                source=plan.series_source,
                licence_tag=plan.licence_tag,
                bars=result.written,
                refused=len(result.refused),
            )

        return BackupHistoryReport(
            written=written,
            refused=refused,
            series=series,
            bars_seen=bars_seen,
            skipped=skipped,
            failed=failed,
        )

    async def _fetch(
        self, plan: BackupSeriesPlan, start: datetime, end: datetime
    ) -> tuple[Candle, ...]:
        """Every daily bar for one plan in ``[start, end)``, a page at a time.

        The default window (400 days) is one page. The desk's gold window is
        years (ADR 0009), so this walks forward: each page starts the day after
        the last bar of the one before. It stops on a short page (the source
        has no more), on a page that does not move forward (a source that
        ignores ``start`` would otherwise loop for ever), or at
        :data:`MAX_PAGES`. Binance answers a ``startTime`` before a symbol's
        first bar with its first bar, which is what makes "short page means
        done" true for it.
        """
        bars: dict[datetime, Candle] = {}
        cursor = start
        async with self._open_history(plan) as feed:
            for _ in range(MAX_PAGES):
                series = await feed.candles(
                    plan.source_symbol,
                    Resolution.DAY,
                    cursor,
                    end,
                    limit=MAX_BARS_PER_PAGE,
                )
                if series.source == "delta":
                    # Defence against a mis-wired factory, not against the
                    # network. A backup feed that labelled itself the venue's
                    # own would otherwise be stored as such.
                    raise RuntimeError(
                        f"{plan.symbol}: the backup feed labelled itself the venue's own"
                    )
                page = tuple(series.candles)
                for candle in page:
                    bars[candle.ts] = candle
                if len(page) < MAX_BARS_PER_PAGE:
                    break
                after = max(c.ts for c in page) + timedelta(days=1)
                if after <= cursor or after >= end:
                    break
                cursor = after
        return tuple(bars[ts] for ts in sorted(bars))


async def run_backup_history_job(
    *,
    settings: Settings,
    engine: AsyncEngine,
    clock: Callable[[], datetime] | None = None,
) -> BackupHistoryReport:
    """Run the backup-history load end to end: build the feed, one transaction, commit.

    The whole of what a scheduler has to call, matching
    ``fortitude_engine.marketdata.jobs.run_job``. It is a function of its own
    rather than another entry in that module's ``JOBS`` table because every
    spec there is built around ``MarketDataIngest`` and the venue's feed, and
    this job's feed is a different protocol with a different lifetime. Bending
    ``JobSpec`` to hold both would make the venue jobs' types looser to
    accommodate the one job that is not a venue job.

    ``as_system`` for the same reason the rest of the ingest uses it: a candle
    series belongs to nobody and the tables it writes have no ``user_id``.
    """
    ingest = BackupHistoryIngest(
        settings,
        open_history=lambda plan: open_backup_history_for(settings, plan),
        plans=backup_history_plan(settings),
        clock=clock,
    )
    async with as_system(engine) as conn:
        report = await ingest.load(conn)
    log.info(
        "backup_history.job_ran",
        written=report.written,
        bars_seen=dict(report.bars_seen),
        skipped=dict(report.skipped),
        failed=dict(report.failed),
    )
    return report
