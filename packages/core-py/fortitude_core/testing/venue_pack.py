"""The sample venue responses, re-based on now, as a pack the seam can replay.

CLAUDE.md, under Testing: "Fake the venue feed; CI never calls the network."
This is what lets the **browser** suite obey that rule as well as the unit
suites do. It writes a fixture pack in the shape
:data:`fortitude_core.venues.factory` replays (``MARKET_DATA_FEED=recorded``,
``MARKET_DATA_FIXTURES=<pack>``), so the whole stack - the api, the trade
service's live book read, and the price pump - runs through the **real** adapter
and its real parsing with an ``httpx.MockTransport`` where the socket would be.

**Nothing here is a market price.** The specs, the tickers and the book's depth
profile are invented (``packages/core-py/tests/fixtures/venue/sample``, see that
directory's README); the price *history* is a deterministic path produced by the
triangle waves below. Every figure computed from it is a fixture figure, which is why
``manifest.json`` says so in words and why
:func:`fortitude_core.config.Settings._validate` refuses every non-``delta``
feed in prod. The precedent is the desk's seeded daily series
(``fortitude_worker.lab.fixture``, ``FORTITUDE_DESK_FIXTURE``): structured on
purpose, honest about being invented.

**Why the pack has to be generated rather than committed.** Two of the gate's
rules are about *age*. Rule 11 blocks a new entry on a mark older than 30 s, the
paper venue refuses an entry on a book older than 10 s, and
``count_stop_odds`` refuses to answer when the newest daily bar is over a week
old. A committed pack would age past all three within days. So:

* the **tickers** are written with no ``timestamp`` and the **books** with no
  ``last_updated_at``. ``_parse_ticker`` and ``_parse_orderbook`` then stamp the
  snapshot with the adapter's own clock - existing, deliberate behaviour for a
  payload that carries no time of its own - so a price read during the run is
  always fresh, with no clock injected into any caller;
* the **candles** are generated ending at the moment the pack is written, which
  is seconds before the suite ingests them.

**Why not** ``MARKET_DATA_FEED=fake``: the factory builds that one with the
clock it is handed, and the api hands it none
(``fortitude_engine.trading.livebook`` opens the feed per order), so its books
and prices arrive stamped at the fake's fixed epoch - already older than both
age rules, and every entry would be refused.

Everything is ``Decimal`` and ``int``: no ``float`` reaches a price, and the
JSON is written through ``str`` so each number stays exact. The venue sends
candle OHLC as JSON numbers and ticker prices as JSON strings; the adapter's
``_decimal`` goes through ``str`` for both, so writing strings throughout is
exact and loses nothing a parse would have seen.

Usage, from the browser harness (``apps/web/e2e/support/serve_api.py``)::

    pack = write_pack(Path(tempfile.gettempdir()) / "fortitude-e2e" / "venue-pack")
    os.environ["MARKET_DATA_FEED"] = "recorded"
    os.environ["MARKET_DATA_FIXTURES"] = str(pack)
"""

from __future__ import annotations

import json
import zlib
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Final

from fortitude_core.instruments import BETA_INSTRUMENTS

__all__ = ["PACK_WARNING", "SAMPLE", "default_bars", "write_pack"]

#: The sample responses this pack is built from. Resolved from this file so a
#: harness started from anywhere finds them.
SAMPLE: Final = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "venue" / "sample"

PACK_WARNING: Final = (
    "generated test data: invented product specs, tickers and book depth, "
    "with a deterministic price history. Not market prices."
)

_SYMBOLS: Final = tuple(instrument.symbol for instrument in BETA_INSTRUMENTS)

# ---------------------------------------------------------------------------
# The price path
# ---------------------------------------------------------------------------
#
# A sum of triangle waves rather than a random walk, for three reasons: it is
# exact in Decimal (a walk needs a generator, and `math.sin` needs floats), it
# is O(1) at any instant so a 500-bar series costs nothing to produce, and it is
# the same path in every process - the api and the price pump each build their
# own feed, and a path that disagreed between them would price a card from one
# series and fill it from another.
#
# The periods are deliberately not multiples of one another, so the sum does not
# repeat on a daily rhythm, and the amplitudes are chosen so a day's high-to-low
# range lands around 1-2% of the price. That matters: the card's stop is one
# daily ATR away (`apps/web/lib/server/trade-api.ts`), so a flat series would
# put the stop a tick from the entry and the engine would size the trade at
# thousands of contracts and refuse it.
_COMPONENTS: Final[tuple[tuple[int, str], ...]] = (
    (11 * 86_400, "0.040"),
    (67 * 3_600, "0.018"),
    (7 * 3_600, "0.006"),
    (41 * 60, "0.0018"),
)

#: Bar length, in seconds, per stored resolution (spec 01 stores these four).
_STEP: Final[dict[str, int]] = {"1m": 60, "15m": 900, "1h": 3_600, "1d": 86_400}

#: How often the path is sampled inside a bar, so the bar's own high and low are
#: the path's extremes rather than its endpoints.
_SAMPLE: Final[dict[str, int]] = {"1m": 10, "15m": 60, "1h": 300, "1d": 3_600}

#: The book's shape: each level's distance from the best price, in ticks, with an
#: invented size at each. Applied at each symbol's own tick and mark.
_BID_TICKS: Final = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15, 17, 19, 22, 24, 28)
_ASK_TICKS: Final = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 16, 19, 21, 24, 27)
_BID_SIZES: Final = (
    2_000, 2_300, 2_600, 3_000, 3_400, 3_900, 4_400, 5_000, 5_700, 6_500,
    7_400, 8_400, 9_600, 10_900, 12_400, 14_100, 16_000, 18_200, 20_700, 23_500,
)  # fmt: skip
_ASK_SIZES: Final = (
    1_500, 1_700, 1_900, 2_200, 2_500, 15_000, 17_000, 19_000, 21_500, 24_500,
    28_000, 32_000, 36_500, 41_500, 47_000, 53_500, 61_000, 69_500, 79_000, 90_000,
)  # fmt: skip
#: Best bid to best ask, in ticks.
_SPREAD_TICKS: Final = 2

#: Funding: a percentage, not a fraction (0.005 = 0.005%).
_FUNDING_RATE: Final = "0.005"


def default_bars() -> int:
    """Bars per resolution. A little over ``CANDLE_BACKFILL_BARS`` (500).

    Over, not equal: the ingest asks for ``bars`` bar-lengths back from *now*
    and the newest bar is aligned to its own boundary, so a pack with exactly
    500 would hand back 499 and the leverage ladder's 90-day count would still
    answer - but the margin costs nothing and makes the window's edge a
    non-question.
    """
    return 520


def _triangle(seconds: int, period: int) -> Decimal:
    """A triangle wave in ``[-1, 1]``, exact. ``-1`` at phase 0, ``+1`` at half."""
    phase = seconds % period
    half = period // 2
    rise = phase if phase < half else period - phase
    return Decimal(rise) * 2 / Decimal(half) - 1


def _wave(symbol: str, seconds: int) -> Decimal:
    """The symbol's path, as a fraction of its mark, at ``seconds``.

    The per-symbol phase offsets come from ``zlib.crc32`` of the symbol rather
    than ``hash()``: the harness builds this path in more than one process and
    ``hash()`` of a string is salted per process.
    """
    salt = zlib.crc32(symbol.encode())
    total = Decimal(0)
    for index, (period, amplitude) in enumerate(_COMPONENTS):
        offset = (salt >> (index * 5)) % period
        total += Decimal(amplitude) * _triangle(seconds + offset, period)
    return total


def _snap(price: Decimal, tick: Decimal) -> Decimal:
    return (price / tick).quantize(Decimal(1), rounding=ROUND_HALF_UP) * tick


def _price(symbol: str, mark: Decimal, tick: Decimal, seconds: int, anchor: int) -> Decimal:
    """The path at ``seconds``, scaled so that it equals ``mark`` at ``anchor``."""
    raw = mark * (1 + _wave(symbol, seconds) - _wave(symbol, anchor))
    return _snap(raw, tick)


def _bars(
    symbol: str, mark: Decimal, tick: Decimal, resolution: str, anchor: int, count: int
) -> list[dict[str, Any]]:
    """``count`` bars, newest first, as the candles endpoint sends them."""
    step = _STEP[resolution]
    sample = _SAMPLE[resolution]
    newest = (anchor // step) * step
    out: list[dict[str, Any]] = []
    for index in range(count):
        start = newest - index * step
        prices = [
            _price(symbol, mark, tick, start + offset, anchor)
            for offset in range(0, step + 1, sample)
        ]
        # The extremes, widened by a tick on each side. A bar whose high equals
        # its low is refused by `write_candles`, and a path sampled coarsely can
        # produce one on a quiet minute.
        out.append(
            {
                "time": start,
                "open": prices[0],
                "high": max(prices) + tick,
                "low": min(prices) - tick,
                "close": prices[-1],
                "volume": Decimal(60_000 + (zlib.crc32(symbol.encode()) ^ start) % 40_000),
            }
        )
    return out


def _funding(anchor: int, hours: int) -> list[dict[str, Any]]:
    """Hourly funding bars, newest first. Funding history is a candle series."""
    newest = (anchor // 3_600) * 3_600
    return [
        {
            "time": newest - index * 3_600,
            "open": Decimal(_FUNDING_RATE),
            "high": Decimal(_FUNDING_RATE),
            "low": Decimal(_FUNDING_RATE),
            "close": Decimal(_FUNDING_RATE),
            "volume": None,
        }
        for index in range(hours)
    ]


def _book(symbol: str, mark: Decimal, tick: Decimal) -> dict[str, Any]:
    """A depth-20 book around ``mark``, in the shape above.

    No ``last_updated_at``: the adapter then stamps the snapshot with its own
    clock, which is what keeps the paper venue's 10-second book rule satisfied
    for the length of a run without a clock being injected anywhere.
    """
    best_bid = _snap(mark - tick * _SPREAD_TICKS / 2, tick)
    best_ask = best_bid + tick * _SPREAD_TICKS
    return {
        "symbol": symbol,
        "buy": [
            {"price": best_bid - tick * away, "size": size, "depth": size}
            for away, size in zip(_BID_TICKS, _BID_SIZES, strict=True)
        ],
        "sell": [
            {"price": best_ask + tick * away, "size": size, "depth": size}
            for away, size in zip(_ASK_TICKS, _ASK_SIZES, strict=True)
        ],
    }


# ---------------------------------------------------------------------------
# Reading the samples
# ---------------------------------------------------------------------------


def _read(path: Path) -> dict[str, Any]:
    body = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(body, dict):
        raise ValueError(f"{path} is not a JSON object")
    return body


def _write(path: Path, body: object) -> None:
    # `default=str` is how a Decimal reaches the file: as a JSON string, which
    # the adapter's `_decimal` reads exactly. Nothing here becomes a float.
    path.write_text(json.dumps(body, indent=1, default=str), encoding="utf-8")


def _tick_and_mark(ticker: dict[str, Any]) -> tuple[Decimal, Decimal]:
    result = ticker.get("result")
    if not isinstance(result, dict):
        raise ValueError("sample ticker has no result object")
    return Decimal(str(result["tick_size"])), Decimal(str(result["mark_price"]))


# ---------------------------------------------------------------------------
# The pack
# ---------------------------------------------------------------------------


def write_pack(
    destination: Path,
    *,
    now: datetime | None = None,
    bars: int | None = None,
    funding_hours: int = 96,
    sample_dir: Path | None = None,
) -> Path:
    """Write the pack into ``destination`` and return it.

    Deterministic: the same ``now`` and ``bars`` give byte-identical files, so a
    failing browser run can be reproduced by writing the pack again at the
    instant the manifest records.

    ``funding_hours`` covers ``FUNDING_BACKFILL_HOURS`` (72) with room for a
    missed run, as the funding job's own window does.
    """
    source = sample_dir or SAMPLE
    if not source.is_dir():
        raise FileNotFoundError(f"no sample responses at {source}")
    at = now or datetime.now(UTC)
    anchor = int(at.timestamp())
    count = bars if bars is not None else default_bars()

    destination.mkdir(parents=True, exist_ok=True)

    # 1. The product list, verbatim: these are the venue's real specs, and the
    #    sync is the one job whose answer must not be invented.
    products = _read(source / "products.json")
    _write(destination / "products.json", products)

    # 2. One file per product for the by-symbol route, built from the list, so
    #    `_interval_hours` reads each symbol's own funding interval rather than
    #    falling back to gold's.
    listed = products.get("result")
    entries = listed if isinstance(listed, list) else []
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("symbol"), str):
            name = str(entry["symbol"]).lower()
            _write(destination / f"product_{name}.json", {"success": True, "result": entry})

    for symbol in _SYMBOLS:
        name = symbol.lower()
        ticker = _read(source / f"ticker_{name}.json")
        tick, mark = _tick_and_mark(ticker)

        # 3. The sample ticker, minus its timestamp. Everything else - the
        #    mark, the quotes, the 24-hour statistics - is what the venue sent.
        result = ticker["result"]
        if not isinstance(result, dict):
            raise ValueError(f"sample ticker for {symbol} has no result object")
        result.pop("timestamp", None)
        _write(destination / f"ticker_{name}.json", ticker)

        # 4. The book, and the four stored candle series.
        _write(
            destination / f"orderbook_{name}.json",
            {"success": True, "result": _book(symbol, mark, tick)},
        )
        for resolution in _STEP:
            _write(
                destination / f"candles_{name}_{resolution}.json",
                {"success": True, "result": _bars(symbol, mark, tick, resolution, anchor, count)},
            )
        _write(
            destination / f"funding_{name}_1h.json",
            {"success": True, "result": _funding(anchor, funding_hours)},
        )

    _write(
        destination / "manifest.json",
        {
            "warning": PACK_WARNING,
            "data_source": "fixture",
            "generated_at": at.isoformat(),
            "generated_by": "fortitude_core.testing.venue_pack.write_pack",
            "built_from": str(source),
            "from_the_samples": [
                "products.json and product_<symbol>.json (invented specs)",
                "ticker_<symbol>.json, minus `timestamp` (invented prices)",
                "the book's depth profile: level spacing in ticks and level sizes",
            ],
            "generated": [
                "candles_<symbol>_<resolution>.json: a deterministic path, not market history",
                "funding_<symbol>_1h.json: a flat rate",
                "the book's prices, placed around the sample mark",
            ],
            "fresh_by_design": (
                "tickers carry no `timestamp` and books no `last_updated_at`, so the "
                "adapter stamps each snapshot with its own clock"
            ),
            "symbols": list(_SYMBOLS),
            "bars_per_resolution": count,
            "funding_hours": funding_hours,
        },
    )
    return destination
