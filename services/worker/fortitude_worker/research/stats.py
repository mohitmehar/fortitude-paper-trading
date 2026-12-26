"""How an instrument behaves, from our own price data (research panel 2).

Typical day's move is the median absolute daily close-to-close % over the last 30
days (shared with the ticket's default stop, Module 4). Funding is shown as
rupees a day to hold Rs 10,000. All Decimal; percentages round once, half up.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise

from fortitude_worker.research.moves import (
    TEN_THOUSAND_RUPEES_PAISE,
    floor_minute,
    pct_change,
)
from fortitude_worker.research.ports import Bar, FundingPoint, MarketData

TWO_DP = Decimal("0.01")


def median_abs_close_to_close(bars: list[Bar]) -> Decimal | None:
    """Median of |close-to-close %| over consecutive bars; ``None`` if under 2 bars."""
    moves = [abs(pct_change(a.close, b.close)) for a, b in pairwise(bars)]
    if not moves:
        return None
    return Decimal(statistics.median(moves)).quantize(TWO_DP, ROUND_HALF_UP)


def funding_paise_per_day(points: list[FundingPoint]) -> int | None:
    """Mean settled rate scaled to a day, on Rs 10,000. Positive = a long pays."""
    if not points:
        return None
    per_day = [p.rate * Decimal(24) / Decimal(p.interval_hours) for p in points]
    mean = sum(per_day, Decimal(0)) / Decimal(len(per_day))
    return int((mean * TEN_THOUSAND_RUPEES_PAISE).quantize(Decimal(1), ROUND_HALF_UP))


@dataclass(frozen=True, slots=True)
class InstrumentStats:
    typical_day_pct: Decimal | None
    typical_hour_pct: Decimal | None
    today_pct: Decimal | None
    funding_now_paise_per_day: int | None
    funding_7d_paise_per_day: int | None
    oi_now_contracts: Decimal | None
    oi_now_paise: int | None
    oi_7d_ago_contracts: Decimal | None
    oi_7d_ago_paise: int | None
    as_of: datetime


async def compute_stats(
    md: MarketData, symbol: str, now: datetime, today_start: datetime
) -> InstrumentStats:
    day_bars = await md.bars(symbol, "1d", now - timedelta(days=31), now)
    hour_bars = await md.bars(symbol, "1h", now - timedelta(days=30), now)
    s = floor_minute(today_start)
    opening = await md.bars(symbol, "1m", s, s + timedelta(minutes=1))
    latest = await md.latest(symbol)
    today = None
    if opening and latest is not None:
        today = pct_change(opening[0].open, latest[0])
    fund = await md.funding(symbol, now - timedelta(days=7))
    latest_fund = fund[-1:] if fund else []
    oi_now = await md.open_interest(symbol, now)
    oi_then = await md.open_interest(symbol, now - timedelta(days=7))
    return InstrumentStats(
        typical_day_pct=median_abs_close_to_close(day_bars[-31:]),
        typical_hour_pct=median_abs_close_to_close(hour_bars),
        today_pct=today,
        funding_now_paise_per_day=funding_paise_per_day(latest_fund),
        funding_7d_paise_per_day=funding_paise_per_day(fund),
        oi_now_contracts=oi_now.contracts if oi_now else None,
        oi_now_paise=oi_now.notional_paise if oi_now else None,
        oi_7d_ago_contracts=oi_then.contracts if oi_then else None,
        oi_7d_ago_paise=oi_then.notional_paise if oi_then else None,
        as_of=now,
    )
