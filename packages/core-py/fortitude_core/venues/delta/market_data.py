"""The venue's PUBLIC market data over REST. Implements ``VenueMarketData``.

Prices, order books, candles, funding and product specs. No credentials, no
signing, no private path — the protocol this implements has no method that
could use one, and ``scripts/check_no_order_calls.sh`` forbids the strings
everywhere now that the signer is gone.

**Provenance.** Spec 01 says this client is "ported from delta-exchange-mcp
(MIT) with a notice". It is not: this file is original work, written from the
venue's documentation before any network was available, and no line of that
repository was copied. The repository can be read now, and was used for one
thing only - to cross-check, after the fact, facts this file had already
established against live responses (the funding history is a candle series; the
ticker's ``funding_rate`` is a percentage). Reading a project to confirm a
finding is not porting it, so rule 10's header and ``THIRD_PARTY_NOTICES.md``
entry do not apply, and writing them would be a false attribution.

**Verified against the live public feed on 2026-11-13** (OPEN-QUESTIONS Q23).
Every path and every field read below was checked against a real response. Where
the documentation differed, the function that reads the field says so in a
``Discrepancy`` note. ``tests/fixtures/venue/sample/`` holds invented responses in
the verified shape. Two things follow, and they are the whole design of this module:

* every path is a constant in :class:`DeltaPaths`, so correcting one is an edit
  in a single place;
* every field read is a ``_parse_*`` function over a plain ``dict``, so a
  stored fixture is enough to test the whole adapter and a shape correction
  touches one function.

``tests/test_delta_market_data.py`` runs the lot against the sample fixtures
through ``httpx.MockTransport``. ``make test`` never calls the network; the same
file has a ``network`` class that does, run with ``pytest -m network``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import httpx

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
    VenueError,
    VenueName,
    VenueRateLimited,
    VenueUnavailable,
)

__all__ = [
    "DEFAULT_WEIGHT",
    "PUBLISHED_WEIGHTS",
    "DeltaMarketData",
    "DeltaPaths",
    "RateBudget",
    "VenueBadResponse",
    "VenueError",
    "VenueRateLimited",
    "VenueUnavailable",
]


# The four error types moved to `base.py` and are re-exported here, so that a
# caller which may not import this module - every job body, by the
# `concrete-adapters-are-private-to-the-seam` contract - can still say
# `except VenueUnavailable` and mean it. Every import of them from this module
# keeps working.


@dataclass(frozen=True, slots=True)
class DeltaPaths:
    """Every endpoint, in one place. Verified against the live feed (Q23).

    Collected here rather than inlined so that correcting a path is one edit and
    one diff.

    **Discrepancy:** the documented ``/v2/history/funding`` does not exist (404).
    Funding history is a *candle series* on the symbol ``FUNDING:<symbol>``,
    served by the candles endpoint, so there is no separate funding path, only
    the symbol prefix below.
    """

    products: str = "/v2/products"
    tickers: str = "/v2/tickers"
    orderbook: str = "/v2/l2orderbook"
    candles: str = "/v2/history/candles"
    funding_symbol_prefix: str = "FUNDING:"


MAX_CANDLES_PER_REQUEST: Final = 2_000
"""Bars asked for per candle request.

**Discrepancy:** the venue silently truncates a candle response, with no error
and no marker. A 5-day 1-minute request (7,200 bars) returned exactly 4,000,
newest first, so the oldest 3,200 were just missing. Asking for at most half the
observed ceiling per call, and paging, is what keeps a long backfill honest.
"""

_BAR_SECONDS: Final[Mapping[Resolution, int]] = {
    Resolution.MINUTE: 60,
    Resolution.QUARTER_HOUR: 900,
    Resolution.HOUR: 3_600,
    Resolution.DAY: 86_400,
}

_PRODUCTS_PAGE_SIZE: Final = 500
_MAX_PRODUCT_PAGES: Final = 20


DEFAULT_WEIGHT: Final = 10
"""Spec 01: "unknown endpoint counts 10". For endpoints the venue publishes no weight for."""

PUBLISHED_WEIGHTS: Final[Mapping[str, int]] = {
    "/v2/products": 3,
    "/v2/tickers": 3,
    "/v2/l2orderbook": 3,
    "/v2/history/candles": 3,
}
"""What the venue charges for the reads this adapter makes, from the "Rate Limits"
section of https://docs.delta.exchange/ (read 25 Dec 2026; quota 20,000 per five
minutes). Counting them at the guess of 10 was not safe: eight tickers every 2 s
is 12,000 of a 10,000 budget, so the price feed refused itself for up to 30 s in
every five minutes and rule 11 blocked new trades. At 3 it is 3,600."""


@dataclass
class RateBudget:
    """Request-weight accounting over a rolling five-minute window.

    Spec 01: 10,000 weight per 5 minutes, half the venue's 20,000, with
    shedding of candle and book polling from 8,000. Both numbers are config
    (``DELTA_RATE_BUDGET_PER_5MIN_GLOBAL``, ``DELTA_RATE_SHED_AT_WEIGHT``).

    Why half the venue's limit: there is one egress IP for every user, so the
    whole product shares one bucket. Spending it all would mean the first
    minute of a busy morning starves the reconciler, and the reconciler is what
    notices a missing stop.

    The window is a list of (timestamp, weight) rather than a counter, because a
    counter reset every five minutes allows a double-rate burst across the
    boundary — which is exactly when a reconnect storm happens.
    """

    budget: int = 10_000
    shed_at: int = 8_000
    weights: Mapping[str, int] = field(default_factory=dict)
    window_seconds: int = 300

    _spent: list[tuple[datetime, int]] = field(default_factory=list, repr=False)

    def weight_for(self, path: str) -> int:
        """The weight of ``path``, or of the endpoint it is under.

        A ticker is read at ``/v2/tickers/<symbol>``, so an entry covers every
        path below it; the longest match wins. Configured weights
        (``DELTA_RATE_WEIGHTS_JSON``) go over the published ones.
        """
        known = {**PUBLISHED_WEIGHTS, **self.weights}
        endpoint = path
        while endpoint:
            if endpoint in known:
                return known[endpoint]
            endpoint = endpoint.rpartition("/")[0]
        return DEFAULT_WEIGHT

    def spent(self, now: datetime) -> int:
        self._evict(now)
        return sum(weight for _ts, weight in self._spent)

    def charge(self, path: str, now: datetime) -> None:
        self._evict(now)
        self._spent.append((now, self.weight_for(path)))

    def should_shed(self, now: datetime) -> bool:
        """Is it time to stop polling candles and books?

        Only the optional traffic sheds. Prices and the reconciler do not: rule
        11 blocks entries on a stale price, so shedding the price feed to save
        budget would turn a rate-limit problem into a trading halt.
        """
        return self.spent(now) >= self.shed_at

    def would_exceed(self, path: str, now: datetime) -> bool:
        return self.spent(now) + self.weight_for(path) > self.budget

    def _evict(self, now: datetime) -> None:
        cutoff = now.timestamp() - self.window_seconds
        self._spent = [item for item in self._spent if item[0].timestamp() > cutoff]


# ---------------------------------------------------------------------------
# Parsing. One function per shape, so a fixture is enough to test the adapter
# and a corrected field name is a one-line change.
# ---------------------------------------------------------------------------


def _decimal(value: object, field_name: str) -> Decimal:
    """A venue number into an exact Decimal, via ``str``.

    Through ``str`` deliberately. The venue sends numbers as JSON strings in
    most places and as JSON numbers in some, and ``json`` parses the latter to
    ``float`` — so ``Decimal(value)`` on a float would carry the float's error
    into the ledger. ``str`` first makes both paths exact.
    """
    if value is None:
        raise VenueBadResponse(f"{field_name} is missing")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise VenueBadResponse(f"{field_name} is not a number: {value!r}") from error


def _optional_decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        # A price we cannot read is reported as absent rather than as an error.
        # PriceSnapshot.state() already treats a missing mark as DOWN, which is
        # the fail-closed answer; raising here would take the whole snapshot out
        # instead of just the field.
        return None


def _int(value: object, field_name: str, default: int | None = None) -> int:
    if value is None:
        if default is not None:
            return default
        raise VenueBadResponse(f"{field_name} is missing")
    # Narrowed rather than ignored: the venue sends these as JSON numbers in
    # some payloads and as strings in others, and `int()` on anything else -
    # a list, a nested object - should be a VenueBadResponse rather than a
    # TypeError escaping from the middle of a parse.
    if not isinstance(value, int | float | str | Decimal):
        raise VenueBadResponse(f"{field_name} is not a whole number: {value!r}")
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise VenueBadResponse(f"{field_name} is not a whole number: {value!r}") from error


def _timestamp(value: object, field_name: str) -> datetime:
    """A venue timestamp into an aware UTC datetime.

    The venue sends microseconds since the epoch in most places and seconds in
    some. Told apart by magnitude: anything past 1e11 cannot be seconds (that
    is the year 5138) and anything below cannot be microseconds (1970).
    """
    raw = _int(value, field_name)
    seconds = raw / 1_000_000 if raw > 100_000_000_000 else raw
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError) as error:
        raise VenueBadResponse(f"{field_name} is not a usable timestamp: {raw}") from error


def _parse_product(raw: Mapping[str, Any]) -> ProductSpec:
    """One entry from the product list. Field names verified against the live feed.

    Discrepancies from the documented shape, each checked on all 250 live
    perpetuals:

    * ``min_size`` is not published. Absent on every product; 1 contract is
      assumed, which is the smallest tradeable thing.
    * ``funding_interval_hours`` does not exist. The interval is
      ``product_specs.rate_exchange_interval`` in **seconds** (gold: 14400, i.e.
      4 hours, not the 8 the adapter assumed; the live perps are 1, 4 and 8
      hours).
    * ``max_leverage_notional_leverage`` does not exist. ``max_leverage_notional``
      is a *notional ceiling in USD* (gold: 50000), not a leverage. The leverage
      is ``default_leverage``, which on every product checked equals
      ``100 / initial_margin`` (gold: 100 and 1; BTC: 200 and 0.5).
    * ``liquidation_penalty_factor`` is a *factor* (gold 0.2, BTC 0.5), not a fee
      rate, and what it multiplies is not stated by any public field. Reading it
      as a fee rate would be a 20% liquidation fee, so ``liquidation_fee_rate``
      is left ``None`` ("the venue did not say"). Nothing in the engine reads it.
    * Confirmed as documented: ``id`` (int), ``contract_value`` and ``tick_size``
      (strings), the commission rates (fractions: 0.0001 is 1 bp),
      ``initial_margin`` / ``maintenance_margin`` (**percentages**, "1" is 1%),
      ``impact_size`` (int), and ``quoting_asset`` / ``settling_asset`` /
      ``underlying_asset`` as objects with a ``symbol``.
    """
    symbol = raw.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        raise VenueBadResponse(f"product has no symbol: {raw!r}")

    return ProductSpec(
        symbol=symbol,
        product_id=_int(raw.get("id"), f"{symbol}.id"),
        contract_value=_decimal(raw.get("contract_value"), f"{symbol}.contract_value"),
        quoting_asset=_asset(raw.get("quoting_asset"), "USD"),
        settling_asset=_asset(raw.get("settling_asset"), "USD"),
        tick_size=_decimal(raw.get("tick_size"), f"{symbol}.tick_size"),
        # A venue that does not say defaults to 1 contract, which is the
        # smallest thing that can be traded and therefore the safe assumption.
        min_size_contracts=_int(raw.get("min_size"), f"{symbol}.min_size", default=1),
        maker_fee_rate=_decimal(raw.get("maker_commission_rate"), f"{symbol}.maker"),
        taker_fee_rate=_decimal(raw.get("taker_commission_rate"), f"{symbol}.taker"),
        max_leverage_venue=_decimal(raw.get("default_leverage") or 1, f"{symbol}.max_leverage"),
        funding_interval_hours=_funding_interval_hours(raw),
        underlying_symbol=_optional_str(raw.get("underlying_asset")),
        contract_unit=_optional_str(raw.get("contract_unit_currency")) or "",
        initial_margin_fraction=_fraction(raw.get("initial_margin")),
        maintenance_margin_fraction=_fraction(raw.get("maintenance_margin")),
        liquidation_fee_rate=None,
        max_leverage_notional=_optional_decimal(raw.get("max_leverage_notional")),
        impact_size_contracts=_optional_int(raw.get("impact_size")),
    )


def _funding_interval_hours(raw: Mapping[str, Any]) -> int:
    """Hours between funding settlements, from ``product_specs.rate_exchange_interval``.

    Seconds on the wire. A missing or non-whole-hour value reads as the 8-hour
    default rather than raising: it is a cost estimate input, and the instrument
    sync should not fail on it.
    """
    specs = raw.get("product_specs")
    seconds = (
        _optional_int(specs.get("rate_exchange_interval")) if isinstance(specs, Mapping) else None
    )
    if seconds is None or seconds <= 0 or seconds % 3_600 != 0:
        return 8
    return seconds // 3_600


def _fraction(value: object) -> Decimal | None:
    """A margin field into a fraction of notional.

    **Verified: the venue publishes these as percentages** (gold "1", BTC "0.5",
    which match their 100x and 200x leverage), so "2" means 2% and the fraction
    is 0.02. Normalised here rather than at the point of use,
    because 0019's CHECK refuses anything above 1 — which is the backstop that
    catches this assumption being wrong, loudly, on the first sync, instead of
    quietly making every margin figure a hundred times too large.
    """
    parsed = _optional_decimal(value)
    if parsed is None:
        return None
    return parsed / Decimal(100)


def _asset(value: object, default: str) -> str:
    """The venue nests assets as objects in some payloads and names them in others."""
    if isinstance(value, Mapping):
        symbol = value.get("symbol")
        return symbol if isinstance(symbol, str) and symbol else default
    return value if isinstance(value, str) and value else default


def _optional_str(value: object) -> str | None:
    if isinstance(value, Mapping):
        symbol = value.get("symbol")
        return symbol if isinstance(symbol, str) else None
    return value if isinstance(value, str) and value else None


def _optional_int(value: object) -> int | None:
    if value is None or value == "" or not isinstance(value, int | float | str | Decimal):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_ticker(symbol: str, raw: Mapping[str, Any], *, now: datetime) -> PriceSnapshot:
    """A ticker into a price snapshot.

    Verified shape: ``mark_price`` and ``spot_price`` are strings; ``close`` (the
    last trade) is a JSON *number*; the bid and ask are strings nested under
    ``quotes``; ``timestamp`` is microseconds and is the time the venue answered,
    while ``time`` is the start of the 24-hour statistics window and must not be
    used as an age. Also on the ticker and not read here: ``funding_rate``, a
    **percentage** (``0.01`` means 0.01%).

    Every price is optional. A ticker that arrives with no mark price is a real
    thing — a product the index has not started on — and
    ``PriceSnapshot.state()`` reports it as ``DOWN``, which is the fail-closed
    answer. Raising instead would lose the bid and ask as well.
    """
    timestamp = raw.get("timestamp")
    return PriceSnapshot(
        symbol=symbol,
        ts=_timestamp(timestamp, f"{symbol}.timestamp") if timestamp else now,
        mark=_optional_decimal(raw.get("mark_price")),
        index_price=_optional_decimal(raw.get("spot_price")),
        best_bid=_optional_decimal(
            raw.get("best_bid") or (raw.get("quotes") or {}).get("best_bid")
        ),
        best_ask=_optional_decimal(
            raw.get("best_ask") or (raw.get("quotes") or {}).get("best_ask")
        ),
        last=_optional_decimal(raw.get("close") or raw.get("last_price")),
    )


def _parse_levels(raw: object, side: str) -> tuple[OrderBookLevel, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, str):
        raise VenueBadResponse(f"order book {side} is not a list: {raw!r}")
    levels: list[OrderBookLevel] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise VenueBadResponse(f"order book {side} entry is not an object: {entry!r}")
        levels.append(
            OrderBookLevel(
                price=_decimal(entry.get("price"), f"{side}.price"),
                size=_decimal(entry.get("size"), f"{side}.size"),
            )
        )
    return tuple(levels)


def _parse_orderbook(
    symbol: str, raw: Mapping[str, Any], *, levels: int, now: datetime
) -> OrderBook:
    """A depth snapshot, truncated to ``levels`` a side.

    Truncated here rather than trusted: the venue may send more than asked for,
    and recording 50 levels where the schema says 20 would make
    ``orderbook_snapshots.bid_levels`` disagree with its array and fail 0019's
    constraint — correctly, but at insert time rather than here.
    """
    # Verified: the book carries ``last_updated_at`` (microseconds) and no
    # ``timestamp`` and no sequence number. ``buy`` is best-first descending,
    # ``sell`` best-first ascending, sizes are JSON integers and prices strings.
    timestamp = raw.get("last_updated_at") or raw.get("timestamp")
    return OrderBook(
        symbol=symbol,
        ts=_timestamp(timestamp, f"{symbol}.timestamp") if timestamp else now,
        bids=_parse_levels(raw.get("buy"), "bids")[:levels],
        asks=_parse_levels(raw.get("sell"), "asks")[:levels],
        venue_sequence=_optional_int(raw.get("sequence_no")),
    )


def _parse_candle(raw: Mapping[str, Any]) -> Candle:
    return Candle(
        ts=_timestamp(raw.get("time"), "candle.time"),
        open=_decimal(raw.get("open"), "candle.open"),
        high=_decimal(raw.get("high"), "candle.high"),
        low=_decimal(raw.get("low"), "candle.low"),
        close=_decimal(raw.get("close"), "candle.close"),
        volume=_optional_decimal(raw.get("volume")) or Decimal(0),
    )


def _parse_funding(
    raw: Mapping[str, Any], *, interval_hours: int, now: datetime
) -> FundingRate | None:
    """One funding-candle into a funding observation, or ``None`` if not on a boundary.

    **Discrepancy:** funding history is not a funding endpoint but a candle
    series (``FUNDING:<symbol>``). Its ``close`` is the funding rate in force at
    the end of that bar, as a **percentage**: gold's ``0.005`` is 0.005%, so the
    stored fraction is ``0.00005``. (Cross-checked on BTC: ``annualized_funding``
    is 10.95 = 0.01 x 3 x 365 for a ``0.01`` rate.) The rate is constant inside a
    settlement window and changes on the window boundary (BTC: 00:00, 08:00,
    16:00 UTC), so one hourly bar per window is kept: the one that opens on the
    boundary. ``ts`` is the window start.

    ``predicted`` is true while the window is still running, because then the
    rate can still change. It is derived from the clock, since the venue sends no
    settled/predicted flag at all.

    Not verified: that the rate in force for a window is the one *charged* at
    its end. That cannot be read from a public endpoint.
    """
    ts = _timestamp(raw.get("time"), "funding.time")
    window = timedelta(hours=interval_hours)
    if int(ts.timestamp()) % int(window.total_seconds()) != 0:
        return None
    return FundingRate(
        ts=ts,
        rate=_decimal(raw.get("close"), "funding.close") / Decimal(100),
        interval_hours=interval_hours,
        predicted=ts + window > now,
    )


# ---------------------------------------------------------------------------
# The adapter
# ---------------------------------------------------------------------------


class DeltaMarketData:
    """Public REST market data. Satisfies ``VenueMarketData``.

    The HTTP client is injected rather than built here, which is what lets the
    tests hand it an ``httpx.MockTransport`` over recorded fixtures and never
    open a socket. It also means the caller owns the connection pool, the
    timeout and the user agent, all of which belong to the service.

    ``clock`` is injected for the same reason: the rate budget is a rolling
    five-minute window, and a test that cannot move time cannot check that
    shedding starts at 8,000 and stops once the window drains.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        paths: DeltaPaths | None = None,
        budget: RateBudget | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._client = client
        self._paths = paths or DeltaPaths()
        self._budget = budget or RateBudget()
        self._clock = clock
        self._funding_hours: dict[str, int] = {}

    @property
    def venue(self) -> VenueName:
        return VenueName.DELTA_INDIA

    @property
    def budget(self) -> RateBudget:
        return self._budget

    def _now(self) -> datetime:
        if self._clock is None:
            return datetime.now(UTC)
        return self._clock()

    async def _get(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        """The ``result`` of one GET. See :meth:`_envelope`."""
        body = await self._envelope(path, params)
        return body["result"] if isinstance(body, Mapping) and "result" in body else body

    async def _envelope(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        """One GET, charged against the budget, with the venue's errors mapped.

        Retries are the caller's business. These are all idempotent reads, so a
        retry is safe — but a retry policy that lived here would hide an outage
        from the feed-state machine, and rule 11 needs the feed state to be
        true.
        """
        now = self._now()
        if self._budget.would_exceed(path, now):
            raise VenueRateLimited(
                f"{path} would exceed the {self._budget.budget}-weight budget "
                f"({self._budget.spent(now)} spent in the last "
                f"{self._budget.window_seconds}s)"
            )
        self._budget.charge(path, now)

        try:
            response = await self._client.get(path, params=dict(params or {}))
        except httpx.HTTPError as error:
            # Connect, read and timeout errors all mean the same thing to the
            # feed-state machine: no data. The distinction is in the message.
            raise VenueUnavailable(f"{path} failed: {error}") from error

        if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
            raise VenueRateLimited(f"{path} returned 429")
        if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
            raise VenueUnavailable(f"{path} returned {response.status_code}")
        if response.status_code >= httpx.codes.BAD_REQUEST:
            raise VenueBadResponse(f"{path} returned {response.status_code}: {response.text[:200]}")

        try:
            # Decimal for every JSON fraction, so a price the venue sends as a
            # number (the ticker's ``close``, every candle field) reaches us
            # exactly as written rather than via a binary float.
            body = json.loads(response.text, parse_float=Decimal)
        except ValueError as error:
            raise VenueBadResponse(f"{path} returned a body that is not JSON") from error

        # Verified: everything is wrapped in {"success": true, "result": ...,
        # "meta": ...}; a failure is {"success": false, "error": {"code": ...}}
        # with HTTP 400.
        if isinstance(body, Mapping) and body.get("success") is False:
            raise VenueBadResponse(f"{path} reported failure: {body.get('error')!r}")
        return body

    async def product_specs(self) -> Sequence[ProductSpec]:
        # Filtered at the venue: the unfiltered list is 1,201 products and
        # 4.3 MB, of which 250 are live perpetuals. Paged by cursor
        # (``meta.after``) so a list that outgrows a page is read whole rather
        # than silently cut, which `plan_sync` would report as products
        # "no longer listed".
        entries: list[Any] = []
        after: str | None = None
        for _page in range(_MAX_PRODUCT_PAGES):
            params: dict[str, Any] = {
                "contract_types": "perpetual_futures",
                "states": "live",
                "page_size": _PRODUCTS_PAGE_SIZE,
            }
            if after:
                params["after"] = after
            body = await self._envelope(self._paths.products, params)
            raw = body.get("result") if isinstance(body, Mapping) else None
            if not isinstance(raw, Sequence) or isinstance(raw, str):
                raise VenueBadResponse(f"{self._paths.products} did not return a list")
            entries.extend(raw)
            meta = body.get("meta") if isinstance(body, Mapping) else None
            after = meta.get("after") if isinstance(meta, Mapping) else None
            if not after:
                break
        else:
            raise VenueBadResponse(
                f"{self._paths.products} still had pages after {_MAX_PRODUCT_PAGES}"
            )

        specs: list[ProductSpec] = []
        for entry in entries:
            if not isinstance(entry, Mapping):
                raise VenueBadResponse(f"product entry is not an object: {entry!r}")
            # Only perpetuals, whatever the filter did. Verified: the venue
            # lists spot, call and put options and "move" options on the same
            # endpoint, and an option parsed as a perp would have no funding
            # interval and a strike nobody read.
            if entry.get("contract_type") not in (None, "perpetual_futures"):
                continue
            specs.append(_parse_product(entry))
        return specs

    async def latest_price(self, symbol: str) -> PriceSnapshot:
        raw = await self._get(f"{self._paths.tickers}/{symbol}")
        if not isinstance(raw, Mapping):
            raise VenueBadResponse(f"ticker for {symbol} is not an object")
        return _parse_ticker(symbol, raw, now=self._now())

    async def order_book(self, symbol: str, *, levels: int) -> OrderBook:
        raw = await self._get(f"{self._paths.orderbook}/{symbol}", {"depth": levels})
        if not isinstance(raw, Mapping):
            raise VenueBadResponse(f"order book for {symbol} is not an object")
        return _parse_orderbook(symbol, raw, levels=levels, now=self._now())

    async def _candle_rows(
        self, symbol: str, resolution_value: str, bar_seconds: int, start: datetime, end: datetime
    ) -> list[Mapping[str, Any]]:
        """Raw bars in ``[start, end)``, paged so the venue's silent cap cannot bite.

        Discrepancies, all verified: both ``start`` and ``end`` are *inclusive*
        (so the end bar is dropped here to honour the protocol's ``[start, end)``);
        the response is newest-first; an unknown symbol is an empty list, not an
        error; and the response is cut off without notice past a few thousand
        bars (see :data:`MAX_CANDLES_PER_REQUEST`).
        """
        first = int(start.timestamp())
        last = int(end.timestamp())
        step = MAX_CANDLES_PER_REQUEST * bar_seconds
        rows: dict[int, Mapping[str, Any]] = {}
        cursor = first
        while cursor < last:
            window_end = min(cursor + step, last)
            raw = await self._get(
                self._paths.candles,
                {
                    "symbol": symbol,
                    "resolution": resolution_value,
                    "start": cursor,
                    "end": window_end - 1,
                },
            )
            if not isinstance(raw, Sequence) or isinstance(raw, str):
                raise VenueBadResponse(f"candles for {symbol} did not return a list")
            for entry in raw:
                if isinstance(entry, Mapping):
                    when = _int(entry.get("time"), "candle.time")
                    if first <= when < last:
                        rows[when] = entry
            cursor = window_end
        return [rows[key] for key in sorted(rows)]

    async def candles(
        self, symbol: str, resolution: Resolution, start: datetime, end: datetime
    ) -> CandleSeries:
        rows = await self._candle_rows(
            symbol, resolution.value, _BAR_SECONDS[resolution], start, end
        )
        # Oldest first. `_candle_rows` already sorts, because the venue sends
        # newest first and every consumer assumes ascending: a reversed series
        # produces a plausible-looking wrong answer rather than an error.
        candles = tuple(_parse_candle(entry) for entry in rows)
        return CandleSeries(symbol=symbol, resolution=resolution, candles=candles, source="delta")

    async def _interval_hours(self, symbol: str) -> int:
        """The symbol's funding interval, from its own product record (cached)."""
        cached = self._funding_hours.get(symbol)
        if cached is not None:
            return cached
        raw = await self._get(f"{self._paths.products}/{symbol}")
        if not isinstance(raw, Mapping):
            raise VenueBadResponse(f"product {symbol} is not an object")
        hours = _funding_interval_hours(raw)
        self._funding_hours[symbol] = hours
        return hours

    async def funding(self, symbol: str, start: datetime, end: datetime) -> Sequence[FundingRate]:
        hours = await self._interval_hours(symbol)
        rows = await self._candle_rows(
            f"{self._paths.funding_symbol_prefix}{symbol}",
            Resolution.HOUR.value,
            _BAR_SECONDS[Resolution.HOUR],
            start,
            end,
        )
        now = self._now()
        rates = (_parse_funding(entry, interval_hours=hours, now=now) for entry in rows)
        return sorted((rate for rate in rates if rate is not None), key=lambda rate: rate.ts)
