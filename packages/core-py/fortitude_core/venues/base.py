"""The venue adapter seam. CLAUDE.md, under "Architecture".

Two protocols, split by what they need rather than by what they do:

- :class:`VenueMarketData` reads prices, order books, candles, funding and
  product specs. **It takes no credentials and has no method that can place
  anything.** That is not a convention — it is the whole reason the split
  exists. The type signature is what makes "the market-data adapter cannot
  trade" checkable instead of merely intended.
- :class:`Venue` is the order side: place, cancel, positions, fills, balance.
  In the beta its only implementation is the paper venue in
  ``services/engine/fortitude_engine/paper``.

**Nothing outside ``fortitude_core.venues`` may import a concrete adapter or
hold an HTTP or WebSocket client for a venue.** Three import-linter contracts
enforce it (``.importlinter``), and ``scripts/check_no_order_calls.sh`` catches
the string form — a private endpoint path or a signing header — which after the
paper-trading pivot is forbidden everywhere, including here. This module reaches
the venue's *public* endpoints and nothing else.

**Why protocols and not base classes.** The fake feed in
``fortitude_core.testing.fake_venue`` has to be substitutable for the real
adapter in every test, and CI never calls the network. A ``Protocol`` means the
fake satisfies the seam by having the right shape, with no inheritance and no
import of the real adapter — so a test that uses the fake cannot accidentally
drag a live client into the process.

Every price, size and rate here is :class:`~decimal.Decimal`. Not one is a
float: these values flow into the sizing calculation, and a float cannot hold
0.01 (see ``fortitude_core.money``). Rupees do not appear in this module at all
— the venue quotes dollars, and the conversion happens once, in
``fortitude_core.contracts``, against a rate from ``fx_rates``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol, runtime_checkable

__all__ = [
    "BackupHistory",
    "BackupSeriesPlan",
    "Candle",
    "CandleSeries",
    "FeedState",
    "FundingRate",
    "MarketHoursProfile",
    "OrderBook",
    "OrderBookLevel",
    "PriceSnapshot",
    "ProductSpec",
    "ReferenceRate",
    "ReferenceRates",
    "Resolution",
    "Venue",
    "VenueBadResponse",
    "VenueError",
    "VenueMarketData",
    "VenueName",
    "VenueRateLimited",
    "VenueUnavailable",
]


# ---------------------------------------------------------------------------
# What can go wrong, as part of the seam rather than of one adapter
# ---------------------------------------------------------------------------
#
# These four started in `delta/market_data.py`, which made them unusable by the
# callers that most need them: the import-linter contract
# `concrete-adapters-are-private-to-the-seam` means a job body cannot name the
# adapter's module, so `except VenueUnavailable` was out of reach and the only
# option was `except Exception`. A caller that cannot tell "the venue is down,
# retry" from "the payload changed shape, stop retrying" is a feed that looks
# busy while delivering nothing.
#
# The adapter still raises them and still re-exports them, so nothing that
# imported them from there had to change.


class VenueError(RuntimeError):
    """Anything a venue did that we could not use."""


class VenueUnavailable(VenueError):
    """The venue could not be reached, or returned 5xx. Retryable."""


class VenueRateLimited(VenueError):
    """429. Retryable, but only after backing off - see the rate budget."""


class VenueBadResponse(VenueError):
    """A 2xx whose body we could not parse.

    Deliberately distinct from :class:`VenueUnavailable`: an outage is
    transient and a shape change is not, and retrying the second for ever is
    how a feed looks busy while delivering nothing.
    """


class VenueName(StrEnum):
    """The venues the schema knows: the one prices come from, and the paper one.

    A ``StrEnum`` so it compares equal to the ``text`` the database stores,
    which is how ``instruments.venue`` is modelled (enums are ``text`` with a
    ``CHECK``, not Postgres enum types).
    """

    DELTA_INDIA = "delta_india"
    """Where every price, book, candle and funding rate comes from."""

    PAPER = "paper"
    """The paper venue - the only thing that fills an order in this beta.

    RECONCILE item 2's last line. ``PaperVenue.venue`` is ``"paper"``, so
    without this member nothing that fills an order could name its venue in
    the type the seam declares, and the engine had to type that field ``str``.

    It is **not** a market-data venue and never will be: the paper venue prices
    its fills from ``orderbook_snapshots``, which ``DELTA_INDIA`` wrote. The
    only column constrained to ``delta_india`` is ``instruments.venue``, and
    nothing inserts a paper instrument - ``env`` carries the paper/real
    distinction on every other table.
    """


class Resolution(StrEnum):
    """The candle resolutions we store.

    Spec 01: 1m, 15m, 1h and 1d are stored; anything else is built on read.
    Storing every resolution a chart might ask for would be the same data four
    more times.
    """

    MINUTE = "1m"
    QUARTER_HOUR = "15m"
    HOUR = "1h"
    DAY = "1d"


class FeedState(StrEnum):
    """How much the feed can currently be trusted.

    Rule 11, fail closed: ``BLOCKED`` and ``DOWN`` refuse new entries, and
    nothing refuses a cancel, a stop or a reduce-only close. The thresholds are
    config (``STALE_PRICE_MARK_SECONDS``, ``STALE_PRICE_BLOCK_SECONDS``), not
    literals, because spec 01 marks the feed timings as tunable.
    """

    FRESH = "fresh"
    STALE = "stale"
    """Older than STALE_PRICE_MARK_SECONDS. Shown with its age; still tradeable."""

    BLOCKED = "blocked"
    """Older than STALE_PRICE_BLOCK_SECONDS. New entries refused."""

    DOWN = "down"
    """No message and a failed REST ping. New entries refused."""

    @property
    def allows_new_entries(self) -> bool:
        """Rule 11 in one place, so no caller has to re-derive it.

        A caller that asks ``state == FRESH`` would refuse a stale price, which
        is wrong; one that asks ``state != DOWN`` would allow a blocked one,
        which is worse.
        """
        return self in (FeedState.FRESH, FeedState.STALE)


class MarketHoursProfile(StrEnum):
    """Which calendar an instrument follows.

    Matches the ``instruments.market_hours_profile`` CHECK. See
    ``fortitude_core.market_hours``: these are not cosmetic labels, they decide
    whether an entry is allowed right now.
    """

    US_EQUITY = "us_equity"
    """Mon-Fri 09:30-16:00 New York, NYSE holidays, 13:00 early closes."""

    GOLD_24X5 = "gold_24x5"
    """Closed Fri 17:00 to Sun 18:00 New York (Assumption; see spec 01)."""

    ALWAYS = "always"
    """No session. Used by the fake feed and by crypto-only instruments."""


@dataclass(frozen=True, slots=True)
class ProductSpec:
    """One instrument as the venue describes it, read from the public product list.

    This is the adapter's output, not the database row: it carries the venue's
    own view, and the sync maps it onto ``instruments``. Keeping the two apart
    is what lets the venue rename a field without a migration.

    The margin fields are optional because a venue may not publish them (the
    live payload does, for every perpetual). ``None`` means "the venue did not
    tell us", which is different from zero, and migration 0019's
    ``instruments_listed_needs_margin_fields`` stops a ``None`` reaching a
    tradeable instrument.
    """

    symbol: str
    product_id: int
    contract_value: Decimal
    quoting_asset: str
    settling_asset: str
    tick_size: Decimal
    min_size_contracts: int
    maker_fee_rate: Decimal
    taker_fee_rate: Decimal
    max_leverage_venue: Decimal
    funding_interval_hours: int

    underlying_symbol: str | None = None
    contract_unit: str = ""

    initial_margin_fraction: Decimal | None = None
    maintenance_margin_fraction: Decimal | None = None
    liquidation_fee_rate: Decimal | None = None
    max_leverage_notional: Decimal | None = None
    impact_size_contracts: int | None = None

    @property
    def has_margin_fields(self) -> bool:
        """Can a liquidation price be computed from this? Rule 11.

        The sync checks this before it sets ``listed``, so that the schema
        constraint is a backstop rather than the first line of defence.
        """
        return (
            self.initial_margin_fraction is not None
            and self.maintenance_margin_fraction is not None
        )


@dataclass(frozen=True, slots=True)
class PriceSnapshot:
    """The current prices for one instrument, and how stale they are.

    ``mark`` is the one that matters. Rule 2 triggers every stop on mark price,
    and unrealised PnL and the liquidation price are marked the same way: a
    venue marks on its own index, and last price diverges from it exactly when
    a thin book is being wicked — which is exactly when a stop fires.
    """

    symbol: str
    ts: datetime
    mark: Decimal | None = None
    index_price: Decimal | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    last: Decimal | None = None

    def age_seconds(self, now: datetime) -> Decimal:
        """How old this snapshot is, as an exact decimal.

        ``Decimal`` rather than ``float`` because the result is compared against
        config thresholds and shown to the trader ("Price 14 s old"), and
        because ``check_no_float_money.py`` is right to object to a float in a
        module the sizing path imports.
        """
        if now.tzinfo is None or self.ts.tzinfo is None:
            raise ValueError(
                "both timestamps must be timezone-aware; a naive one means "
                "guessing a timezone, and a wrong guess here reads as a fresh price"
            )
        return Decimal(str((now - self.ts).total_seconds()))

    def state(self, now: datetime, *, stale_after_s: int, blocked_after_s: int) -> FeedState:
        """Classify this snapshot's age. Thresholds come from config.

        A missing mark price is ``DOWN``, not ``FRESH``: a snapshot that
        arrived on time carrying nothing is the case a naive age check reads as
        perfectly good.
        """
        if self.mark is None:
            return FeedState.DOWN
        age = self.age_seconds(now)
        if age >= blocked_after_s:
            return FeedState.BLOCKED
        if age >= stale_after_s:
            return FeedState.STALE
        return FeedState.FRESH


@dataclass(frozen=True, slots=True)
class OrderBookLevel:
    """One price level. ``size`` is in contracts."""

    price: Decimal
    size: Decimal


@dataclass(frozen=True, slots=True)
class OrderBook:
    """A depth snapshot, best first on both sides.

    Module 2 fills paper orders against this, which is why the whole shape is
    carried rather than just the best bid and ask: a market order larger than
    the top level walks the book, and a fill price that ignored that would
    flatter every backtest.
    """

    symbol: str
    ts: datetime
    bids: Sequence[OrderBookLevel] = field(default_factory=tuple)
    asks: Sequence[OrderBookLevel] = field(default_factory=tuple)
    venue_sequence: int | None = None

    @property
    def best_bid(self) -> Decimal | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Decimal | None:
        return self.asks[0].price if self.asks else None

    @property
    def spread_bps(self) -> Decimal | None:
        """The spread in basis points of the mid, or ``None`` on a one-sided book.

        This is what the listing check in spec 01 measures against
        ``SPREAD_CHECK_MAX_BPS`` (Assumption: 30). Measured against the mid
        rather than the bid so that a wide book reads the same whichever side
        you stand on.
        """
        bid, ask = self.best_bid, self.best_ask
        if bid is None or ask is None:
            return None
        mid = (bid + ask) / 2
        if mid <= 0:
            return None
        return (ask - bid) / mid * Decimal(10_000)


@dataclass(frozen=True, slots=True)
class Candle:
    """One OHLCV bar, opening at ``ts``."""

    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class CandleSeries:
    """Candles plus where they came from.

    ``source`` is on the series, not optional metadata beside it. Spec 01 says
    a backup chart is labelled with its source and that Binance rows never
    reach a paper fill; a caller that has to look somewhere else to find out
    which it is holding will eventually not look.
    """

    symbol: str
    resolution: Resolution
    candles: Sequence[Candle]
    source: str
    """``delta``, ``binance`` or ``underlying`` — matches ``series.source``."""

    @property
    def is_backup(self) -> bool:
        """True for anything that must never price a paper fill."""
        return self.source != "delta"


@dataclass(frozen=True, slots=True)
class FundingRate:
    """One funding observation.

    Funding is a first-class cost: on anything held beyond a few hours it is
    usually larger than the fees. ``predicted`` separates "what will this cost
    me to hold" from "what did it cost" — the venue publishes a predicted rate
    before it settles, and a backtest that used the prediction as history would
    be marking its own homework.
    """

    ts: datetime
    rate: Decimal
    interval_hours: int
    predicted: bool = False


@runtime_checkable
class VenueMarketData(Protocol):
    """Public market data. No credentials, and nothing that can place an order.

    ``runtime_checkable`` so a test can assert the fake feed satisfies the seam.
    That only checks method *names*, not signatures, which is why the fake is
    also type-checked against this protocol by mypy — the two together are what
    make the substitution real.
    """

    @property
    def venue(self) -> VenueName:
        """Which venue this adapter speaks to."""
        ...

    async def product_specs(self) -> Sequence[ProductSpec]:
        """Every product the venue lists, from the public product endpoint."""
        ...

    async def latest_price(self, symbol: str) -> PriceSnapshot:
        """Mark, index, best bid and ask, and last, as of now."""
        ...

    async def order_book(self, symbol: str, *, levels: int) -> OrderBook:
        """Up to ``levels`` levels a side. A thin book may return fewer."""
        ...

    async def candles(
        self,
        symbol: str,
        resolution: Resolution,
        start: datetime,
        end: datetime,
    ) -> CandleSeries:
        """Historical bars in ``[start, end)``."""
        ...

    async def funding(self, symbol: str, start: datetime, end: datetime) -> Sequence[FundingRate]:
        """Settled and predicted funding rates in ``[start, end)``."""
        ...


@dataclass(frozen=True, slots=True)
class BackupSeriesPlan:
    """One instrument's backup daily series, described without naming its source.

    The loader that stores these rows lives in ``fortitude_engine.marketdata``,
    which may not import ``fortitude_core.venues.binance`` — not even the
    symbol map, because ``concrete-adapters-are-private-to-the-seam`` counts
    chains. So the seam hands out a plan as plain data
    (:func:`~fortitude_core.venues.factory.backup_history_plan`) and the loader
    works from that. The engine ends up with no knowledge of which third party
    this is, which is the right amount for it to have.

    ``series_source`` and ``licence_tag`` are written to the ``series`` row
    verbatim, so the database says where a bar came from and whether it may be
    shown. Gold's is ``displayable`` on a pre-existing (Assumption) about
    Binance's terms; oil's is ``internal`` and cannot be anything else.
    """

    symbol: str
    """Our instrument symbol, e.g. ``OILUSD``."""

    source_symbol: str
    """The symbol at the backup source, e.g. ``CLUSDT``. Internal; never shown."""

    series_source: str
    """Goes into ``series.source``. Never ``delta``."""

    licence_tag: str
    """``displayable`` or ``internal``. R16: ``internal`` never reaches a screen."""

    levels_track: bool
    """Whether the two series trade at comparable prices, not merely shapes.

    False means the series may feed a scale-free statistic (how often a day
    moved 1%) and may never be a chart, a mark or a fill. Oil's backup is WTI
    at a 60% level offset, so this is False for it.
    """

    history_days: int | None = None
    """How far back to load, in days, or ``None`` for the default window.

    Set for an instrument whose backup series the strategy desk reads (gold):
    the desk needs years, the stop-odds count needs 90 days (ADR 0009).
    """

    def __post_init__(self) -> None:
        if self.history_days is not None and self.history_days <= 0:
            raise ValueError(f"{self.symbol}: history_days must be positive")
        if self.series_source == "delta":
            raise ValueError(
                f"{self.symbol}: a backup plan cannot claim to be the venue's own series"
            )
        if not self.levels_track and self.licence_tag != "internal":
            raise ValueError(
                f"{self.symbol}: levels that do not track the venue's cannot be displayable"
            )


@runtime_checkable
class BackupHistory(Protocol):
    """Deep history from somewhere that is **not** the venue. Candles, and nothing else.

    Why this exists rather than reusing :class:`VenueMarketData`: the loader
    that stores backup bars lives in ``fortitude_engine``, and the
    import-linter contract ``concrete-adapters-are-private-to-the-seam``
    forbids anything outside ``fortitude_core.venues`` from naming
    ``BinanceHistory``. Without a protocol here, the only ways to write that
    loader are to weaken the contract or to put a second httpx client in the
    engine. Both are worse than one more protocol.

    **Deliberately one method.** No product specs, no order book, no funding
    and no mark price, because a backup source may not stand in for the venue
    anywhere a *price* is needed — only where a *shape* is. ``CLUSDT`` tracks
    the venue's oil at a 60% level offset (ADR 0006), so a caller that could
    ask this for a price would eventually get one and believe it. The one thing
    this must never do is price a paper fill, and
    ``paper-fills-never-use-backup-history`` keeps the paper venue away from
    the concrete implementation; this protocol keeps the temptation out of the
    shape.

    Every series it returns has ``source != "delta"``, so
    :attr:`CandleSeries.is_backup` is true and
    :func:`~fortitude_core.venues.binance.history.labelled` can refuse it.
    """

    async def candles(
        self,
        symbol: str,
        resolution: Resolution,
        start: datetime,
        end: datetime,
        *,
        limit: int = 1000,
    ) -> CandleSeries:
        """One page of bars in ``[start, end)``, oldest first.

        ``limit`` is a page size, not a window: a caller wanting more than one
        page walks ``start`` forward. Paging is the caller's job because only
        the caller knows whether a short page means "no more data" or "the
        source capped us".
        """
        ...


@dataclass(frozen=True, slots=True)
class ReferenceRate:
    """Rupees per dollar, the day it is the reference for, and where it came from."""

    rate: Decimal
    as_of: date
    source_ref: str


class ReferenceRates(Protocol):
    """A once-a-day reference figure that is not the venue's (review R6a).

    One method: rupees per dollar. Deliberately not a price feed - it is
    published once a working day, it never prices a fill, and a caller that
    cannot read it keeps its configured constant. Implementations live in
    ``fortitude_core.venues.reference`` and are built by
    ``fortitude_core.venues.factory.open_reference_rates``.

    Raises :class:`VenueUnavailable` when the source cannot be reached and
    :class:`VenueBadResponse` when its answer is unusable.
    """

    async def usd_inr(self) -> ReferenceRate: ...


@runtime_checkable
class Venue(Protocol):
    """The order side. In the beta, only the paper venue implements this.

    Deliberately narrow: place, cancel, positions, fills, balance. There is no
    ``set_leverage`` call separate from placing, because rule 2 says leverage is
    set explicitly on every order — a separate call is a way for an order to
    inherit a leverage nobody chose for it.

    Every method takes the Fortitude order ID the caller already allocated.
    ``order_send_ledger`` records it before this protocol is called, so a retry
    reuses it and a restart mid-send never places twice.
    """

    @property
    def venue(self) -> VenueName: ...

    async def place_bracket(
        self,
        *,
        client_order_id: str,
        symbol: str,
        side: str,
        size_contracts: int,
        leverage: Decimal,
        entry_price: Decimal | None,
        stop_price: Decimal,
        target_price: Decimal | None,
        reduce_only: bool = False,
    ) -> object:
        """Entry, stop and optional target as one unit.

        A bracket rather than three calls because rule 2 says a position
        without a stop is cancelled: if the stop is a separate request, there
        is a window in which the position exists and the stop does not, and
        that window is where the rule gets broken.
        """
        ...

    async def cancel_order(self, *, client_order_id: str) -> object: ...

    async def close_position(self, *, client_order_id: str, symbol: str) -> object: ...

    async def positions(self) -> Sequence[object]: ...

    async def fills(self, *, since: datetime) -> Sequence[object]: ...

    async def balance(self) -> Decimal:
        """Account equity in the settling asset."""
        ...
