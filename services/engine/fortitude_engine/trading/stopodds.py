"""How often a stop this far away would have been reached, from stored daily candles.

Past behaviour only, never a forecast (spec 04, leverage step). The function is
pure: it counts what it is given and refuses to answer when it is not given
enough. It does not interpolate, extrapolate, pad or fall back to anything. A
trader shown invented odds is worse off than one shown none, so the "not enough
history" result is a first-class, typed answer that states how many days were
actually found.

Definition (Assumption): a day "moved against a long" when its low is at least
``stop_pct`` percent below its open, and "against a short" when its high is at
least ``stop_pct`` percent above its open. The window is one daily candle, which
is the card's default expected hold. Comparisons are exact ``Decimal`` cross
multiplications; there is no division and no float.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Literal

__all__ = ["MAX_NEWEST_AGE", "DailyBar", "StopOdds", "count_stop_odds"]

MAX_NEWEST_AGE: Final = timedelta(days=7)
"""(Assumption) If the newest stored day is older than this, "the last N days"
describes a past period, not the recent one, so the answer is "not enough"."""


@dataclass(frozen=True, slots=True)
class DailyBar:
    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal


@dataclass(frozen=True, slots=True)
class StopOdds:
    status: Literal["ok", "not_enough_history"]
    days_requested: int
    days_found: int
    stop_pct: Decimal
    hit_long: int | None = None
    hit_short: int | None = None
    reason: str | None = None
    source: Literal["venue", "backup"] = "venue"
    """Whose bars were counted.

    ``venue`` is the instrument's own stored history and is the default
    everywhere. ``backup`` means the count came from a stand-in daily series
    because the instrument's own history is shorter than the window - oil has
    44 days against a 90-day question - and it is carried out to the API so a
    screen can say so rather than implying the venue's own data.

    It is on the result and not beside it for the same reason
    :class:`~fortitude_core.venues.base.CandleSeries` carries its source: a
    caller that has to look somewhere else to find out which it is holding will
    eventually not look. A ``backup`` answer is only ever produced when
    ``STOP_ODDS_ALLOW_BACKUP_SOURCE`` is on, which it is not by default
    (OPEN-QUESTIONS Q27).

    **Why a scale-free count may cross series at all.** The two measures below
    are ``(open - low) / open`` and ``(high - open) / open``, so a backup series
    at a different price level cancels out of both. Oil's backup trades about
    60% below the venue's oil and is still a usable answer to "how often did a
    day move 1% against me"; it would be a 60% error in anything that read a
    level, which is why no price, chart, mark or fill may touch these bars.
    """


def count_stop_odds(
    bars: Sequence[DailyBar],
    *,
    stop_pct: Decimal,
    days: int,
    now: datetime,
    source: Literal["venue", "backup"] = "venue",
) -> StopOdds:
    """Count over exactly the newest ``days`` bars, or say there are not enough."""
    found = len(bars)

    def short_of(reason: str) -> StopOdds:
        return StopOdds("not_enough_history", days, found, stop_pct, reason=reason, source=source)

    if stop_pct <= 0:
        raise ValueError("stop_pct must be above zero")
    if found < days:
        return short_of("fewer_days_stored_than_asked")
    newest_first = sorted(bars, key=lambda b: b.ts, reverse=True)[:days]
    if now - newest_first[0].ts > MAX_NEWEST_AGE:
        return short_of("newest_day_is_too_old")

    threshold = stop_pct / Decimal(100)
    long_hits = short_hits = 0
    for bar in newest_first:
        if bar.open <= 0:
            return short_of("unusable_candle")
        if (bar.open - bar.low) >= bar.open * threshold:
            long_hits += 1
        if (bar.high - bar.open) >= bar.open * threshold:
            short_hits += 1
    return StopOdds(
        "ok",
        days,
        found,
        stop_pct,
        hit_long=long_hits,
        hit_short=short_hits,
        source=source,
    )
