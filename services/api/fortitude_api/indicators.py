"""The chart's indicator series, computed from stored candles (D7).

The chart draws SMA, EMA, RSI, MACD, Bollinger and VWAP, and D7 says it must
draw the number a rule would read. So this module computes nothing itself: it
names which ``fortitude_indicators`` function a series is, runs it over the
exact candles ``GET /v1/instruments/{symbol}/candles`` returns for the same
interval and range, and hands back one value per candle, aligned by index and
carrying the candle's own timestamp.

**Names.** The chart's ten keys (``sma20``, ``ema20``, ``rsi14``, ``macd``,
``macd_signal``, ``macd_hist``, ``bb_upper``, ``bb_middle``, ``bb_lower``,
``vwap``) are the defaults. A period can be named in the key itself -
``sma5``, ``rsi9``, ``macd_signal_5_10_4``, ``bb_upper_10_2`` - so a screen can
ask for another length without a new endpoint. A name that does not parse is
returned in ``unavailable``, never as an empty or flat series.

**History.** Values are computed over the window returned, not over a longer
lookback, so the first bars of a window are ``None`` until the indicator has
enough of them (an SMA(20) has none for its first 19). That is the library's
rule - ``None`` means not enough history, and nothing guesses. EMA, RSI and
MACD are seeded at the start of the window, as the library seeds them.

**VWAP** restarts at 00:00 UTC. When the window opens part-way through a UTC
day, the bars of that first day would be a VWAP of only part of the day, which
is a different number from the one a rule reads. They are ``None`` instead.

Values are ``Decimal`` throughout and leave as decimal strings at ten places,
which is the precision the library's golden tests compare.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, time
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final

from fortitude_engine.trading.models import CandleBar
from fortitude_indicators import (
    INDICATOR_VERSION,
    Bar,
    bollinger,
    ema,
    macd,
    rsi,
    sma,
    vwap,
)

__all__ = [
    "DEFAULT_NAMES",
    "INDICATOR_VERSION",
    "IndicatorSet",
    "compute",
    "decimal_out",
    "parse_names",
]

DEFAULT_NAMES: Final = (
    "sma20",
    "ema20",
    "rsi14",
    "macd",
    "macd_signal",
    "macd_hist",
    "bb_upper",
    "bb_middle",
    "bb_lower",
    "vwap",
)

# The defaults the chart's keys stand for. Assumption: the conventional
# lengths, the same ones the fixture (`apps/web/lib/fixtures/series.json`) was
# generated with; a screen that wants others names them in the key.
_MACD_DEFAULT: Final = (12, 26, 9)
_BB_DEFAULT: Final = (20, 2)

# A period above this is refused rather than computed: no window the candles
# route can return is useful with it, and it bounds the work per request.
_MAX_PERIOD: Final = 500
_MAX_NAMES: Final = 24

_PLACES: Final = Decimal("0.0000000001")

_SIMPLE: Final = re.compile(r"^(sma|ema|rsi)(\d{1,3})$")
_MACD: Final = re.compile(r"^macd(?:_(signal|hist))?(?:_(\d{1,3})_(\d{1,3})_(\d{1,3}))?$")
_BB: Final = re.compile(r"^bb_(upper|middle|lower)(?:_(\d{1,3})_(\d{1,2}))?$")

Series = list[Decimal | None]


@dataclass(frozen=True, slots=True)
class IndicatorSet:
    """What was computed, aligned to ``candles``, and what could not be."""

    series: dict[str, Series]
    unavailable: list[str]


def decimal_out(value: Decimal | None) -> str | None:
    """Ten decimal places, half to even; never ``-0``."""
    if value is None:
        return None
    q = value.quantize(_PLACES, rounding=ROUND_HALF_EVEN)
    if q.is_zero():
        q = abs(q)
    return format(q, "f")


def _period_ok(*periods: int) -> bool:
    return all(1 <= p <= _MAX_PERIOD for p in periods)


def _vwap_from_whole_days(bars: Sequence[CandleBar]) -> Series:
    values = vwap([Bar(b.ts, b.open, b.high, b.low, b.close, b.volume) for b in bars])
    if not bars:
        return values
    first = bars[0].ts.astimezone(UTC)
    if first.time() == time(0, 0):
        return values
    # The window opened part-way through a day: that day's VWAP is partial.
    first_day = first.date()
    return [
        None if bar.ts.astimezone(UTC).date() == first_day else value
        for bar, value in zip(bars, values, strict=True)
    ]


def _resolver(name: str) -> Callable[[Sequence[CandleBar], list[Decimal]], Series] | None:
    """The library call a name stands for, or ``None`` if it names nothing."""
    if name == "vwap":
        return lambda bars, _closes: _vwap_from_whole_days(bars)

    simple = _SIMPLE.match(name)
    if simple is not None:
        kind, period = simple.group(1), int(simple.group(2))
        if kind == "rsi":
            if not 2 <= period <= _MAX_PERIOD:
                return None
            return lambda _bars, closes: rsi(closes, period)
        if not _period_ok(period):
            return None
        fn = sma if kind == "sma" else ema
        return lambda _bars, closes: fn(closes, period)

    m = _MACD.match(name)
    if m is not None:
        part = m.group(1)
        fast, slow, signal = (
            _MACD_DEFAULT
            if m.group(2) is None
            else (int(m.group(2)), int(m.group(3)), int(m.group(4)))
        )
        if not _period_ok(fast, slow, signal) or fast >= slow:
            return None
        index = {None: 0, "signal": 1, "hist": 2}[part]
        return lambda _bars, closes: list(macd(closes, fast, slow, signal)[index])

    b = _BB.match(name)
    if b is not None:
        band = b.group(1)
        period, width = _BB_DEFAULT if b.group(2) is None else (int(b.group(2)), int(b.group(3)))
        if not 2 <= period <= _MAX_PERIOD or width < 1:
            return None
        index = {"upper": 0, "middle": 1, "lower": 2}[band]
        return lambda _bars, closes: list(bollinger(closes, period, Decimal(width))[index])

    return None


def parse_names(raw: str | None) -> list[str]:
    """``names=a,b`` into a de-duplicated list; empty or absent means the chart's ten."""
    if raw is None or raw.strip() == "":
        return list(DEFAULT_NAMES)
    seen: list[str] = []
    for part in raw.split(","):
        name = part.strip().lower()
        if name and name not in seen:
            seen.append(name)
    return seen[:_MAX_NAMES]


def compute(bars: Sequence[CandleBar], names: Sequence[str]) -> IndicatorSet:
    """Each named series over ``bars``, one value per bar, or the name in ``unavailable``."""
    closes = [b.close for b in bars]
    series: dict[str, Series] = {}
    unavailable: list[str] = []
    for name in names:
        resolve = _resolver(name)
        if resolve is None:
            unavailable.append(name)
            continue
        series[name] = resolve(bars, closes)
    return IndicatorSet(series, unavailable)
