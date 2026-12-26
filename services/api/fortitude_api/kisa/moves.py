"""How an instrument has moved, worked out by code from stored candles (Decimal only).

Kisa says these figures; the model only places them. Four numbers:

* **today**: from the first stored bar at or after the trading day's 00:00 UTC
  (05:30 IST) to the latest close, with the day's high and low;
* **24 hours** and **7 days**: the latest close against the last close at or
  before that long ago;
* **typical daily move**: the standard deviation of daily percentage changes
  over the last ``VOL_DAYS`` daily closes. A plain, unannualised figure a
  trader can read as "on a normal day this moves about X%". (Assumption: 20
  days, the usual one-month window; config via ``KISA_VOL_DAYS`` if it ever
  needs to move.)

Nothing here predicts anything: every figure is about the past.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Any, Final

__all__ = ["VOL_DAYS", "Moves", "Since", "moves_from"]

VOL_DAYS: Final = int(os.environ.get("KISA_VOL_DAYS", "20"))
_PCT: Final = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Since:
    """A move from one stored price to the latest one."""

    start_ts: datetime
    start: Decimal
    end: Decimal

    @property
    def change(self) -> Decimal:
        return self.end - self.start

    @property
    def pct(self) -> Decimal | None:
        if not self.start:
            return None
        return (abs(self.change) / self.start * 100).quantize(_PCT)


@dataclass(frozen=True, slots=True)
class Moves:
    today: Since | None
    high: Decimal | None
    low: Decimal | None
    day_24h: Since | None
    week: Since | None
    #: Standard deviation of daily % changes, and how many changes it used.
    typical_daily_pct: Decimal | None
    typical_days: int


def _close_at_or_before(bars: Sequence[Any], moment: datetime) -> Any | None:
    hit = None
    for bar in bars:
        if bar.ts <= moment:
            hit = bar
        else:
            break
    return hit


def _stdev(values: list[Decimal]) -> Decimal | None:
    if len(values) < 2:
        return None
    mean = sum(values, Decimal(0)) / len(values)
    var = sum(((v - mean) ** 2 for v in values), Decimal(0)) / (len(values) - 1)
    return var.sqrt().quantize(_PCT)


def moves_from(
    intraday: Sequence[Any], daily: Sequence[Any], *, now: datetime, day_start: datetime
) -> Moves:
    """``intraday``: 15-minute bars, oldest first. ``daily``: daily bars, oldest first."""
    today_bars = [b for b in intraday if b.ts >= day_start]
    today = (
        Since(today_bars[0].ts, today_bars[0].open, today_bars[-1].close) if today_bars else None
    )
    high = max((b.high for b in today_bars), default=None)
    low = min((b.low for b in today_bars), default=None)

    latest = intraday[-1] if intraday else (daily[-1] if daily else None)
    day_24h = None
    if latest is not None and intraday:
        back = _close_at_or_before(intraday, now - timedelta(hours=24))
        if back is not None:
            day_24h = Since(back.ts, back.close, latest.close)
    week = None
    if latest is not None and daily:
        back = _close_at_or_before(daily, now - timedelta(days=7))
        if back is not None:
            week = Since(back.ts, back.close, latest.close)

    closes = [b.close for b in daily][-(VOL_DAYS + 1) :]
    changes = [(b - a) / a * 100 for a, b in pairwise(closes) if a]
    return Moves(today, high, low, day_24h, week, _stdev(changes), len(changes))
