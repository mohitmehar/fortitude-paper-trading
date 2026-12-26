"""Live indicator readings: which ones a question asks for, and what they are now.

Kisa could always say a market's price, and never its RSI: no tool read the
indicators the chart draws. This is that tool's pure half. Code picks the
indicator, its length and the timeframe out of the question's own words
(:func:`parse_indicators`), and code computes them (:func:`latest`) through
``fortitude_api.indicators`` over the bars the chart itself reads
(``RANGE_FOR`` in ``apps/web/lib/server/trade-api.ts``). So the number Kisa says
is the number on his chart (D7), newest and still-forming candle included.

Nothing here says what a reading means for a trade.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from fortitude_api.indicators import compute
from fortitude_indicators import Bar, atr

__all__ = [
    "MAX_PERIOD",
    "RANGE_FOR",
    "TIMEFRAMES",
    "Asked",
    "Indicator",
    "candles_needed",
    "is_old",
    "latest",
    "parse_indicators",
]

#: The chart's own window for each timeframe. EMA, RSI and MACD are seeded at the
#: start of the window, so another window would give a slightly different number.
RANGE_FOR: Final = {"1m": "1d", "5m": "5d", "15m": "5d", "1h": "1mo", "4h": "3mo", "1d": "1y"}

#: interval -> (what Kisa calls it, how long one candle lasts)
TIMEFRAMES: Final = {
    "1m": ("1-minute candles", timedelta(minutes=1)),
    "5m": ("5-minute candles", timedelta(minutes=5)),
    "15m": ("15-minute candles", timedelta(minutes=15)),
    "1h": ("1-hour candles", timedelta(hours=1)),
    "4h": ("4-hour candles", timedelta(hours=4)),
    "1d": ("daily candles", timedelta(days=1)),
}
#: Assumption: with no timeframe named, the daily reading and the hourly one.
_DEFAULT_TIMEFRAMES: Final = ("1d", "1h")
_MAX_INDICATORS: Final = 4
#: The indicators route's own ceiling on a length (``fortitude_api.indicators``).
MAX_PERIOD: Final = 500


@dataclass(frozen=True, slots=True)
class Indicator:
    """``kind`` is rsi, sma, ema, macd, bollinger, vwap or atr; ``period`` where it has one."""

    kind: str
    period: int = 0

    @property
    def label(self) -> str:
        return {
            "rsi": f"RSI ({self.period})",
            "sma": f"{self.period}-period moving average",
            "ema": f"{self.period}-period exponential moving average",
            "macd": "MACD (12, 26, 9)",
            "bollinger": "Bollinger Bands (20, 2)",
            "vwap": "VWAP",
            "atr": f"average true range ({self.period})",
        }[self.kind]

    @property
    def length_ok(self) -> bool:
        has_length = self.kind in ("rsi", "sma", "ema", "atr")
        return not has_length or 2 <= self.period <= MAX_PERIOD

    @property
    def series(self) -> tuple[str, ...]:
        """The names ``fortitude_api.indicators`` knows its lines by."""
        return {
            "macd": ("macd", "macd_signal"),
            "bollinger": ("bb_upper", "bb_middle", "bb_lower"),
            "vwap": ("vwap",),
        }.get(self.kind, (f"{self.kind}{self.period}",))


@dataclass(frozen=True, slots=True)
class Asked:
    indicators: tuple[Indicator, ...]
    timeframes: tuple[str, ...]
    #: He asked for weekly or monthly candles, which are not stored.
    longer_than_daily: bool
    #: The question with every word this parser used taken out.
    rest: str


_TIMEFRAME: Final = tuple(
    (interval, re.compile(rf"(?<![a-z0-9.])(?:{words})(?![a-z0-9])", re.I))
    for interval, words in (
        ("15m", r"(?:15|fifteen)[\s-]*(?:m|mins?|minutes?)"),
        ("5m", r"(?:5|five)[\s-]*(?:m|mins?|minutes?)"),
        ("1m", r"(?:1|one)[\s-]*(?:m|mins?|minutes?)"),
        ("4h", r"(?:4|four)[\s-]*(?:h|hrs?|hours?|hourly)"),
        ("1h", r"(?:1|one)[\s-]*(?:h|hrs?|hours?)|hourly"),
        ("1d", r"(?:1|one)[\s-]*(?:d|days?)|daily"),
    )
)
_LONGER: Final = re.compile(r"\b(weekly|monthly)\b", re.I)

_PERIODS: Final = r"(?P<before>\d{1,3}(?:\s*(?:,|and|&)\s*\d{1,3})*)"
_UNIT: Final = r"(?:[\s-]*(?P<unit>days?|d|hours?|hrs?|h|periods?|bars?|candles?))?"
_AFTER: Final = (
    r"(?:\s*\(?\s*(?P<after>\d{1,3})(?![\d.,]*\d|\s*[\s-]*(?:m|mins?|h|hrs?|hours?)\b)\s*\)?)?"
)


def _averaged(words: str, *, needs_number: bool = False) -> re.Pattern[str]:
    before = rf"{_PERIODS}{_UNIT}[\s-]*"
    before = before if needs_number else f"(?:{before})?"
    after = "" if needs_number else _AFTER
    return re.compile(rf"(?<![a-z0-9.]){before}(?:{words}){after}(?![a-z0-9])", re.I)


#: (kind, its words, the length the chart uses). Longest wording first.
_WITH_PERIOD: Final = (
    ("ema", _averaged(r"exponential moving averages?|ema"), 20),
    ("sma", _averaged(r"(?:simple )?moving averages?|sma"), 20),
    ("sma", _averaged(r"d?ma", needs_number=True), 20),
    ("rsi", _averaged(r"relative strength(?: index)?|rsi"), 14),
    ("atr", _averaged(r"average true range|atr"), 14),
)
_FIXED: Final = (
    ("macd", re.compile(r"\bmacd\b(?:\s+(?:line|signal))?", re.I)),
    ("bollinger", re.compile(r"\bbollinger(?:\s+bands?)?\b|\bbbands?\b", re.I)),
    ("vwap", re.compile(r"\bvwap\b", re.I)),
)


def parse_indicators(question: str) -> Asked:
    """The indicators, lengths and timeframes his words name. Never a guess at a number."""
    rest = question
    timeframes: list[str] = []
    found: list[Indicator] = []

    def add(kind: str, period: int = 0) -> None:
        item = Indicator(kind, period)
        if item not in found:
            found.append(item)

    for interval, words in _TIMEFRAME:
        if words.search(rest):
            timeframes.append(interval)
            rest = words.sub(" ", rest)
    longer = bool(_LONGER.search(rest))
    rest = _LONGER.sub(" ", rest)

    for kind, words, length in _WITH_PERIOD:
        for hit in words.finditer(rest):
            groups = hit.groupdict()
            typed = [int(n) for n in re.findall(r"\d+", groups.get("before") or "")]
            if groups.get("after"):
                typed.append(int(groups["after"]))
            for period in typed or [length]:
                add(kind, period)
            # "50 day moving average" is 50 daily candles; "50 hour" is hourly ones.
            unit = (groups.get("unit") or "").lower()
            if unit.startswith(("d", "h")):
                interval = "1d" if unit.startswith("d") else "1h"
                if interval not in timeframes:
                    timeframes.append(interval)
            elif hit.group(0).lower().endswith("dma") and "1d" not in timeframes:
                timeframes.append("1d")
        rest = words.sub(" ", rest)
    for kind, words in _FIXED:
        if words.search(rest):
            add(kind)
            rest = words.sub(" ", rest)

    chosen = tuple(timeframes) or (("1d",) if longer else _DEFAULT_TIMEFRAMES)
    if not timeframes and len(found) > 1:
        chosen = chosen[:1]  # several indicators: the daily readings, not every pair
    return Asked(tuple(found[:_MAX_INDICATORS]), chosen, longer, rest)


def candles_needed(asked: Asked) -> list[tuple[Indicator, str]]:
    """Each reading to make. VWAP restarts each day, so it is always read from 15-minute bars."""
    out: list[tuple[Indicator, str]] = []
    for indicator in asked.indicators:
        for interval in ("15m",) if indicator.kind == "vwap" else asked.timeframes:
            out.append((indicator, interval))
    return out


def latest(indicator: Indicator, bars: Sequence[Any], *, now: datetime) -> list[Decimal] | None:
    """Its lines at the newest bar, or None when there is not enough history for one."""
    if not bars:
        return None
    if indicator.kind == "atr":
        newest = atr([Bar(b.ts, b.open, b.high, b.low, b.close) for b in bars], indicator.period)[
            -1
        ]
        return None if newest is None else [newest]
    if indicator.kind == "vwap" and (
        bars[-1].ts.astimezone(UTC).date() != now.astimezone(UTC).date()
    ):
        return None  # the newest bar is another day's, and so is its VWAP
    computed = compute(bars, indicator.series)
    values = [computed.series[name][-1] for name in indicator.series if name in computed.series]
    known = [v for v in values if v is not None]
    return known if len(known) == len(indicator.series) else None


def is_old(bars: Sequence[Any], interval: str, *, now: datetime) -> bool:
    """The newest candle finished a whole candle ago: the market is shut or the feed is behind."""
    return bool(bars) and now - bars[-1].ts >= 2 * TIMEFRAMES[interval][1]
