"""The offline venue. Substitutable for the real adapter, with no network.

CLAUDE.md: "Fake the venue feed; CI never calls the network." This is that
fake. It satisfies :class:`~fortitude_core.venues.base.VenueMarketData` by
shape, not by inheritance, so a test using it cannot drag a live client into
the process — and mypy checks the substitution, because
:func:`as_market_data` returns the protocol type and would fail to type-check
if the shape ever drifted.

**It is scriptable, because the interesting cases are all failures.** Spec 01's
acceptance tests for the adapter are about a dropped socket, a price going
stale at 10 s and blocked at 30 s, a renamed symbol failing the sync, an older
message arriving after a newer one, and the request budget shedding at 8,000.
None of those can be provoked against a real venue on demand. So this fake has
a clock you set, a connection you can drop, and prices you move by hand.

**It has no credentials, because the protocol it implements has none.** There
is nothing to sign and no private path to answer: the pre-pivot version of this
file verified signatures so that a signing bug failed in CI rather than on
testnet, and that file's whole reason for existing went with the signer.

Deliberately not a mock. A mock asserts that a call was made; this answers the
call, which is what lets a test say "the price went stale and the engine
refused an entry" instead of "the engine called latest_price twice".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fortitude_core.venues.base import (
    Candle,
    CandleSeries,
    FundingRate,
    OrderBook,
    OrderBookLevel,
    PriceSnapshot,
    ProductSpec,
    Resolution,
    VenueBadResponse,
    VenueMarketData,
    VenueName,
    VenueUnavailable,
)

__all__ = ["FakeVenueDown", "FakeVenueMarketData", "as_market_data", "default_specs"]

_EPOCH = datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)

# Spec 01's eight beta symbols, with (Assumption) plausible specs. They are NOT
# the venue's: the real payload (tests/fixtures/venue/sample/products.json)
# differs, e.g. gold is 1% margin and a 4-hour funding interval, not 2% and 8.
# What these are for is exercising the sync and the catalogue, not for pricing
# anything.
_DEFAULTS: tuple[tuple[str, int, str, str, str], ...] = (
    # symbol, product_id, contract_value, mark, hours profile
    ("XAUTUSD", 90_001, "0.001", "4120.00", "gold_24x5"),
    ("SLVONUSD", 90_002, "0.1", "52.40", "us_equity"),
    ("OILUSD", 90_003, "1", "71.80", "us_equity"),
    ("QQQBUSD", 90_004, "0.01", "612.40", "us_equity"),
    ("SPYBUSD", 90_005, "0.01", "694.20", "us_equity"),
    ("NVDABUSD", 90_006, "0.1", "186.50", "us_equity"),
    ("TSLABUSD", 90_007, "0.1", "438.90", "us_equity"),
    ("AAPLBUSD", 90_008, "0.1", "271.30", "us_equity"),
)


class FakeVenueDown(VenueUnavailable):
    """The fake is pretending the venue is unreachable.

    A distinct type so a test can assert the adapter handled an outage rather
    than that some exception happened - and a **subclass of the seam's own**
    :class:`~fortitude_core.venues.base.VenueUnavailable`, so that a caller
    written as ``except VenueUnavailable`` is exercised by this fake rather
    than merely hoped at. A fake whose failures are a different type from the
    adapter's leaves every caller's error handling untested, which is the one
    thing a substitutable fake must not do.
    """


def default_specs() -> list[ProductSpec]:
    """The eight beta instruments, as the product endpoint would describe them."""
    return [
        ProductSpec(
            symbol=symbol,
            product_id=product_id,
            contract_value=Decimal(contract_value),
            quoting_asset="USD",
            settling_asset="USD",
            tick_size=Decimal("0.01"),
            min_size_contracts=1,
            maker_fee_rate=Decimal("0.0002"),
            taker_fee_rate=Decimal("0.0005"),
            max_leverage_venue=Decimal(20),
            funding_interval_hours=8,
            initial_margin_fraction=Decimal("0.02"),
            maintenance_margin_fraction=Decimal("0.01"),
            liquidation_fee_rate=Decimal("0.0005"),
            impact_size_contracts=100,
        )
        for symbol, product_id, contract_value, _mark, _profile in _DEFAULTS
    ]


class FakeVenueMarketData:
    """A venue that answers from memory, on a clock you control.

    Every knob here exists because spec 01 names a case that needs it::

        feed = FakeVenueMarketData()
        feed.advance(seconds=31)          # the price is now blocked
        feed.go_down()                    # REST and socket both fail
        feed.recover()
        feed.rename("XAUTUSD", "XAUT2USD")  # the sync must fail, not adapt
        feed.set_price("OILUSD", mark=Decimal("70"))
    """

    def __init__(
        self,
        *,
        now: datetime | None = None,
        specs: Sequence[ProductSpec] | None = None,
        spread_bps: Decimal = Decimal(4),
    ) -> None:
        self._now = now or _EPOCH
        self._specs = {spec.symbol: spec for spec in (specs or default_specs())}
        self._marks = {symbol: Decimal(mark) for symbol, _pid, _cv, mark, _profile in _DEFAULTS}
        # Prices for any spec the caller supplied that is not one of the eight.
        for symbol in self._specs:
            self._marks.setdefault(symbol, Decimal(100))

        self._spread_bps = spread_bps
        self._down = False
        self._price_ts: dict[str, datetime] = dict.fromkeys(self._specs, self._now)
        self.request_count = 0
        """Every call counts, so a test can assert the rate budget is respected."""

    # -- the protocol ---------------------------------------------------

    @property
    def venue(self) -> VenueName:
        return VenueName.DELTA_INDIA

    async def product_specs(self) -> Sequence[ProductSpec]:
        self._tick()
        return list(self._specs.values())

    async def latest_price(self, symbol: str) -> PriceSnapshot:
        self._tick()
        spec = self._require(symbol)
        mark = self._marks[spec.symbol]
        half = mark * self._spread_bps / Decimal(20_000)
        return PriceSnapshot(
            symbol=spec.symbol,
            ts=self._price_ts[spec.symbol],
            mark=mark,
            index_price=mark,
            best_bid=mark - half,
            best_ask=mark + half,
            last=mark,
        )

    async def order_book(self, symbol: str, *, levels: int) -> OrderBook:
        self._tick()
        spec = self._require(symbol)
        mark = self._marks[spec.symbol]
        half = mark * self._spread_bps / Decimal(20_000)
        tick = spec.tick_size

        # Each level one tick further out and a little larger, which is enough
        # shape for a replay to walk and obviously synthetic to a reader.
        bids = tuple(
            OrderBookLevel(price=mark - half - tick * i, size=Decimal(10 + i))
            for i in range(levels)
        )
        asks = tuple(
            OrderBookLevel(price=mark + half + tick * i, size=Decimal(10 + i))
            for i in range(levels)
        )
        return OrderBook(
            symbol=spec.symbol,
            ts=self._price_ts[spec.symbol],
            bids=bids,
            asks=asks,
            venue_sequence=self.request_count,
        )

    async def candles(
        self, symbol: str, resolution: Resolution, start: datetime, end: datetime
    ) -> CandleSeries:
        self._tick()
        spec = self._require(symbol)
        mark = self._marks[spec.symbol]
        step = _STEP[resolution]

        candles: list[Candle] = []
        at = start
        while at < end:
            candles.append(
                Candle(
                    ts=at,
                    open=mark,
                    high=mark + spec.tick_size,
                    low=mark - spec.tick_size,
                    close=mark,
                    volume=Decimal(1_000),
                )
            )
            at += step

        return CandleSeries(
            symbol=spec.symbol, resolution=resolution, candles=candles, source="delta"
        )

    async def funding(self, symbol: str, start: datetime, end: datetime) -> Sequence[FundingRate]:
        self._tick()
        spec = self._require(symbol)
        step = timedelta(hours=spec.funding_interval_hours)

        rates: list[FundingRate] = []
        at = start
        while at < end:
            rates.append(
                FundingRate(
                    ts=at,
                    rate=Decimal("0.0001"),
                    interval_hours=spec.funding_interval_hours,
                )
            )
            at += step
        return rates

    # -- the knobs ------------------------------------------------------

    @property
    def now(self) -> datetime:
        return self._now

    def advance(self, *, seconds: float = 0, hours: float = 0) -> None:
        """Move the clock forward WITHOUT refreshing any price.

        That is the whole point: the prices keep their old timestamps, so they
        age. ``advance(seconds=31)`` is how a test reaches `blocked`.
        """
        self._now += timedelta(seconds=seconds, hours=hours)

    def go_down(self) -> None:
        """REST and the socket both fail. Every call raises ``FakeVenueDown``."""
        self._down = True

    def recover(self, *, refresh_prices: bool = True) -> None:
        self._down = False
        if refresh_prices:
            self._price_ts = dict.fromkeys(self._specs, self._now)

    def set_price(self, symbol: str, mark: Decimal, *, stamp: bool = True) -> None:
        """Move a price. ``stamp=False`` leaves the timestamp alone.

        ``stamp=False`` exists for the out-of-order case: spec 01 says an older
        message must never move a price back, and the only way to test that is
        to deliver one.
        """
        self._require(symbol)
        self._marks[symbol] = mark
        if stamp:
            self._price_ts[symbol] = self._now

    def set_spread_bps(self, spread_bps: Decimal) -> None:
        """Widen the book, to drive the listing check over its bar."""
        self._spread_bps = spread_bps

    def rename(self, old: str, new: str) -> None:
        """Rename a product, as the venue might between syncs.

        Spec 01: "Symbol renamed in product list -> sync fails; old specs
        kept." The sync must refuse rather than quietly adopt the new name,
        because the thing it would be adopting is an instrument nobody has
        checked.
        """
        spec = self._specs.pop(old)
        self._specs[new] = replace(spec, symbol=new)
        self._marks[new] = self._marks.pop(old)
        self._price_ts[new] = self._price_ts.pop(old)

    def drop(self, symbol: str) -> None:
        """Delist a product entirely."""
        self._specs.pop(symbol, None)
        self._marks.pop(symbol, None)
        self._price_ts.pop(symbol, None)

    # -- internals ------------------------------------------------------

    def _tick(self) -> None:
        if self._down:
            raise FakeVenueDown("the fake venue is down")
        self.request_count += 1

    def _require(self, symbol: str) -> ProductSpec:
        """The spec for ``symbol``, or the error the real adapter would raise.

        ``VenueBadResponse`` and not ``KeyError``: asking the venue for a
        product it does not list is a 404, and ``_get`` in the real adapter
        turns a 4xx into exactly this. A caller that handles the real feed's
        unknown symbol has to be the same code that handles the fake's.
        """
        try:
            return self._specs[symbol]
        except KeyError:
            raise VenueBadResponse(
                f"{symbol!r} is not listed on the fake venue; known: {sorted(self._specs)}"
            ) from None


_STEP = {
    Resolution.MINUTE: timedelta(minutes=1),
    Resolution.QUARTER_HOUR: timedelta(minutes=15),
    Resolution.HOUR: timedelta(hours=1),
    Resolution.DAY: timedelta(days=1),
}


def as_market_data(feed: FakeVenueMarketData) -> VenueMarketData:
    """Return the fake as the protocol, so mypy checks the substitution.

    ``isinstance`` against a ``runtime_checkable`` protocol only compares method
    *names*. This function is the other half: if the fake's signatures ever
    drift from the seam, ``mypy --strict`` fails here rather than a test failing
    somewhere confusing six months later.
    """
    return feed
