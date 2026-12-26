"""The market-data ingest job bodies. Spec 01's "Live market-data adapter" (O1).

Nothing was feeding Fortitude any market data. Module 1 built the adapter and
the pure functions - ``plan_sync``, ``listing_decision`` - and left no job
body, because the worker could not construct a ``DeltaMarketData``: the
import-linter contract ``concrete-adapters-are-private-to-the-seam`` forbids
it, and that contract is right. ``fortitude_core.venues.factory`` is the other
half of that seam, and this is what it feeds.

Six jobs, each a coroutine that takes a connection and writes inside the
caller's transaction:

======================================  ===================================
:meth:`MarketDataIngest.sync_instruments`      ``instruments``,
                                               ``instrument_spec_log``
:meth:`MarketDataIngest.ingest_latest_prices`  ``prices_latest``
:meth:`MarketDataIngest.snapshot_order_books`  ``orderbook_snapshots`` (D7)
:meth:`MarketDataIngest.ingest_candles`        ``series``, ``candles``
:meth:`MarketDataIngest.ingest_funding`        ``funding_rates``
:meth:`MarketDataIngest.ingest_fx_rate`        ``fx_rates``
======================================  ===================================

plus :meth:`MarketDataIngest.sweep_orderbook_snapshots`, which is the retention
half of D7.

**Fail closed, and loudly rather than quietly** (rule 11). Three separate
things, easy to confuse:

1. ``prices_latest.ts`` is always the venue's timestamp, never ours, so the
   age the risk engine blocks an entry on is the real age of the price.
2. A snapshot that is already blocked or down when it arrives is still
   written - the age is the truth - but it is reported in the result and
   logged as ``feed.blocked`` / ``feed.down``, so the state is visible rather
   than inferred from a number on a screen.
3. **The ingest's own staleness is a row, not an absence.** Every job beats
   ``service_heartbeats`` in the same transaction, per symbol as
   ``feed:<symbol>`` and per job as ``marketdata:<job>``, carrying the feed
   state and the age it saw. Without that, an ingest that has stopped running
   and a venue that has stopped quoting look identical - both are just an old
   ``prices_latest.ts`` - and the admin panel can say "price 40 minutes old"
   with nothing to say why. A heartbeat that is itself old is the answer.

**One symbol's failure is one symbol's failure.** Prices, books, candles and
funding are fetched and written per instrument, and an error on one is recorded
against that instrument and does not take the other seven out. The instrument
*sync* is the exception and refuses as a batch, because that is ``plan_sync``'s
own rule: seven instruments fresh and one stale, with no record of which, is
the state nobody designed.

**No live call is made from here under test.** ``MARKET_DATA_FEED`` is
``recorded`` or ``fake`` in the tests, so the jobs run against the pack Module
1 left in the adapter's test tree - through the real adapter and its real
parsing in the ``recorded`` case. There are no venue credentials in this
environment and the IP is not whitelisted; what has been proved is the whole
path up to the socket, against the shapes the venue documents (OPEN-QUESTIONS
Q23).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.config import Settings
from fortitude_core.instruments import (
    BY_SYMBOL,
    ListingDecision,
    SyncPlan,
    UnlistReason,
    listing_decision,
    plan_sync,
)
from fortitude_core.venues.base import (
    FeedState,
    OrderBook,
    PriceSnapshot,
    ProductSpec,
    ReferenceRates,
    Resolution,
    VenueError,
    VenueMarketData,
)
from fortitude_core.venues.factory import open_reference_rates
from fortitude_engine.marketdata.store import MarketDataStore

__all__ = [
    "BARS",
    "STORED_RESOLUTIONS",
    "BookIngest",
    "CandleIngest",
    "FundingIngest",
    "FxIngest",
    "MarketDataIngest",
    "PriceIngest",
    "SweepResult",
    "SymbolFeed",
    "SyncReport",
    "spec_refusals",
]

log = structlog.get_logger(__name__)

#: Spec 01: 1m, 15m, 1h and 1d are stored; anything else is built on read.
STORED_RESOLUTIONS: Final[tuple[Resolution, ...]] = (
    Resolution.MINUTE,
    Resolution.QUARTER_HOUR,
    Resolution.HOUR,
    Resolution.DAY,
)

#: How long one bar is, so ``CANDLE_BACKFILL_BARS`` can become a time window.
BARS: Final[Mapping[Resolution, timedelta]] = {
    Resolution.MINUTE: timedelta(minutes=1),
    Resolution.QUARTER_HOUR: timedelta(minutes=15),
    Resolution.HOUR: timedelta(hours=1),
    Resolution.DAY: timedelta(days=1),
}

#: A margin fraction above this is the factor-of-100 misread of a percentage
#: that `_fraction` in the adapter warns about (RECONCILE item 3), not a real
#: margin tier. 0019's ``CHECK (<= 1)`` is the schema's backstop; refusing here
#: names the assumption instead of reporting a constraint violation.
MAX_PLAUSIBLE_MARGIN: Final = Decimal("0.5")


# ---------------------------------------------------------------------------
# Results. Every job returns one, and every one of them is loggable.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SymbolFeed:
    """What one instrument's feed looked like on this run."""

    symbol: str
    state: FeedState
    age_seconds: Decimal | None = None
    wrote: bool = False
    error: str | None = None
    """The exception's *type*, never its message (rule 12)."""

    @property
    def allows_new_entries(self) -> bool:
        return self.state.allows_new_entries

    def as_detail(self) -> dict[str, Any]:
        """The heartbeat's ``detail`` for this symbol.

        Ages are rounded to milliseconds: an exact ``Decimal`` age can carry
        enough digits to look like an opaque run, which is the trap RECONCILE
        item 1c is about, and nobody reads a heartbeat to the femtosecond.
        """
        return {
            "state": str(self.state.value),
            "age_seconds": (None if self.age_seconds is None else str(round(self.age_seconds, 3))),
            "wrote": self.wrote,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class PriceIngest:
    """One pass over ``prices_latest``."""

    at: datetime
    symbols: tuple[SymbolFeed, ...] = ()

    @property
    def written(self) -> int:
        return sum(1 for s in self.symbols if s.wrote)

    @property
    def blocked(self) -> tuple[str, ...]:
        """Symbols on which rule 11 refuses a new entry right now."""
        return tuple(s.symbol for s in self.symbols if not s.allows_new_entries)

    @property
    def worst(self) -> FeedState:
        """The feed state the whole run is no better than.

        ``DOWN`` beats ``BLOCKED`` beats ``STALE`` beats ``FRESH``, so the
        health panel can show one word without averaging eight.
        """
        order = (FeedState.DOWN, FeedState.BLOCKED, FeedState.STALE, FeedState.FRESH)
        for state in order:
            if any(s.state is state for s in self.symbols):
                return state
        return FeedState.DOWN


@dataclass(frozen=True, slots=True)
class BookIngest:
    at: datetime
    written: int = 0
    failed: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CandleIngest:
    at: datetime
    written: int = 0
    refused: int = 0
    failed: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FundingIngest:
    at: datetime
    written: int = 0
    failed: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FxIngest:
    """The rupee rate, or the reason there is not one.

    ``rate is None`` is a real and expected outcome in this environment: it is
    not known whether the venue publishes the pair at all (OPEN-QUESTIONS, and
    ``FX_USDINR_VENUE_SYMBOL`` is config for that reason). Nothing is invented
    - a rate older than ``FX_RATE_MAX_AGE_HOURS`` blocks sizing, which is rule
    11 doing its job rather than a rupee figure being guessed at.
    """

    at: datetime
    rate: Decimal | None = None
    source: str | None = None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.rate is not None


@dataclass(frozen=True, slots=True)
class SweepResult:
    at: datetime
    deleted: int = 0
    before: datetime | None = None


@dataclass(frozen=True, slots=True)
class SyncReport:
    """What a product sync did, or why it refused.

    ``applied`` is false for every refusal, and a refusal writes **nothing** -
    not the seven symbols it did find. Spec 01's edge state is "symbol renamed
    in product list -> sync fails; old specs kept", and ``plan_sync``'s
    docstring says why: partial application is how the catalogue ends up in a
    state nobody designed.
    """

    at: datetime
    applied: bool
    plan: SyncPlan | None = None
    written: tuple[str, ...] = ()
    listed: tuple[str, ...] = ()
    unlisted: Mapping[str, UnlistReason] = field(default_factory=dict)
    changed: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    refusal: str | None = None

    @property
    def reason(self) -> str | None:
        if self.applied:
            return None
        if self.refusal:
            return self.refusal
        return self.plan.failure if self.plan else "no product list"


# ---------------------------------------------------------------------------
# Spec validation: the table's CHECKs, in Python, before the batch
# ---------------------------------------------------------------------------


def spec_refusals(spec: ProductSpec) -> tuple[str, ...]:
    """Why this product cannot be written, in sentences. Empty means it can.

    Every one of these mirrors a constraint on ``instruments`` (0007, 0019).
    They are checked here rather than left to the database for one reason: a
    constraint violation aborts the **whole transaction**, so one malformed
    product would lose the other seven and report itself as a Postgres error
    naming a constraint rather than as "the venue sent a margin figure a
    hundred times too large". Spec 01's acceptance test 4 is about this sync
    loading real specs; this is what makes a failure legible.
    """
    problems: list[str] = []
    if spec.contract_value <= 0:
        problems.append(f"contract_value is {spec.contract_value}, which must be above zero")
    if spec.tick_size <= 0:
        problems.append(f"tick_size is {spec.tick_size}, which must be above zero")
    if spec.min_size_contracts < 1:
        problems.append(
            f"min_size_contracts is {spec.min_size_contracts}, which must be at least 1"
        )
    if spec.max_leverage_venue < 1:
        problems.append(
            f"max_leverage_venue is {spec.max_leverage_venue}; a venue cap below 1x "
            "means no position can be opened at all"
        )
    if spec.funding_interval_hours <= 0:
        problems.append(
            f"funding_interval_hours is {spec.funding_interval_hours}, which must be positive"
        )

    for name, value in (
        ("initial_margin_fraction", spec.initial_margin_fraction),
        ("maintenance_margin_fraction", spec.maintenance_margin_fraction),
    ):
        if value is None:
            continue
        if value <= 0 or value > 1:
            problems.append(
                f"{name} is {value}, outside (0, 1]. The adapter divides the venue's "
                "margin figure by 100 on the assumption that it is a percentage "
                "(RECONCILE item 3); a figure this far out is what that assumption "
                "being wrong looks like"
            )
        elif value > MAX_PLAUSIBLE_MARGIN:
            problems.append(
                f"{name} is {value}, above {MAX_PLAUSIBLE_MARGIN}. Plausible as "
                "arithmetic, implausible as a margin tier, and a hundred times too "
                "large is exactly how it would read"
            )

    initial, maintenance = spec.initial_margin_fraction, spec.maintenance_margin_fraction
    if initial is not None and maintenance is not None and maintenance > initial:
        problems.append(
            f"maintenance_margin_fraction {maintenance} is above initial {initial}, "
            "which would mean a position is liquidatable the instant it opens"
        )

    if spec.liquidation_fee_rate is not None and spec.liquidation_fee_rate < 0:
        problems.append(f"liquidation_fee_rate is {spec.liquidation_fee_rate}, which is negative")
    if spec.max_leverage_notional is not None and spec.max_leverage_notional <= 0:
        problems.append(
            f"max_leverage_notional is {spec.max_leverage_notional}; null means no tier, "
            "which is not the same as a tier of zero"
        )
    if spec.impact_size_contracts is not None and spec.impact_size_contracts <= 0:
        problems.append(
            f"impact_size_contracts is {spec.impact_size_contracts}, which must be positive"
        )

    if spec.symbol not in BY_SYMBOL:
        problems.append(
            "it is not in BETA_INSTRUMENTS, so it has no display name and no "
            "market-hours profile - and inventing either is worse than not "
            "listing it (a wrong calendar lets an entry through when the market "
            "is shut)"
        )
    return tuple(problems)


# ---------------------------------------------------------------------------
# The jobs
# ---------------------------------------------------------------------------


class MarketDataIngest:
    """The job bodies, over one feed and one set of settings.

    ``feed`` is the protocol, not an adapter: this class could not name a
    concrete one if it wanted to. ``fortitude_core.venues.factory`` builds it
    from settings, which is what makes these jobs runnable against the venue,
    against a recorded pack, or against the scriptable fake without a line of
    this file changing.

    ``clock`` is injected, because every staleness decision here is a
    comparison against "now" and a test that cannot move time cannot check
    that a price goes stale at 10 s and blocked at 30 s.
    """

    def __init__(
        self,
        feed: VenueMarketData,
        settings: Settings,
        *,
        clock: Callable[[], datetime] | None = None,
        reference_rates: Callable[[], AbstractAsyncContextManager[ReferenceRates]] | None = None,
    ) -> None:
        self.feed = feed
        self.settings = settings
        self._clock = clock
        # How to open the daily reference rate (review R6a). Injected for tests;
        # by default the seam's factory builds it from settings.
        self._reference_rates = reference_rates or (lambda: open_reference_rates(settings))

    # -- helpers --------------------------------------------------------
    def _now(self) -> datetime:
        return self._clock() if self._clock is not None else datetime.now(UTC)

    def _store(self, conn: AsyncConnection) -> MarketDataStore:
        return MarketDataStore(conn, env=self.settings.market_data_env, venue=self.feed.venue)

    @property
    def symbols(self) -> tuple[str, ...]:
        """The catalogue, or ``BETA_SYMBOLS`` where the owner has overridden it.

        Spec 01 marks the eight symbols [confirm], so they are correctable
        without a release; ``plan_sync`` is what turns a wrong one into a
        failed sync rather than a missing instrument.
        """
        return tuple(self.settings.beta_symbols) or tuple(BY_SYMBOL)

    def _state(self, snapshot: PriceSnapshot, now: datetime) -> FeedState:
        return snapshot.state(
            now,
            stale_after_s=self.settings.stale_price_mark_seconds,
            blocked_after_s=self.settings.stale_price_block_seconds,
        )

    # -- 1. instrument sync --------------------------------------------
    async def sync_instruments(self, conn: AsyncConnection) -> SyncReport:
        """Read the product list and write the catalogue. Spec 01, hourly.

        The order is deliberate. The product list is checked against the
        catalogue first (``plan_sync``), then every surviving spec is checked
        against the table's own constraints, and only then is anything written
        - so a batch that is going to be refused is refused before it has
        changed a row, which is what "old specs kept" has to mean.
        """
        at = self._now()
        store = self._store(conn)

        try:
            venue_specs = await self.feed.product_specs()
        except VenueError as error:
            refusal = f"the product list could not be read ({type(error).__name__})"
            await store.beat(
                "marketdata:instruments", at=at, detail={"applied": False, "reason": refusal}
            )
            log.warning("instrument_sync.refused", reason=refusal)
            return SyncReport(at=at, applied=False, refusal=refusal)

        plan = plan_sync(venue_specs, expected=self.symbols)
        if not plan.ok:
            await store.beat(
                "marketdata:instruments",
                at=at,
                detail={"applied": False, "reason": plan.failure, "missing": list(plan.missing)},
            )
            log.warning("instrument_sync.refused", reason=plan.failure)
            return SyncReport(at=at, applied=False, plan=plan)

        problems = {
            symbol: spec_refusals(spec)
            for symbol, spec in plan.specs.items()
            if spec_refusals(spec)
        }
        if problems:
            refusal = "product sync refused; " + "; ".join(
                f"{symbol}: {'; '.join(reasons)}" for symbol, reasons in sorted(problems.items())
            )
            await store.beat(
                "marketdata:instruments", at=at, detail={"applied": False, "reason": refusal[:500]}
            )
            log.warning("instrument_sync.refused", reason=refusal)
            return SyncReport(at=at, applied=False, plan=plan, refusal=refusal)

        before = await store.spec_snapshot()

        written: list[str] = []
        listed: list[str] = []
        unlisted: dict[str, UnlistReason] = {}
        changed: dict[str, tuple[str, ...]] = {}

        for symbol, spec in plan.specs.items():
            book = await self._book_or_none(symbol)
            decision = listing_decision(
                spec, book, max_spread_bps=self.settings.spread_check_max_bps
            )
            instrument_id = await store.upsert_instrument(spec, decision, at=at)
            moved = await store.log_spec_changes(
                instrument_id, before=before.get(symbol), spec=spec, decision=decision, at=at
            )
            written.append(symbol)
            if moved:
                changed[symbol] = moved
            if decision.listed:
                listed.append(symbol)
            else:
                unlisted[symbol] = decision.reason or UnlistReason.NO_TWO_SIDED_BOOK
            _log_listing(decision)

        for symbol in await store.unlist_retired(self.symbols, at=at):
            unlisted[symbol] = UnlistReason.NOT_IN_THE_CATALOGUE
            changed[symbol] = ("listed",)
            log.warning(
                "instrument.unlisted",
                symbol=symbol,
                reason=str(UnlistReason.NOT_IN_THE_CATALOGUE.value),
            )

        await store.beat(
            "marketdata:instruments",
            at=at,
            detail={
                "applied": True,
                "written": len(written),
                "listed": len(listed),
                "unlisted": {s: str(r.value) for s, r in unlisted.items()},
            },
        )
        return SyncReport(
            at=at,
            applied=True,
            plan=plan,
            written=tuple(written),
            listed=tuple(listed),
            unlisted=unlisted,
            changed=changed,
        )

    async def _book_or_none(self, symbol: str) -> OrderBook | None:
        """The book for the spread check, or ``None`` if it cannot be read.

        ``None`` unlists the instrument (``NO_TWO_SIDED_BOOK``), which is the
        fail-closed answer: an instrument whose depth we cannot see is not one
        anybody should be sized into, and the open positions on it are
        untouched either way.
        """
        try:
            return await self.feed.order_book(
                symbol, levels=self.settings.orderbook_snapshot_levels
            )
        except VenueError as error:
            log.warning("spread_check.no_book", symbol=symbol, error=type(error).__name__)
            return None

    # -- 2. latest prices ----------------------------------------------
    async def ingest_latest_prices(
        self, conn: AsyncConnection, *, symbols: Sequence[str] | None = None
    ) -> PriceIngest:
        """Write ``prices_latest`` for each instrument, and beat its feed row.

        This is the job rule 11 rests on. Two things it does not do: it never
        stamps a price with our own clock, and it never drops a price for being
        old. An old price written honestly is what makes ``blocked`` work; an
        old price silently skipped leaves the previous one looking current.
        """
        at = self._now()
        store = self._store(conn)
        ids = await store.instrument_ids()
        wanted = tuple(symbols) if symbols is not None else self.symbols
        # What the last run saw, so a recovery can be told from a feed that
        # was fine all along (spec 01's `feed.recovered`).
        before = await store.feed_states()

        # The venue is asked for every ticker at once, then the rows are written
        # one by one on this connection. Asking one after another made each
        # pass take eight round trips, and the last symbol's price that much
        # older before a stop could see it (system review, finding 6).
        began = time.monotonic()
        synced = [s for s in wanted if ids.get(s) is not None]
        fetched = dict(
            zip(
                synced,
                await asyncio.gather(
                    *(self.feed.latest_price(s) for s in synced), return_exceptions=True
                ),
                strict=True,
            )
        )
        fetch_ms = int((time.monotonic() - began) * 1000)
        feeds: list[SymbolFeed] = []
        for symbol in wanted:
            instrument_id = ids.get(symbol)
            if instrument_id is None:
                feeds.append(SymbolFeed(symbol, FeedState.DOWN, error="not_synced"))
                continue
            feeds.append(await self._one_price(store, symbol, instrument_id, at, fetched[symbol]))

        for feed in feeds:
            _log_recovery(feed, was=before.get(feed.symbol))
            await store.beat(f"feed:{feed.symbol}", at=at, detail=feed.as_detail())

        result = PriceIngest(at=at, symbols=tuple(feeds))
        pass_ms = int((time.monotonic() - began) * 1000)
        log.info("marketdata.prices_pass", fetch_ms=fetch_ms, pass_ms=pass_ms, n=len(synced))
        await store.beat(
            "marketdata:prices",
            at=at,
            detail={
                "fetch_ms": fetch_ms,
                "pass_ms": pass_ms,
                "written": result.written,
                "worst_state": str(result.worst.value),
                "blocked": list(result.blocked),
            },
        )
        return result

    async def _one_price(
        self,
        store: MarketDataStore,
        symbol: str,
        instrument_id: UUID,
        at: datetime,
        fetched: PriceSnapshot | BaseException,
    ) -> SymbolFeed:
        if isinstance(fetched, VenueError):
            # No message in the record: rule 12. A venue error string can carry
            # the URL it failed on, and a URL can carry a query string.
            log.warning("feed.down", symbol=symbol, error=type(fetched).__name__)
            return SymbolFeed(symbol, FeedState.DOWN, error=type(fetched).__name__)
        if isinstance(fetched, BaseException):
            raise fetched  # not a venue answer: a bug, as loud as it was before
        snapshot = fetched

        state = self._state(snapshot, at)
        age = snapshot.age_seconds(at) if snapshot.mark is not None else None
        wrote = await store.write_price(instrument_id, snapshot)

        if state is FeedState.DOWN:
            log.warning("feed.down", symbol=symbol, reason="no mark price in a punctual ticker")
        elif state is FeedState.BLOCKED:
            log.warning("feed.blocked", symbol=symbol, age_seconds=str(round(age or 0, 3)))
        elif state is FeedState.STALE:
            log.info("feed.stale", symbol=symbol, age_seconds=str(round(age or 0, 3)))

        return SymbolFeed(symbol, state, age_seconds=age, wrote=wrote)

    # -- 3. order books -------------------------------------------------
    async def snapshot_order_books(
        self, conn: AsyncConnection, *, symbols: Sequence[str] | None = None
    ) -> BookIngest:
        """One depth snapshot per instrument. D7: every 30 s, 20 levels.

        The interval is the scheduler's (``ORDERBOOK_SNAPSHOT_INTERVAL_SECONDS``)
        and the depth is config too, so neither is a literal here. This is the
        body that runs each time.
        """
        at = self._now()
        store = self._store(conn)
        ids = await store.instrument_ids()
        wanted = tuple(symbols) if symbols is not None else self.symbols

        written = 0
        failed: dict[str, str] = {}
        for symbol in wanted:
            instrument_id = ids.get(symbol)
            if instrument_id is None:
                failed[symbol] = "not_synced"
                continue
            try:
                book = await self.feed.order_book(
                    symbol, levels=self.settings.orderbook_snapshot_levels
                )
            except VenueError as error:
                failed[symbol] = type(error).__name__
                continue
            await store.write_book(instrument_id, book)
            written += 1

        await store.beat(
            "marketdata:orderbooks",
            at=at,
            detail={
                "written": written,
                "levels": self.settings.orderbook_snapshot_levels,
                "failed": failed,
            },
        )
        return BookIngest(at=at, written=written, failed=failed)

    async def sweep_orderbook_snapshots(self, conn: AsyncConnection) -> SweepResult:
        """Drop snapshots past ``ORDERBOOK_SNAPSHOT_RETENTION_DAYS`` (D7, Q10)."""
        at = self._now()
        store = self._store(conn)
        before = at - timedelta(days=self.settings.orderbook_snapshot_retention_days)
        deleted = await store.sweep_orderbook_snapshots(before=before)
        await store.beat(
            "marketdata:orderbook_sweep",
            at=at,
            detail={"deleted": deleted, "before": before.isoformat()},
        )
        return SweepResult(at=at, deleted=deleted, before=before)

    # -- 4. candles -----------------------------------------------------
    async def ingest_candles(
        self,
        conn: AsyncConnection,
        *,
        resolutions: Sequence[Resolution] | None = None,
        symbols: Sequence[str] | None = None,
        bars: int | None = None,
    ) -> CandleIngest:
        """Backfill the stored resolutions. A re-run loads nothing twice.

        The window is ``bars`` of each resolution back from now
        (``CANDLE_BACKFILL_BARS``, Assumption). Asked for per resolution rather
        than as one time range, because 500 daily bars and 500 minute bars are
        not the same question and a single window would either starve the chart
        or re-fetch two years of minutes every run.
        """
        at = self._now()
        store = self._store(conn)
        ids = await store.instrument_ids()
        wanted = tuple(symbols) if symbols is not None else self.symbols
        wanted_res = tuple(resolutions) if resolutions is not None else STORED_RESOLUTIONS
        count = bars if bars is not None else self.settings.candle_backfill_bars

        written = 0
        refused = 0
        failed: dict[str, str] = {}
        for symbol in wanted:
            instrument_id = ids.get(symbol)
            if instrument_id is None:
                failed[symbol] = "not_synced"
                continue
            series_id = await store.ensure_series(instrument_id, symbol)
            for resolution in wanted_res:
                start = at - BARS[resolution] * count
                try:
                    series = await self.feed.candles(symbol, resolution, start, at)
                except VenueError as error:
                    failed[f"{symbol}:{resolution.value}"] = type(error).__name__
                    continue
                if series.is_backup:
                    # Belt and braces. This job only ever asks the venue's own
                    # adapter, so a backup series here would mean the feed
                    # lied about its source - and a Binance bar in the venue's
                    # own `displayable` series is a bar that could price a
                    # paper fill.
                    failed[f"{symbol}:{resolution.value}"] = f"source_{series.source}"
                    continue
                outcome = await store.write_candles(series_id, resolution, series.candles)
                written += outcome.written
                refused += len(outcome.refused)
                if outcome.refused:
                    log.warning(
                        "candles.refused",
                        symbol=symbol,
                        resolution=resolution.value,
                        bars=len(outcome.refused),
                        reason="high below low",
                    )

        await store.beat(
            "marketdata:candles",
            at=at,
            detail={"written": written, "refused": refused, "failed": failed},
        )
        return CandleIngest(at=at, written=written, refused=refused, failed=failed)

    # -- 5. funding -----------------------------------------------------
    async def ingest_funding(
        self,
        conn: AsyncConnection,
        *,
        symbols: Sequence[str] | None = None,
        hours: int | None = None,
    ) -> FundingIngest:
        """Settled and predicted funding, kept apart (``FUNDING_BACKFILL_HOURS``)."""
        at = self._now()
        store = self._store(conn)
        ids = await store.instrument_ids()
        wanted = tuple(symbols) if symbols is not None else self.symbols
        window = timedelta(
            hours=hours if hours is not None else self.settings.funding_backfill_hours
        )

        written = 0
        failed: dict[str, str] = {}
        for symbol in wanted:
            instrument_id = ids.get(symbol)
            if instrument_id is None:
                failed[symbol] = "not_synced"
                continue
            try:
                rates = await self.feed.funding(symbol, at - window, at)
            except VenueError as error:
                failed[symbol] = type(error).__name__
                continue
            written += await store.write_funding(instrument_id, list(rates))

        await store.beat("marketdata:funding", at=at, detail={"written": written, "failed": failed})
        return FundingIngest(at=at, written=written, failed=failed)

    # -- 6. the rupee rate ----------------------------------------------
    async def ingest_fx_rate(self, conn: AsyncConnection) -> FxIngest:
        """One ``USDINR`` observation, through the seam like everything else.

        Spec 01's default is "the venue's public rate if its API exposes one,
        else a daily reference rate". This is the first half: the pair is read
        as an ordinary ticker through ``VenueMarketData``, under the symbol in
        ``FX_USDINR_VENUE_SYMBOL``, so no second route to the venue is opened
        for it (``CLAUDE.md``: no mode may call a venue except through the
        adapter).

        **It is not known whether the venue lists that product.** There are no
        credentials here and the IP is not whitelisted, so when the ticker is
        absent this writes nothing and says why - and sizing then blocks on an
        FX rate older than ``FX_RATE_MAX_AGE_HOURS`` (rule 11) rather than
        multiplying every rupee figure by a number somebody guessed. The
        reference-daily half needs a source chosen with the owner, which is a
        licence question before it is a build one.
        """
        at = self._now()
        store = self._store(conn)
        symbol = self.settings.fx_usdinr_venue_symbol

        if self.settings.usd_inr_source == "fixed_config":
            # No venue call at all: there is nothing to ask. The constant is
            # written every run so the rate never ages past
            # FX_RATE_MAX_AGE_HOURS and blocks sizing - which is the point of
            # it, and also the reason it is dangerous. A fresh timestamp on an
            # unchanging number looks exactly like a working feed from the
            # outside, so `source` carries `fixed_config` and `source_ref` says
            # in words that a person typed it.
            fixed = self.settings.usd_inr_fixed_rate
            await store.write_fx_rate(
                ts=at,
                rate=fixed,
                source="fixed_config",
                source_ref="USD_INR_FIXED_RATE, a constant set by hand; no source is wired",
            )
            await store.beat(
                "marketdata:fx",
                at=at,
                detail={"ok": True, "source": "fixed_config", "rate": str(fixed)},
            )
            log.info("fx.fixed", rate=str(fixed))
            return FxIngest(at=at, rate=fixed, source="fixed_config")

        if self.settings.usd_inr_source == "reference_daily":
            return await self._ingest_reference_fx(store, at)

        try:
            snapshot = await self.feed.latest_price(symbol)
        except VenueError as error:
            reason = (
                f"the venue did not answer for {symbol} ({type(error).__name__}); no "
                "rupee rate was written, so sizing blocks once the last one is over "
                "FX_RATE_MAX_AGE_HOURS old"
            )
            await store.beat("marketdata:fx", at=at, detail={"ok": False, "reason": reason})
            log.warning("fx.unavailable", symbol=symbol, error=type(error).__name__)
            return FxIngest(at=at, reason=reason)

        rate = _fx_rate(snapshot)
        if rate is None or rate <= 0:
            reason = f"{symbol} answered with no usable price, so no rupee rate was written"
            await store.beat("marketdata:fx", at=at, detail={"ok": False, "reason": reason})
            log.warning("fx.unusable", symbol=symbol)
            return FxIngest(at=at, reason=reason)

        source = self.settings.usd_inr_source
        await store.write_fx_rate(ts=snapshot.ts, rate=rate, source=source, source_ref=symbol)
        await store.beat(
            "marketdata:fx",
            at=at,
            detail={"ok": True, "source": source, "ts": snapshot.ts.isoformat()},
        )
        return FxIngest(at=at, rate=rate, source=source)

    async def _ingest_reference_fx(self, store: MarketDataStore, at: datetime) -> FxIngest:
        """The daily reference rate, with the configured constant as the fallback (R6a).

        Stamped with the time we read it, not the reference date: the ECB
        publishes on working days only, so Monday morning's rate is Friday's,
        and a 48 h age rule on the reference date would block every Monday. The
        reference date goes in ``source_ref``, and an answer more than
        ``_REFERENCE_MAX_DAYS`` old is refused as a service that stopped
        updating.

        When the read fails, a reference rate stored inside
        ``FX_RATE_MAX_AGE_HOURS`` stays in force and nothing is written. Only
        when there is none does the constant go in, under ``fixed_config`` - so
        the beta never runs worse than it did on the constant alone, and a row
        always says which it was.
        """
        settings = self.settings
        reason: str | None = None
        try:
            async with self._reference_rates() as reference:
                answer = await reference.usd_inr()
        except VenueError as error:
            reason = f"the reference rate could not be read ({type(error).__name__})"
        else:
            if not settings.fx_reference_min_rate <= answer.rate <= settings.fx_reference_max_rate:
                reason = f"the reference rate {answer.rate} is outside the sane band"
            elif (at.date() - answer.as_of).days > _REFERENCE_MAX_DAYS:
                reason = f"the reference rate is of {answer.as_of}, too old to use"
            else:
                await store.write_fx_rate(
                    ts=at, rate=answer.rate, source="reference_daily", source_ref=answer.source_ref
                )
                await store.beat(
                    "marketdata:fx",
                    at=at,
                    detail={
                        "ok": True,
                        "source": "reference_daily",
                        "as_of": answer.as_of.isoformat(),
                    },
                )
                log.info("fx.reference", rate=str(answer.rate), as_of=answer.as_of.isoformat())
                return FxIngest(at=at, rate=answer.rate, source="reference_daily")

        max_age = timedelta(hours=settings.fx_rate_max_age_hours)
        last = await store.latest_fx(source="reference_daily")
        if last is not None and at - last <= max_age:
            await store.beat(
                "marketdata:fx",
                at=at,
                detail={"ok": False, "reason": reason, "kept": last.isoformat()},
            )
            log.warning("fx.reference_kept", reason=reason)
            return FxIngest(at=at, reason=reason)

        fixed = settings.usd_inr_fixed_rate
        await store.write_fx_rate(
            ts=at,
            rate=fixed,
            source="fixed_config",
            source_ref="fallback to USD_INR_FIXED_RATE: no reference rate in force",
        )
        await store.beat(
            "marketdata:fx",
            at=at,
            detail={"ok": False, "reason": reason, "fallback": str(fixed)},
        )
        log.warning("fx.reference_fallback", reason=reason, rate=str(fixed))
        return FxIngest(at=at, rate=fixed, source="fixed_config", reason=reason)


_REFERENCE_MAX_DAYS: Final = 5
"""Assumption (review R6a): a reference rate more than five days old is a
service that stopped updating, not a long weekend (Easter is four)."""


def _fx_rate(snapshot: PriceSnapshot) -> Decimal | None:
    """Rupees per dollar from a ticker: mark, else last, else the mid.

    In that order because the mark is the venue's own index and the one figure
    it stands behind; the mid of a wide book is the least trustworthy of the
    three and is why it comes last rather than first.
    """
    if snapshot.mark is not None:
        return snapshot.mark
    if snapshot.last is not None:
        return snapshot.last
    if snapshot.best_bid is not None and snapshot.best_ask is not None:
        return (snapshot.best_bid + snapshot.best_ask) / 2
    return None


def _log_recovery(feed: SymbolFeed, *, was: str | None) -> None:
    """Spec 01's ``feed.recovered``, which only exists as a comparison.

    Logged when a symbol that was refusing entries is taking them again. Not
    emitted on a first sight - no previous row means no recovery, and a feed
    that has always been fine has nothing to recover from.

    ``feed.connected`` is the one event in spec 01's list that is not here: it
    belongs to the public WebSocket, and the socket address is unconfirmed, so
    the default is the REST poll these jobs are. See ``jobs.py``.
    """
    if was is None or not feed.allows_new_entries:
        return
    if FeedState(was).allows_new_entries:
        return
    log.info(
        "feed.recovered",
        symbol=feed.symbol,
        was=was,
        state=str(feed.state.value),
        age_seconds=None if feed.age_seconds is None else str(round(feed.age_seconds, 3)),
    )


def _log_listing(decision: ListingDecision) -> None:
    """Spec 01's ``instrument.listed`` / ``instrument.unlisted``.

    Logged rather than written to ``events``: that table's rows are per user
    and carry a stated preference, and an instrument becoming untradeable
    belongs to nobody. What changed is in ``instrument_spec_log``, which is a
    row and is written in the same transaction.
    """
    if decision.listed:
        log.info(
            "instrument.listed",
            symbol=decision.symbol,
            spread_bps=None if decision.spread_bps is None else str(round(decision.spread_bps, 3)),
        )
    else:
        log.warning(
            "instrument.unlisted",
            symbol=decision.symbol,
            reason=str((decision.reason or UnlistReason.NO_TWO_SIDED_BOOK).value),
            spread_bps=None if decision.spread_bps is None else str(round(decision.spread_bps, 3)),
        )
