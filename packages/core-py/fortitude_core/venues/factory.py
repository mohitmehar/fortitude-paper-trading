"""Build the configured market-data adapter. The seam owns construction.

Module 1 wrote ``plan_sync`` as a pure function and left no job body, and the
worker could not write one: the import-linter contract
``concrete-adapters-are-private-to-the-seam`` forbids anything outside
``fortitude_core.venues`` from importing ``DeltaMarketData``, and
``venue-sdk-lives-only-behind-the-seam`` forbids it from holding an ``httpx``
client at all. Both rules are right. What was missing is the other half of a
seam: somewhere inside it that turns settings into an adapter, so a caller gets
a :class:`~fortitude_core.venues.base.VenueMarketData` without naming a
concrete class or opening a socket of its own.

That is this module, and the contract is untouched - the engine and the worker
import ``open_market_data`` and see only the protocol.

**Three feeds, and only one of them can reach a network.**

``MARKET_DATA_FEED`` chooses:

``delta``
    The venue's public REST adapter against ``Settings.market_data_rest_url``. The
    only one that opens a connection, and the only one allowed in prod.

``fake``
    ``fortitude_core.testing.fake_venue``, which answers from memory on a clock
    you set. For the cases a real venue cannot be asked to produce on demand: a
    price going stale at 10 s and blocked at 30 s, a symbol renamed in the
    product list, a feed that is down.

``recorded``
    The **real** adapter, with its real parsing and its real rate budget, over
    the stored responses in ``MARKET_DATA_FIXTURES`` - by default the pack in
    ``packages/core-py/tests/fixtures/venue``. Nothing is stubbed but the
    socket, so a job proved against this is proved through every ``_parse_*``
    function it will use against the venue. CLAUDE.md: CI never calls the
    network.

``fake`` and ``recorded`` are refused in prod by ``Settings._validate``, not by
politeness here: a production feed answering from memory would invent every
price, stop and paper fill in the product.

**Verification status.** The paths and field names were checked against the live
public feed. ``tests/fixtures/venue/sample/`` holds invented values in that shape,
written by ``make_sample.py``. The default pack is the smaller hand-written
``synthetic/`` one, whose values ``services/engine`` pins.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Final

import httpx

from fortitude_core.config import Settings
from fortitude_core.venues.base import (
    BackupHistory,
    BackupSeriesPlan,
    CandleSeries,
    ReferenceRate,
    ReferenceRates,
    Resolution,
    VenueMarketData,
    VenueUnavailable,
)
from fortitude_core.venues.binance.history import BinanceHistory
from fortitude_core.venues.binance.symbol_map import (
    BinanceMarket,
    HistorySource,
    backup_mappings,
    mapping_for,
)
from fortitude_core.venues.delta.market_data import (
    DeltaMarketData,
    DeltaPaths,
    RateBudget,
)
from fortitude_core.venues.reference.fx import FrankfurterRates

__all__ = [
    "DEFAULT_FIXTURES",
    "backup_history_plan",
    "open_backup_history",
    "open_backup_history_for",
    "open_market_data",
    "open_reference_rates",
    "recorded_fixtures_path",
]


#: The pack Module 1 left in the adapter's own test tree. Resolved from this
#: file rather than from the working directory, so a worker started from
#: anywhere finds it.
DEFAULT_FIXTURES: Final = (
    Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "venue" / "synthetic"
)


def recorded_fixtures_path(settings: Settings) -> Path:
    """Where the recorded responses live. ``MARKET_DATA_FIXTURES`` overrides.

    Taken from settings and not from ``os.environ``, like every other
    configured value: a test that sets it in a ``Settings`` dict and got the
    default pack anyway would be the kind of surprise this module exists to
    avoid.
    """
    configured = settings.market_data_fixtures.strip()
    return Path(configured) if configured else DEFAULT_FIXTURES


# ---------------------------------------------------------------------------
# The replay transport
# ---------------------------------------------------------------------------
#
# Keyed off DeltaPaths rather than off literal paths, so that correcting an
# endpoint (Q23) stays the one edit it was designed to be: change the constant
# and the replay follows.
#
# Each shape lists the file names to try in order. The specific name first, so a
# pack that grows a per-symbol recording is picked up with no code change; the
# single recorded file last, because the pack has one of each today and what a
# job test is proving is the path and the parsing, not eight sets of prices.
def _candidates(paths: DeltaPaths, request: httpx.Request) -> tuple[str, ...]:
    path = request.url.path
    query = request.url.params
    symbol = (path.rsplit("/", 1)[-1] or query.get("symbol") or "").lower()
    resolution = query.get("resolution", "1m")

    if path.startswith(paths.tickers):
        return (f"ticker_{symbol}.json", "ticker_xautusd.json")
    if path.startswith(paths.orderbook):
        return (f"orderbook_{symbol}.json", "orderbook_xautusd.json")
    if path.startswith(paths.candles):
        series = query.get("symbol", "")
        if series.startswith(paths.funding_symbol_prefix):
            # Funding history is a candle series on FUNDING:<symbol>, not an
            # endpoint of its own (a Q23 finding), so it is routed by symbol.
            funded = series.removeprefix(paths.funding_symbol_prefix).lower()
            return (f"funding_{funded}_{resolution}.json", f"funding_{funded}.json")
        series = series.lower()
        return (
            f"candles_{series}_{resolution}.json",
            f"candles_{series}.json",
            "candles_xautusd_1m.json",
        )
    if path.startswith(paths.products):
        # One product by symbol, then the whole list.
        if path.rstrip("/") != paths.products:
            return (f"product_{symbol}.json", "product_xautusd.json")
        return ("products.json",)
    return ()


def _replay_transport(fixtures: Path, paths: DeltaPaths) -> httpx.MockTransport:
    """Serve the pack, and 404 anything it has no recording of.

    404 rather than an empty success, so a job that asks for a shape nobody
    recorded fails visibly instead of quietly ingesting nothing.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        for name in _candidates(paths, request):
            candidate = fixtures / name
            if candidate.is_file():
                return httpx.Response(
                    200,
                    content=candidate.read_bytes(),
                    headers={"content-type": "application/json"},
                )
        return httpx.Response(
            404,
            json={
                "success": False,
                "error": (f"no recorded response for {request.url.path} in {fixtures.name}"),
            },
        )

    return httpx.MockTransport(handler)


# ---------------------------------------------------------------------------
# The factory
# ---------------------------------------------------------------------------


def _budget(settings: Settings) -> RateBudget:
    return RateBudget(
        budget=settings.delta_rate_budget_per_5min,
        shed_at=settings.delta_rate_shed_at_weight,
        weights=dict(settings.delta_rate_weights),
    )


@asynccontextmanager
async def open_market_data(
    settings: Settings,
    *,
    clock: Callable[[], datetime] | None = None,
) -> AsyncIterator[VenueMarketData]:
    """The configured market-data feed, for the life of the ``async with``.

    A context manager rather than a plain call because the ``delta`` feed owns
    a connection pool, and a factory that handed one out without owning its
    close would leak one per job run. The caller gets the protocol and nothing
    else: no client to configure, no concrete class to name, and nothing it
    could pass a credential to even if it had one - ``VenueMarketData`` has no
    method that takes one.

    ``clock`` is injected for the same reason the adapter takes one: the rate
    budget is a rolling five-minute window, and a test that cannot move time
    cannot check that shedding starts at 8,000 and stops once the window
    drains.

    Usage, from a job or a service lifespan::

        async with open_market_data(settings) as feed:
            plan = plan_sync(await feed.product_specs())
    """
    feed = settings.market_data_feed

    if feed == "fake":
        # Imported here, not at module scope: the fake is a test double, and a
        # production import graph that reaches it is one refactor away from
        # shipping it. `Settings._validate` has already refused this value in
        # prod before we get here.
        from fortitude_core.testing.fake_venue import FakeVenueMarketData, as_market_data

        yield as_market_data(FakeVenueMarketData(now=clock() if clock else None))
        return

    paths = DeltaPaths()

    if feed == "recorded":
        fixtures = recorded_fixtures_path(settings)
        if not fixtures.is_dir():
            raise FileNotFoundError(
                f"MARKET_DATA_FEED=recorded but there is no fixture pack at "
                f"{fixtures}. Set MARKET_DATA_FIXTURES, or see "
                f"packages/core-py/tests/fixtures/venue/README.md."
            )
        transport: httpx.AsyncBaseTransport | None = _replay_transport(fixtures, paths)
        base_url = "https://venue.recorded"
    else:
        transport = None
        base_url = settings.market_data_rest_url

    client = httpx.AsyncClient(
        base_url=base_url,
        transport=transport,
        timeout=httpx.Timeout(settings.delta_http_timeout_seconds),
        # No credential header exists to send. The user agent is the only thing
        # we identify ourselves with, and it is config so the venue can be told
        # which process is reading if it ever asks.
        headers={"user-agent": settings.delta_user_agent, "accept": "application/json"},
        follow_redirects=False,
    )
    try:
        yield DeltaMarketData(client, paths=paths, budget=_budget(settings), clock=clock)
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# Backup history: the other thing the seam has to be able to build
# ---------------------------------------------------------------------------
#
# Same reasoning as `open_market_data` above, for a different source. The
# loader that stores backup daily bars lives in `fortitude_engine.marketdata`,
# and `concrete-adapters-are-private-to-the-seam` forbids it from naming
# `BinanceHistory`. So construction happens here, inside the seam, and the
# caller sees only `BackupHistory` - one method, candles, and nothing it could
# ask for a price with.
#
# `fortitude_engine.paper` does not import this module and must never start to:
# `paper-fills-never-use-backup-history` is a forbidden contract that counts
# chains, so a single import of the factory from the paper venue would break it.
# That is the intended outcome, not a trap to work around.

#: Binance's kline path on each of its two hosts. Oil is only on the second.
_KLINE_PATHS: Final[dict[BinanceMarket, str]] = {
    BinanceMarket.SPOT: "/api/v3/klines",
    BinanceMarket.FUTURES: "/fapi/v1/klines",
}


class _NoBackupHistory:
    """Answers "no bars" for every request, for the feeds that have no network.

    ``MARKET_DATA_FEED`` of ``fake`` or ``recorded`` means this process must not
    open a socket, and there is **no recorded Binance pack** to replay: the
    venue fixtures under ``tests/fixtures/venue`` are the venue's shapes, not
    Binance's. The honest answer is therefore an empty series, not an invented
    one - a fabricated oil history would feed the stop-odds count and produce a
    number a trader would act on.

    Empty rather than a raise, because a local ``make dev`` running the whole
    job table should not have one job crash-looping over data it was never
    going to have. The loader reports it as ``skipped`` with this reason.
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
        return CandleSeries(symbol=symbol, resolution=resolution, candles=(), source="binance")


@asynccontextmanager
async def open_backup_history(
    settings: Settings,
    *,
    market: BinanceMarket = BinanceMarket.SPOT,
) -> AsyncIterator[BackupHistory]:
    """Binance's public klines for one of its two hosts, for the life of the ``with``.

    ``market`` picks the host and the path, because they differ and the
    difference is the whole reason oil was believed to be unavailable: WTI is
    ``CLUSDT`` on ``fapi.binance.com`` and is absent from the spot catalogue
    that was searched first (ADR 0006's correction).

    No credential is sent and none exists to send. Binance's kline endpoint is
    public, which is the only reason this is allowed to exist at all - and the
    yielded protocol has exactly one method, so a caller cannot reach for a
    mark price even if it wanted one.
    """
    if settings.market_data_feed != "delta":
        # Refused by `Settings._validate` in prod long before here, so this is
        # a local or CI process by definition.
        yield _NoBackupHistory()
        return

    base_url = (
        settings.binance_futures_rest_url
        if market is BinanceMarket.FUTURES
        else settings.binance_rest_url
    )
    client = httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(settings.delta_http_timeout_seconds),
        # Identified, and nothing more. No key, no signature, no user data:
        # the request is a symbol, an interval and two timestamps.
        headers={"user-agent": settings.delta_user_agent, "accept": "application/json"},
        follow_redirects=False,
    )
    try:
        yield BinanceHistory(client, path=_KLINE_PATHS[market])
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# Reference rates: the daily USD/INR figure (review R6a)
# ---------------------------------------------------------------------------


class _NoReferenceRates:
    """Answers "unavailable", for the feeds that must not open a socket.

    With ``MARKET_DATA_FEED`` of ``fake`` or ``recorded`` the fx job then falls
    back to the configured constant, exactly as it would on an outage, which is
    the honest answer for a process with no network: no invented rate.
    """

    async def usd_inr(self) -> ReferenceRate:
        raise VenueUnavailable("reference rates are not read without the network")


@asynccontextmanager
async def open_reference_rates(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[ReferenceRates]:
    """The daily USD/INR reference rate, for the life of the ``async with``.

    ``transport`` is for tests (an ``httpx.MockTransport``); with it the real
    parser runs over a canned answer and no socket opens. Without it, a
    non-``delta`` feed gets :class:`_NoReferenceRates`, so CI and a local
    ``make dev`` never reach the network.
    """
    if transport is None and settings.market_data_feed != "delta":
        yield _NoReferenceRates()
        return
    client = httpx.AsyncClient(
        base_url=settings.fx_reference_base_url,
        transport=transport,
        timeout=httpx.Timeout(settings.delta_http_timeout_seconds),
        headers={"user-agent": settings.delta_user_agent, "accept": "application/json"},
        follow_redirects=False,
    )
    try:
        yield FrankfurterRates(client, path=settings.fx_reference_path)
    finally:
        await client.aclose()


def backup_history_plan(settings: Settings) -> tuple[BackupSeriesPlan, ...]:
    """Which instruments have a fetchable backup daily series, as plain data.

    The seam's answer to "what should the loader load". Returned as
    :class:`~fortitude_core.venues.base.BackupSeriesPlan` rather than as the
    symbol map's own rows so that ``fortitude_engine`` never imports
    ``fortitude_core.venues.binance`` — the contract counts chains, and the map
    is inside the forbidden package even though it is only a table.

    ``settings`` sizes the window of a series the strategy desk reads
    (``BINANCE_DESK_HISTORY_DAYS_1D``); every other plan takes the loader's
    default. The map is also meant to become owner-editable data (migration
    0020 holds the same rows in ``binance_symbol_map``).
    """
    return tuple(
        BackupSeriesPlan(
            symbol=m.symbol,
            # A deeper daily symbol (gold's PAXGUSDT, ADR 0009) wins over the
            # like-for-like one, and is always internal: it stands in for
            # depth, and nothing should ever draw it.
            source_symbol=m.daily_history_symbol or m.binance_symbol or "",
            series_source=str(HistorySource.BINANCE),
            licence_tag="internal" if m.daily_history_symbol else m.licence_tag,
            levels_track=m.levels_track,
            history_days=settings.binance_desk_history_days_1d if m.desk_history else None,
        )
        for m in backup_mappings()
    )


@asynccontextmanager
async def open_backup_history_for(
    settings: Settings, plan: BackupSeriesPlan
) -> AsyncIterator[BackupHistory]:
    """The backup feed for one plan, on whichever host that symbol lives on.

    The loader calls this instead of :func:`open_backup_history` so that it
    never has to hold a ``BinanceMarket`` — which host a symbol is on is the
    seam's business, and getting it wrong is how oil was missed in the first
    place.
    """
    mapping = mapping_for(plan.symbol)
    market = mapping.market if mapping else BinanceMarket.SPOT
    async with open_backup_history(settings, market=market) as history:
        yield history
