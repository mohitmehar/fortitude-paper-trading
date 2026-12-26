"""Extend an instrument's own daily bars backwards with a backup series' returns.

The owner's Q27 decision (17 Nov 2026, ADR 0009): figures derived from the
backup source's deeper history may be used when the venue's own is too short
for the desk to judge a strategy. This is the one place that joins the two.

**Returns, never levels.** A backup series need not trade at the venue's price
(oil's sits about 60% below). So the backup bars are rescaled by one factor -
the median ratio of the two closes over the days both exist - and only the bars
from *before* the venue's first day are kept. Every daily return and every
bar's shape (``(high - open) / open`` and so on) is the backup's own; every
price level is the venue's. From the venue's first bar onwards the series is
the venue's own bars, untouched, so a paper run's signals are compared against
the instrument itself.

**Refused, not guessed.** The join is refused (:class:`SpliceRefused`) when the
two overlap on too few days to measure, or when their daily returns do not move
together closely enough to be the same thing. That is what keeps a wrong
symbol - a memecoin that happens to be called ``SPX`` - from becoming five years
of somebody's backtest.

The result feeds a backtest only. It is never a price: the paper venue fills on
the order book and cannot import this package's backup reader
(``paper-fills-never-use-backup-history``).

``Decimal`` throughout; this package has no ``float`` (``test_lab_no_float``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from typing import Final

from fortitude_worker.lab.models import DailyBar

#: (Assumption) the fewest days the two series must share before the join is
#: measured at all. Thirty daily returns is the least a correlation means much on.
MIN_OVERLAP_DAYS: Final = 30
#: (Assumption) the daily-return correlation the two must reach over the overlap.
#: The same bar as spec 01's agreement check (0.95), on daily rather than
#: 15-minute returns. Oil against WTI measured 0.980; gold against Paxos gold 0.99+.
MIN_RETURN_CORRELATION: Final = Decimal("0.95")

_PRICE: Final = Decimal("0.00000001")


class SpliceRefused(ValueError):
    """The backup series cannot stand in for this instrument's history."""


@dataclass(frozen=True, slots=True)
class SpliceReport:
    """What the join did, so the figures built on it can say so."""

    own_bars: int
    backup_bars: int
    overlap_days: int
    correlation: Decimal
    scale: Decimal
    backup_from: datetime | None
    backup_to: datetime | None


def _day(bar: DailyBar) -> date:
    return bar.ts.date()


def _median(values: Sequence[Decimal]) -> Decimal:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def return_correlation(a: Sequence[Decimal], b: Sequence[Decimal]) -> Decimal:
    """Pearson correlation of the day-to-day returns of two equal-length close series."""
    if len(a) != len(b) or len(a) < 3:
        raise SpliceRefused("too few shared days to measure the returns")
    ra = [a[i] / a[i - 1] - 1 for i in range(1, len(a))]
    rb = [b[i] / b[i - 1] - 1 for i in range(1, len(b))]
    with localcontext() as ctx:
        ctx.prec = 40
        n = Decimal(len(ra))
        ma, mb = sum(ra) / n, sum(rb) / n
        cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb, strict=True))
        va = sum((x - ma) ** 2 for x in ra)
        vb = sum((y - mb) ** 2 for y in rb)
        if va == 0 or vb == 0:
            raise SpliceRefused("one of the two series does not move over the shared days")
        return (cov / (va * vb).sqrt()).quantize(Decimal("0.0001"))


def splice_backwards(
    own: Sequence[DailyBar],
    backup: Sequence[DailyBar],
    *,
    min_overlap_days: int = MIN_OVERLAP_DAYS,
    min_correlation: Decimal = MIN_RETURN_CORRELATION,
) -> tuple[list[DailyBar], SpliceReport]:
    """The venue's bars, preceded by the backup's bars rescaled to the venue's level.

    ``own`` and ``backup`` are daily bars in time order. Raises
    :class:`SpliceRefused` if the backup cannot be trusted to stand in.
    """
    if not own:
        raise SpliceRefused("the instrument has no daily bars of its own to join onto")
    backup_by_day = {_day(b): b for b in backup}
    shared = [(o, backup_by_day[_day(o)]) for o in own if _day(o) in backup_by_day]
    if len(shared) < min_overlap_days:
        raise SpliceRefused(
            f"the backup series shares {len(shared)} days with the instrument, "
            f"need {min_overlap_days}"
        )
    correlation = return_correlation([o.close for o, _ in shared], [b.close for _, b in shared])
    if correlation < min_correlation:
        raise SpliceRefused(
            f"the backup series' daily returns correlate {correlation} with the "
            f"instrument's, need {min_correlation}"
        )
    scale = _median([o.close / b.close for o, b in shared if b.close > 0])
    first = _day(own[0])
    earlier = [b for b in backup if _day(b) < first]

    def scaled(b: DailyBar) -> DailyBar:
        return DailyBar(
            b.ts,
            (b.open * scale).quantize(_PRICE),
            (b.high * scale).quantize(_PRICE),
            (b.low * scale).quantize(_PRICE),
            (b.close * scale).quantize(_PRICE),
            b.volume,
        )

    bars = [scaled(b) for b in earlier] + list(own)
    report = SpliceReport(
        own_bars=len(own),
        backup_bars=len(earlier),
        overlap_days=len(shared),
        correlation=correlation,
        scale=scale.quantize(Decimal("0.000001")),
        backup_from=earlier[0].ts if earlier else None,
        backup_to=earlier[-1].ts if earlier else None,
    )
    return bars, report


def history_years(bars: Sequence[DailyBar]) -> int:
    """Whole years the bars span, at least one: the N in "N years of history"."""
    if len(bars) < 2:
        return 1
    return max(1, (bars[-1].ts - bars[0].ts).days // 365)


_MONTHS: Final = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)  # fmt: skip


def backup_note(years: int, own_from: datetime) -> str:
    """The sentence every figure built on a splice carries. No third party is named (rule 9).

    It says which part is the stand-in: everything before the instrument's own
    first day, which is the honest version of "from a backup source".
    """
    unit = "year" if years == 1 else "years"
    since = f"{_MONTHS[own_from.month - 1]} {own_from.year}"
    return (
        f"Backtested on {years} {unit} of history from a backup source "
        f"(this instrument's own prices from {since})"
    )
