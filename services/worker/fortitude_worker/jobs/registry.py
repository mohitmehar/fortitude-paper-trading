"""Every job kind the worker runs, the handler for each, and when each is due.

Nothing here can place an order. A handler reads public data, writes a sink or
calls Module 6's alert and summary code; none imports the engine.

Each handler that needs a schema which is not migrated yet calls
``capability.require`` first, so it is recorded as skipped with the missing
names and starts working when the migration lands.
"""

from __future__ import annotations

import os
from datetime import time, timedelta
from typing import Any, Final
from uuid import UUID

import structlog

from fortitude_core.config import Settings
from fortitude_core.timeutil import IST
from fortitude_engine.marketdata.backup_history import run_backup_history_job
from fortitude_engine.marketdata.jobs import JOBS as MARKETDATA_JOBS
from fortitude_engine.marketdata.jobs import run_job as run_marketdata_job
from fortitude_worker.jobs import module6
from fortitude_worker.jobs.desk import run_desk_recheck
from fortitude_worker.jobs.market_scan import run_idea_scout, run_market_scan
from fortitude_worker.jobs.rule_backtest import run_rule_backtest
from fortitude_worker.jobs.signals import run_strategy_signals
from fortitude_worker.lab.launch import BETA_SLUGS
from fortitude_worker.lab.lifecycle import Status
from fortitude_worker.news.gdelt import FilesRead, run_news_fetch
from fortitude_worker.pg import capability
from fortitude_worker.pg.backtests import PgRuleBacktestStore
from fortitude_worker.pg.desk import PgDeskStore
from fortitude_worker.pg.market import PgCalendarSource, PgMarketData
from fortitude_worker.pg.news import PgNewsStore
from fortitude_worker.pg.research import load_filings, load_macro, save_filings, save_macro
from fortitude_worker.pg.scan import PgScanSink
from fortitude_worker.pg.signals import PgSignalStore
from fortitude_worker.queue import Job
from fortitude_worker.research.cache import ResearchCache
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.edgar import FilingStore, refresh_filings
from fortitude_worker.research.fred import MacroStore, refresh_macro
from fortitude_worker.research.instruments import META
from fortitude_worker.research.view import ResearchDeps, build_research_view
from fortitude_worker.runner import Deps, JobSkipped, PermanentJobError, Registry
from fortitude_worker.scanner.venues import WatchList
from fortitude_worker.schedule import Schedule

_log = structlog.get_logger()

NEWS_FETCH: Final = "news_fetch"
RESEARCH_FILINGS: Final = "research_filings"
RESEARCH_MACRO: Final = "research_macro"
RESEARCH_WARM: Final = "research_warm"
MARKET_SCAN: Final = "market_scan"
IDEA_SCOUT: Final = "idea_scout"
DESK_RECHECK: Final = "desk_recheck"
RULE_BACKTEST: Final = "rule_backtest"
STRATEGY_SIGNALS: Final = "strategy_signals"
#: Its own queue, with its own slot (``__main__``): a stuck news job or a ten-minute
#: backtest must not hold back a strategy's exit.
SIGNALS_QUEUE: Final = "signals"
MARKETDATA_SYNC: Final = "marketdata.instrument_sync"
MARKETDATA_CANDLES: Final = "marketdata.candles"
MARKETDATA_BACKUP_HISTORY: Final = "marketdata.backup_history"
SUMMARY: Final = module6.SUMMARY_KIND
ALERTS_FLUSH: Final = module6.FLUSH_KIND


async def news_fetch(job: Job, deps: Deps) -> None:
    engine = deps.need("engine")
    await capability.require(engine, "news")
    fetcher = deps.need("news_fetcher")
    classifier = deps.need("news_classifier")  # unset means "skip", not "quarantine everything"
    report = await run_news_fetch(
        fetcher,
        PgNewsStore(engine),
        classifier,
        now=deps.clock(),
        cfg=ResearchConfig.from_env(),
        state=deps.extras.setdefault("news_files", FilesRead()),
    )
    _log.info(
        "news_fetch.done",
        files=report.files,
        missing=report.missing,
        left=report.left,
        latest=None if report.latest is None else report.latest.isoformat(),
        fetched=report.fetched,
        quarantined=report.quarantined,
        deferred=report.deferred,
        reused=report.reused,
        failures=report.failures,
    )
    if report.failures and not report.fetched:
        # Permanent for this job only: the queue would otherwise run it again after 30 s, up
        # to five times, against a source that has just failed. The next cycle is the retry.
        raise PermanentJobError(f"no headlines could be read: {report.failures}")


async def research_filings(job: Job, deps: Deps) -> None:
    engine = deps.need("engine")
    await capability.require(engine, "filings")
    cfg = ResearchConfig.from_env()
    if not cfg.sec_contact:
        raise JobSkipped("FORTITUDE_SEC_CONTACT is not set; SEC fair access needs a contact")
    store = FilingStore()
    failed = await refresh_filings(deps.need("sec_fetcher"), store, deps.clock())
    saved = await save_filings(engine, store)
    _log.info("research_filings.done", saved=saved, failed=failed)
    if failed and not store.rows:
        raise RuntimeError(f"every filing fetch failed: {failed}")


async def research_macro(job: Job, deps: Deps) -> None:
    cfg = ResearchConfig.from_env()
    if not cfg.fred_enabled:
        raise JobSkipped(
            "FRED is off (FORTITUDE_FRED_ENABLED is not 1): the owner has not signed off"
        )
    engine = deps.need("engine")
    await capability.require(engine, "macro")
    store = MacroStore()
    failed = await refresh_macro(deps.need("sec_fetcher"), store, deps.clock(), cfg)
    await save_macro(engine, store)
    if failed and not store.rows:
        raise RuntimeError(f"every macro fetch failed: {failed}")


async def research_warm(job: Job, deps: Deps) -> None:
    """Build every instrument's research view once, which fills the in-process cache.

    The cache (``research.cache``) lives in this process, so warming helps a
    reader in the same process; the durable output is the filings and macro
    tables the other two jobs write, which this job reads.
    """
    engine = deps.need("engine")
    await capability.require(engine, "news")
    cfg = ResearchConfig.from_env()
    cache: ResearchCache = deps.extras.setdefault("research_cache", ResearchCache(deps.clock))
    filings = FilingStore()
    macro = MacroStore()
    if not await capability.missing(engine, "filings"):
        filings = await load_filings(engine)
    if not await capability.missing(engine, "macro"):
        macro = await load_macro(engine)
    view_deps = ResearchDeps(
        md=PgMarketData(engine),
        calendar=PgCalendarSource(engine),
        news=PgNewsStore(engine),
        filings=filings,
        macro=macro,
        cache=cache,
        cfg=cfg,
    )
    now = deps.clock()
    for symbol in META:
        await build_research_view(view_deps, symbol, now)


async def market_scan(job: Job, deps: Deps) -> None:
    engine = deps.need("engine")
    await capability.require(engine, "scan")
    report = await run_market_scan(
        deps.need("scan_fetcher"), PgScanSink(engine), now=deps.clock(), watch=WatchList()
    )
    _log.info("market_scan.done", observations=report.observations, failures=report.failures)
    if report.failures and report.observations == 0:
        raise RuntimeError(f"every source failed: {report.failures}")


async def idea_scout(job: Job, deps: Deps) -> None:
    feeds = deps.extras.get("idea_feeds", ())
    if not feeds:
        raise JobSkipped("no idea feeds configured: the owner adds one after reading its terms")
    engine = deps.need("engine")
    await capability.require(engine, "scan")
    await run_idea_scout(deps.need("scan_fetcher"), PgScanSink(engine), feeds, now=deps.clock())


def _desk_fixture_mode() -> bool:
    """``FORTITUDE_DESK_FIXTURE=1`` lets the desk fall back to seeded bars. Never in prod."""
    if os.environ.get("FORTITUDE_DESK_FIXTURE") != "1":
        return False
    if os.environ.get("FORTITUDE_ENV", "local") == "prod":
        raise JobSkipped("FORTITUDE_DESK_FIXTURE is set in prod: seeded bars are never used there")
    return True


async def desk_recheck(job: Job, deps: Deps) -> None:
    engine = deps.need("engine")
    await capability.require(engine, "desk")
    store = PgDeskStore(engine)
    seeded = await store.seed()
    stage = job.payload.get("stage")
    settings = deps.extras.get("settings")
    report = await run_desk_recheck(
        store,
        now=deps.clock(),
        fixture=_desk_fixture_mode(),
        statuses=frozenset({Status.CANDIDATE, Status.PAPER}) if stage == "paper" else None,
        # ADR 0009 (Q27): off unless the owner's flag is on; no settings means off.
        allow_backup=bool(getattr(settings, "desk_allow_backup_history", False)),
        # ADR 0011: the owner's beta switch; off unless set, and no settings means off.
        beta_skip_gate=bool(getattr(settings, "desk_beta_skip_gate", False)),
        beta_slugs=BETA_SLUGS,
    )
    _log.info(
        "desk_recheck.done",
        seeded=seeded,
        checked=report.checked,
        failed=report.failed,
        to_paper=report.to_paper,
        listed=report.listed,
        beta_listed=report.beta_listed,
        demoted=report.demoted,
        skipped=report.skipped,
    )


async def strategy_signals(job: Job, deps: Deps) -> None:
    """Judge the candles that closed for every switched-on run (ADR 0015). Never an order."""
    settings = deps.extras.get("settings")
    if not getattr(settings, "strategy_runs_enabled", False):
        raise JobSkipped("STRATEGY_RUNS_ENABLED is off")
    engine = deps.need("engine")
    await capability.require(engine, "strategy_signals")
    report = await run_strategy_signals(
        PgSignalStore(engine),
        PgDeskStore(engine),
        clock=deps.clock,
        allow_backup=bool(getattr(settings, "desk_allow_backup_history", False)),
    )
    if report.entries or report.exits or report.skipped or report.failed:
        _log.info(
            "strategy_signals.done",
            runs=report.runs,
            judged=report.judged,
            entries=report.entries,
            exits=report.exits,
            skipped=report.skipped,
            failed=report.failed,
        )


async def rule_backtest(job: Job, deps: Deps) -> None:
    """Backtest a trader's rule version and store the result for S21. Payload: version_id."""
    engine = deps.need("engine")
    await capability.require(engine, "rule_backtest")
    if job.user_id is None or "version_id" not in job.payload:
        raise JobSkipped("a rule backtest needs a trader and a version_id")
    await run_rule_backtest(
        PgRuleBacktestStore(engine),
        PgDeskStore(engine),
        user_id=job.user_id,
        version_id=UUID(str(job.payload["version_id"])),
        now=deps.clock(),
        fixture=_desk_fixture_mode(),
    )


async def _run_marketdata(kind: str, deps: Deps) -> object:
    """Run one of the engine's market-data jobs. Public endpoints only; no key exists."""
    settings = deps.extras.get("settings")
    if settings is None:
        raise JobSkipped("settings are not available in this process")
    return await run_marketdata_job(
        kind, settings=settings, engine=deps.need("engine"), clock=deps.clock
    )


async def marketdata_instrument_sync(job: Job, deps: Deps) -> None:
    """Read the eight products' specs and decide which are listed. Candles need this first."""
    report = await _run_marketdata(MARKETDATA_SYNC, deps)
    _log.info("marketdata_instrument_sync.done", report=repr(report))


async def marketdata_candles(job: Job, deps: Deps) -> None:
    """Backfill candles for all eight instruments, daily included (what stop-odds reads).

    A re-run writes nothing twice. If nothing at all was written and something
    failed, raise, so the queue retries it (the usual cause is that the first
    instrument sync has not landed yet) instead of recording a quiet success.
    """
    report = await _run_marketdata(MARKETDATA_CANDLES, deps)
    written = getattr(report, "written", 0)
    failed = getattr(report, "failed", {})
    _log.info("marketdata_candles.done", written=written, failed=dict(failed))
    if failed and not written:
        raise RuntimeError(f"no candles written; failures: {dict(failed)}")


async def marketdata_backup_history(job: Job, deps: Deps) -> None:
    """Load the backup daily series for instruments whose own history is too short.

    Oil: the venue lists it with 44 daily bars and the leverage ladder asks
    about 90, so this is what lets that question be answered at all. Gold: the
    strategy desk needs years, so its series (Paxos gold) is loaded with the
    longer ``BINANCE_DESK_HISTORY_DAYS_1D`` window (ADR 0009). The bars are
    stored as ``series.source = 'binance'`` with ``licence_tag = 'internal'``:
    they may feed a count or a backtest and may never reach a screen as prices
    (R16). The count is gated by ``STOP_ODDS_ALLOW_BACKUP_SOURCE`` and the desk's
    use by ``DESK_ALLOW_BACKUP_HISTORY`` (Q27, answered yes).

    Not one of the ``JOBS`` table's specs: those are all built around the
    venue's feed, and this one takes a different protocol. So it is registered
    and scheduled by hand here, which is also the only edit adding it needed.

    Raising when nothing was written *and* something failed matches the candles
    job: the usual cause is that the instrument sync has not landed yet, and a
    retry is the right answer. A run that skipped everything (a ``recorded``
    feed, which has no Binance pack) wrote nothing and failed nothing, so it
    stays a quiet success.
    """
    settings = deps.extras.get("settings")
    if settings is None:
        raise JobSkipped("settings are not available in this process")
    report = await run_backup_history_job(
        settings=settings, engine=deps.need("engine"), clock=deps.clock
    )
    _log.info(
        "marketdata_backup_history.done",
        written=report.written,
        refused=report.refused,
        bars_seen=dict(report.bars_seen),
        skipped=dict(report.skipped),
        failed=dict(report.failed),
    )
    if report.failed and not report.written:
        raise RuntimeError(f"no backup bars written; failures: {dict(report.failed)}")


def _generic_marketdata(kind: str) -> Any:
    """A handler for a market-data job with no special failure rule of its own."""

    async def handler(job: Job, deps: Deps) -> None:
        report = await _run_marketdata(kind, deps)
        written = getattr(report, "written", None)
        failed = getattr(report, "failed", None)
        _log.info("marketdata.job_done", kind=kind, written=written, failed=dict(failed or {}))
        if failed and not written:
            raise RuntimeError(f"{kind}: nothing written; failures: {dict(failed)}")

    handler.__name__ = kind.replace(".", "_")
    return handler


#: The market-data kinds the worker runs: every spec the engine's own ingest loop
#: does not (``home == "engine"``). Derived, so adding a job to the engine's table
#: registers and schedules it here without a second edit that could be forgotten.
WORKER_MARKETDATA: Final = tuple(
    kind for kind, spec in MARKETDATA_JOBS.items() if spec.home == "worker"
)


def marketdata_schedules(settings: Settings) -> tuple[Schedule, ...]:
    """One schedule per worker-run market-data job, at the interval its spec carries.

    The interval is ``JobSpec.interval_seconds(settings)``, the same function the
    engine's loop reads, so the schedule and the body cannot drift (RECONCILE 6b).
    """
    return tuple(
        Schedule(
            kind.replace(".", "_"),
            kind,
            "ingest",
            every=timedelta(seconds=MARKETDATA_JOBS[kind].interval_seconds(settings)),
        )
        for kind in WORKER_MARKETDATA
    )


def schedules_for(settings: Settings) -> tuple[Schedule, ...]:
    """Everything the worker offers the queue: the fixed schedules and the market data."""
    runs = (STRATEGY_SIGNALS_SCHEDULE, RUN_PUSH_SCHEDULE) if settings.strategy_runs_enabled else ()
    return (*DEFAULT_SCHEDULES, *marketdata_schedules(settings), *runs)


def build_registry() -> Registry:
    reg = Registry()
    reg.register(NEWS_FETCH, news_fetch, timeout=timedelta(minutes=9))
    reg.register(RESEARCH_FILINGS, research_filings)
    reg.register(RESEARCH_MACRO, research_macro)
    reg.register(RESEARCH_WARM, research_warm)
    reg.register(MARKET_SCAN, market_scan)
    reg.register(IDEA_SCOUT, idea_scout)
    reg.register(DESK_RECHECK, desk_recheck)
    reg.register(RULE_BACKTEST, rule_backtest, timeout=timedelta(minutes=10))
    reg.register(STRATEGY_SIGNALS, strategy_signals, timeout=timedelta(minutes=3))
    reg.register(MARKETDATA_SYNC, marketdata_instrument_sync)
    reg.register(MARKETDATA_CANDLES, marketdata_candles, timeout=timedelta(minutes=10))
    reg.register(
        MARKETDATA_BACKUP_HISTORY, marketdata_backup_history, timeout=timedelta(minutes=10)
    )
    for kind in WORKER_MARKETDATA:
        if kind not in (MARKETDATA_SYNC, MARKETDATA_CANDLES):
            reg.register(kind, _generic_marketdata(kind), timeout=timedelta(minutes=5))
    reg.register(SUMMARY, module6.run_summary)
    reg.register(ALERTS_FLUSH, module6.run_flush_held)
    reg.register(module6.RUN_PUSH_KIND, module6.run_push_runs, timeout=timedelta(minutes=1))
    return reg


#: Every minute, only while the owner's switch is on. One attempt: the next minute's
#: pass does whatever this one could not.
STRATEGY_SIGNALS_SCHEDULE: Final = Schedule(
    "strategy_signals",
    STRATEGY_SIGNALS,
    SIGNALS_QUEUE,
    every=timedelta(minutes=1),
    max_attempts=1,
)

#: Not on the signals queue: a slow push service must not hold up the next exit.
RUN_PUSH_SCHEDULE: Final = Schedule(
    "alerts_push_runs",
    module6.RUN_PUSH_KIND,
    "default",
    every=timedelta(seconds=30),
    max_attempts=1,
)

#: UTC unless a zone is named. The two Module 6 jobs are display-time rules in IST.
DEFAULT_SCHEDULES: Final = (
    Schedule("news_fetch", NEWS_FETCH, "ingest", every=timedelta(minutes=15)),
    Schedule("research_warm", RESEARCH_WARM, "ingest", every=timedelta(hours=1)),
    Schedule(
        "research_filings", RESEARCH_FILINGS, "ingest", at=time(3, 0), grace=timedelta(hours=12)
    ),
    Schedule("research_macro", RESEARCH_MACRO, "ingest", at=time(3, 30), grace=timedelta(hours=12)),
    # Assumption (module-7 request, item 6): daily at 02:00 UTC; the scout weekly on Monday.
    Schedule("market_scan", MARKET_SCAN, "ingest", at=time(2, 0), grace=timedelta(hours=12)),
    Schedule(
        "idea_scout", IDEA_SCOUT, "ingest", at=time(2, 30), weekday=0, grace=timedelta(hours=24)
    ),
    Schedule(
        "desk_recheck",
        DESK_RECHECK,
        "backtest",
        at=time(3, 0),
        weekday=0,
        grace=timedelta(hours=24),
    ),
    # D5: a candidate that passes starts its paper run at once, and the paper stage is
    # counted in days, so the paper-stage pass is daily (the weekly one judges Listed too).
    Schedule(
        "desk_paper_stage",
        DESK_RECHECK,
        "backtest",
        at=time(3, 30),
        grace=timedelta(hours=12),
        payload={"stage": "paper"},
    ),
    # The market-data schedules are not listed here: they come from the engine's
    # JobSpecs (`marketdata_schedules`), at the interval each spec carries. The
    # exception is the backup history, which is not one of those specs.
    #
    # Daily at 04:00 UTC (Assumption), after the 03:00/03:30 desk passes and
    # well clear of them. Daily rather than hourly because the series is daily:
    # one new bar a day exists to fetch, a re-run writes nothing twice, and the
    # window is 400 days wide, so a missed run is invisible. It needs the
    # instrument sync to have landed first, which it has - that one is hourly
    # and has been running since the catalogue was seeded.
    Schedule(
        "marketdata_backup_history",
        MARKETDATA_BACKUP_HISTORY,
        "ingest",
        at=time(4, 0),
        grace=timedelta(hours=12),
    ),
    Schedule("summary_run_for_everyone", SUMMARY, "default", at=time(20, 0), tz=IST),
    Schedule("alerts_flush_held", ALERTS_FLUSH, "default", at=time(7, 0), tz=IST),
)
