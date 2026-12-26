"""``fortitude_core.testing.venue_pack``: the feed the browser gate runs on.

The browser suite used to read the venue's public prices every second and fetch
real candles in a workflow step of its own, so a pull request could go red
because a venue hiccuped. It now runs on the pack this module writes. What has
to be true of that pack is not "it parses" but four properties the suite depends
on, and each one is a test here:

1. a price read from it is **fresh** - rule 11 blocks a new entry on a mark over
   30 s old, and the browser setup waits for one under 15 s;
2. the book is **deep, fresh and not crossed** - the paper venue refuses an
   entry on a book over 10 s old or with no depth on the side it needs;
3. the daily history **moves like a market** - the card puts its stop one daily
   ATR from the entry, so a flat series would put the stop a tick away and the
   engine would refuse the trade, and the leverage ladder's count would be 0 on
   every rung;
4. the product specs are the **sample pack's**, unchanged.

Everything here goes through ``open_market_data``, so what is proved is the real
adapter reading the pack - the same code path the api and the price pump take.
No socket is opened: the ``recorded`` feed replays through a ``MockTransport``
built inside the seam.
"""

from __future__ import annotations

import json
import socket
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from fortitude_core.config import Settings
from fortitude_core.instruments import BETA_INSTRUMENTS
from fortitude_core.testing.no_network import OutboundBlocked, no_outbound_network
from fortitude_core.testing.venue_pack import write_pack
from fortitude_core.venues.base import FeedState, Resolution
from fortitude_core.venues.factory import open_market_data

SYMBOLS = tuple(instrument.symbol for instrument in BETA_INSTRUMENTS)

BASE = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "engine",
    "DATABASE_URL_SYSTEM": "postgresql+psycopg://fortitude_system:x@localhost/fortitude",
}


@pytest.fixture(scope="module")
def pack(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One pack for the module: writing it is the expensive part, not reading it."""
    return write_pack(tmp_path_factory.mktemp("venue-pack"))


def settings(pack: Path) -> Settings:
    return Settings({**BASE, "MARKET_DATA_FEED": "recorded", "MARKET_DATA_FIXTURES": str(pack)})


# ---------------------------------------------------------------------------
# 1. Fresh prices, with no clock injected anywhere
# ---------------------------------------------------------------------------


async def test_every_price_read_from_the_pack_is_fresh(pack: Path) -> None:
    """No clock is passed, as the api passes none. The mark must still be fresh.

    This is the property that rules the pack's whole design out of a committed
    file: the ticker carries no ``timestamp``, so the adapter stamps the
    snapshot with its own clock and the price is as new as the read.
    """
    async with open_market_data(settings(pack)) as feed:
        for symbol in SYMBOLS:
            snapshot = await feed.latest_price(symbol)
            now = datetime.now(UTC)
            assert snapshot.mark is not None, symbol
            assert snapshot.age_seconds(now) < 5, symbol
            # The two thresholds rule 11 is written in, and the 15 s the
            # browser setup waits for.
            assert snapshot.state(now, stale_after_s=10, blocked_after_s=30) is FeedState.FRESH
            assert snapshot.age_seconds(now) < 15, symbol


def test_the_tickers_carry_no_timestamp_and_the_books_no_last_updated_at(pack: Path) -> None:
    """The mechanism, pinned. Put either field back and the gate ages out."""
    for symbol in SYMBOLS:
        name = symbol.lower()
        ticker = json.loads((pack / f"ticker_{name}.json").read_text(encoding="utf-8"))
        book = json.loads((pack / f"orderbook_{name}.json").read_text(encoding="utf-8"))
        assert "timestamp" not in ticker["result"], symbol
        assert "last_updated_at" not in book["result"], symbol
        assert "timestamp" not in book["result"], symbol
        # And the ticker is otherwise intact.
        assert Decimal(str(ticker["result"]["mark_price"])) > 0


# ---------------------------------------------------------------------------
# 2. A book the paper venue can fill against
# ---------------------------------------------------------------------------


async def test_the_book_is_deep_fresh_and_not_crossed(pack: Path) -> None:
    async with open_market_data(settings(pack)) as feed:
        for symbol in SYMBOLS:
            book = await feed.order_book(symbol, levels=20)
            assert len(book.bids) == 20, symbol
            assert len(book.asks) == 20, symbol
            assert book.bids[0].price < book.asks[0].price, symbol
            # Best first on both sides, and every level fillable.
            assert all(a.price > b.price for a, b in zip(book.bids, book.bids[1:], strict=False))
            assert all(a.price < b.price for a, b in zip(book.asks, book.asks[1:], strict=False))
            assert all(level.size >= 1 for level in (*book.bids, *book.asks)), symbol
            # The paper venue refuses an entry on a book over 10 s old.
            assert datetime.now(UTC) - book.ts < timedelta(seconds=10), symbol


async def test_the_book_sits_around_the_ticker_mark(pack: Path) -> None:
    """Otherwise a card is priced from one number and filled at another."""
    async with open_market_data(settings(pack)) as feed:
        for symbol in SYMBOLS:
            snapshot = await feed.latest_price(symbol)
            book = await feed.order_book(symbol, levels=20)
            assert snapshot.mark is not None
            mid = (book.bids[0].price + book.asks[0].price) / 2
            assert abs(mid - snapshot.mark) <= snapshot.mark / 1_000, symbol


# ---------------------------------------------------------------------------
# 3. A daily history that moves like a market
# ---------------------------------------------------------------------------


async def test_the_daily_series_is_long_enough_and_recent(pack: Path) -> None:
    """500 bars is ``CANDLE_BACKFILL_BARS``; the ladder counts over 90 of them."""
    now = datetime.now(UTC)
    async with open_market_data(settings(pack)) as feed:
        for symbol in SYMBOLS:
            series = await feed.candles(symbol, Resolution.DAY, now - timedelta(days=500), now)
            assert len(series.candles) >= 499, (symbol, len(series.candles))
            assert series.candles == tuple(sorted(series.candles, key=lambda c: c.ts))
            # `count_stop_odds` calls the answer "not enough" when the newest
            # stored day is over a week old.
            assert now - series.candles[-1].ts < timedelta(days=1), symbol


async def test_a_day_moves_enough_for_a_stop_to_be_somewhere(pack: Path) -> None:
    """The card's stop is one daily ATR away. Gold's is about 1% of the price.

    The bounds are wide on purpose: what would break the suite is a flat series
    (a stop one tick from the entry, which the engine refuses) or a wild one (a
    stop further away than the price). Anything in between is a market-shaped
    day.
    """
    now = datetime.now(UTC)
    async with open_market_data(settings(pack)) as feed:
        for symbol in SYMBOLS:
            series = await feed.candles(symbol, Resolution.DAY, now - timedelta(days=120), now)
            ranges = [
                (candle.high - candle.low) / candle.close
                for candle in series.candles
                if candle.close > 0
            ]
            assert ranges, symbol
            typical = sorted(ranges)[len(ranges) // 2]
            assert Decimal("0.003") < typical < Decimal("0.05"), (symbol, typical)
            assert all(candle.high > candle.low for candle in series.candles), symbol
            assert all(
                candle.low <= min(candle.open, candle.close)
                and candle.high >= max(candle.open, candle.close)
                for candle in series.candles
            ), symbol


# The other half of this property - that the leverage ladder answers "N of 90
# days" rather than "not known yet" - is counted by the engine's own function,
# so it is tested where both can be imported:
# services/engine/tests/test_venue_pack_history.py.


# ---------------------------------------------------------------------------
# 4. The sample specs, and the pack as a whole
# ---------------------------------------------------------------------------


async def test_the_specs_are_the_sample_ones(pack: Path) -> None:
    async with open_market_data(settings(pack)) as feed:
        specs = {spec.symbol: spec for spec in await feed.product_specs()}
    for symbol in SYMBOLS:
        assert symbol in specs, symbol
        spec = specs[symbol]
        assert spec.contract_value > 0
        assert 0 < spec.initial_margin_fraction <= 1
        assert spec.funding_interval_hours > 0
    # Gold from the sample pack, not from the smaller hand-written one:
    # a 1% initial margin and a four-hour funding interval.
    assert specs["XAUTUSD"].funding_interval_hours == 4
    assert specs["XAUTUSD"].initial_margin_fraction == Decimal("0.01")


def test_the_pack_is_deterministic(tmp_path: Path) -> None:
    """Same instant, same bytes, so a failing run can be written again."""
    at = datetime(2026, 11, 14, 9, 30, tzinfo=UTC)
    one = write_pack(tmp_path / "one", now=at, bars=12, funding_hours=4)
    two = write_pack(tmp_path / "two", now=at, bars=12, funding_hours=4)
    names = sorted(p.name for p in one.iterdir())
    assert names == sorted(p.name for p in two.iterdir())
    for name in names:
        assert (one / name).read_bytes() == (two / name).read_bytes(), name


def test_the_manifest_says_what_is_real_and_what_is_not(tmp_path: Path) -> None:
    """R4's spirit for fixtures: a figure that was invented has to say so."""
    pack = write_pack(tmp_path / "pack", bars=4, funding_hours=2)
    manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["data_source"] == "fixture"
    assert "not market prices" in manifest["warning"].lower()
    assert any("deterministic" in line for line in manifest["generated"])


# ---------------------------------------------------------------------------
# The guard that proves the gate
# ---------------------------------------------------------------------------


def test_the_network_guard_refuses_anything_but_loopback() -> None:
    with no_outbound_network():
        with pytest.raises(OutboundBlocked):
            socket.getaddrinfo("api.india.delta.exchange", 443)
        with pytest.raises(OutboundBlocked), socket.socket() as sock:
            sock.connect(("93.184.216.34", 80))
        # Loopback is what the suite actually needs: Postgres and the api.
        assert socket.getaddrinfo("127.0.0.1", 5432)
        assert socket.getaddrinfo("localhost", 8123)
    # And it puts socket back, so the rest of the suite is unaffected.
    assert socket.getaddrinfo.__module__ == "socket"


async def test_reading_the_pack_opens_no_socket(pack: Path) -> None:
    """The seam's MockTransport, proved rather than assumed."""
    with no_outbound_network():
        async with open_market_data(settings(pack)) as feed:
            assert await feed.latest_price("XAUTUSD")
            assert await feed.order_book("XAUTUSD", levels=20)
            assert await feed.product_specs()
