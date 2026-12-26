"""Binance klines, and the agreement check that decides whether to trust them.

Two pieces:

* :class:`BinanceHistory` fetches public klines. Read-only, no credentials —
  Binance's kline endpoint needs none, which is the only reason this is allowed
  to exist outside the venue seam's own adapter.
* :func:`check_agreement` compares a Binance series against the venue's own
  over a recent window, and is what gates every later use. Spec 01's bars
  (Assumption): 15-minute return correlation at least 0.95, median gap at most
  50 bps.

**Why a check at all.** Binance's XAUT/USDT and the venue's XAUTUSD track the
same metal on different books. Most of the time they agree closely; when they do
not — a depeg, a venue halt, a listing change — a backtest run on the wrong one
produces a number the trader would act on. So the series is ``approved`` or it
is not used, and "not used" is the default.

**The check is deliberately two-sided.** Correlation alone passes a series that
moves in perfect lockstep at a 3% offset, which is a different instrument.
Median gap alone passes one that sits at the right level and is pure noise. Each
catches what the other misses.

Everything here is :class:`~decimal.Decimal`. Correlation is a statistic rather
than money, so a float would not break the ledger — but the gap is measured in
basis points of price, these numbers decide whether a backtest is believed, and
mixing the two representations in one function is how a float leaks into the
one that matters.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from typing import Any, Final

import httpx

from fortitude_core.venues.base import Candle, CandleSeries, Resolution

__all__ = [
    "AGREEMENT_MAX_MEDIAN_GAP_BPS",
    "AGREEMENT_MIN_CORRELATION",
    "AgreementResult",
    "BinanceHistory",
    "BinanceHistoryError",
    "check_agreement",
]

# (Assumption) spec 01's bars. Config: BINANCE_AGREEMENT_MIN_CORRELATION and
# BINANCE_AGREEMENT_MAX_MEDIAN_GAP_BPS. Named here so a caller with no settings
# object uses the same numbers the worker does.
AGREEMENT_MIN_CORRELATION: Final = Decimal("0.95")
AGREEMENT_MAX_MEDIAN_GAP_BPS: Final = Decimal(50)

_BPS: Final = Decimal(10_000)

# Binance's own interval spellings. Ours are the schema's; these are theirs.
_INTERVALS: Final[Mapping[Resolution, str]] = {
    Resolution.MINUTE: "1m",
    Resolution.QUARTER_HOUR: "15m",
    Resolution.HOUR: "1h",
    Resolution.DAY: "1d",
}

# Binance caps a klines request at 1000 bars. Paging is the caller's job, and
# this is the number it needs.
MAX_BARS_PER_REQUEST: Final = 1_000


class BinanceHistoryError(RuntimeError):
    """Binance could not be read, or sent something unusable."""


class BinanceHistory:
    """Public klines. No credentials, and nothing that can place an order.

    The client is injected, so tests run against recorded fixtures through
    ``httpx.MockTransport`` and CI never calls the network.

    Not a ``VenueMarketData``: it has no product specs, no order book and no
    funding, because Binance is a history source here and not a venue we trade.
    Making it satisfy the seam would mean it could be passed anywhere the real
    adapter goes, and the one thing this must never do is price a fill.
    """

    def __init__(self, client: httpx.AsyncClient, *, path: str = "/api/v3/klines") -> None:
        self._client = client
        self._path = path

    async def candles(
        self,
        binance_symbol: str,
        resolution: Resolution,
        start: datetime,
        end: datetime,
        *,
        limit: int = MAX_BARS_PER_REQUEST,
    ) -> CandleSeries:
        """One page of klines, oldest first.

        ``start`` and ``end`` are inclusive of ``start`` and exclusive of
        ``end``, matching the venue adapter, so a caller paging over a range
        does not double-count a boundary bar.
        """
        try:
            response = await self._client.get(
                self._path,
                params={
                    "symbol": binance_symbol,
                    "interval": _INTERVALS[resolution],
                    "startTime": int(start.timestamp() * 1000),
                    "endTime": int(end.timestamp() * 1000),
                    "limit": min(limit, MAX_BARS_PER_REQUEST),
                },
            )
        except httpx.HTTPError as error:
            raise BinanceHistoryError(f"klines for {binance_symbol} failed: {error}") from error

        if response.status_code != httpx.codes.OK:
            raise BinanceHistoryError(
                f"klines for {binance_symbol} returned {response.status_code}"
            )

        try:
            rows = response.json()
        except ValueError as error:
            raise BinanceHistoryError("klines returned a body that is not JSON") from error

        if not isinstance(rows, list):
            raise BinanceHistoryError(f"klines for {binance_symbol} did not return a list")

        # Verified against the live endpoint: ``startTime`` and ``endTime`` are
        # both *inclusive* of a bar's open time, so a bar opening exactly at
        # ``end`` comes back. Dropped here, to keep the half-open range the
        # docstring promises and avoid double-counting a boundary bar when a
        # caller pages.
        candles = tuple(
            sorted(
                (c for c in (_parse_kline(row) for row in rows) if start <= c.ts < end),
                key=lambda c: c.ts,
            )
        )
        return CandleSeries(
            symbol=binance_symbol,
            resolution=resolution,
            candles=candles,
            source="binance",
        )


def _parse_kline(row: Any) -> Candle:
    """One Binance kline: a positional array, not an object.

    ``[openTime, open, high, low, close, volume, closeTime, ...]`` — the shape
    is verified against the live endpoint (12 elements; prices and volumes are
    strings), and reading it by index is why this needs its own parser rather
    than reusing the venue adapter's. Index 0 is the bar's *open* time.
    """
    if not isinstance(row, Sequence) or isinstance(row, str) or len(row) < 6:
        raise BinanceHistoryError(f"kline is not a 6+ element array: {row!r}")
    try:
        return Candle(
            # Milliseconds since the epoch, unlike the venue's microseconds.
            ts=datetime.fromtimestamp(int(row[0]) / 1000, tz=UTC),
            open=Decimal(str(row[1])),
            high=Decimal(str(row[2])),
            low=Decimal(str(row[3])),
            close=Decimal(str(row[4])),
            volume=Decimal(str(row[5])),
        )
    except (InvalidOperation, TypeError, ValueError, OSError, OverflowError) as error:
        raise BinanceHistoryError(f"kline is unusable: {row!r}") from error


@dataclass(frozen=True, slots=True)
class AgreementResult:
    """Did the backup series agree closely enough to be approved?

    Both measures are reported whether it passed or not, because the admin
    health screen shows them and "0.94 correlation" is a different problem from
    "0.99 correlation, 300 bps gap" — the first is noise, the second is a
    different instrument.
    """

    passed: bool
    correlation: Decimal | None
    median_gap_bps: Decimal | None
    compared_points: int
    reason: str | None = None


def _median(values: Sequence[Decimal]) -> Decimal:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _correlation(xs: Sequence[Decimal], ys: Sequence[Decimal]) -> Decimal | None:
    """Pearson correlation, in Decimal. ``None`` when either side never moves.

    A flat series has zero variance and no correlation is defined — which is a
    real case (a venue halt, a stablecoin) and must not read as 0.0, because
    0.0 would be reported as "failed the bar" when the truth is "there was
    nothing to compare".
    """
    n = Decimal(len(xs))
    if n < 2:
        return None

    mean_x = sum(xs, Decimal(0)) / n
    mean_y = sum(ys, Decimal(0)) / n

    covariance = sum(((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)), Decimal(0))
    var_x = sum(((x - mean_x) ** 2 for x in xs), Decimal(0))
    var_y = sum(((y - mean_y) ** 2 for y in ys), Decimal(0))

    if var_x == 0 or var_y == 0:
        return None

    return covariance / (var_x.sqrt() * var_y.sqrt())


def _returns(candles: Sequence[Candle]) -> list[Decimal]:
    out: list[Decimal] = []
    for previous, current in pairwise(candles):
        if previous.close == 0:
            continue
        out.append((current.close - previous.close) / previous.close)
    return out


def check_agreement(
    venue_series: CandleSeries,
    backup_series: CandleSeries,
    *,
    min_correlation: Decimal = AGREEMENT_MIN_CORRELATION,
    max_median_gap_bps: Decimal = AGREEMENT_MAX_MEDIAN_GAP_BPS,
    min_points: int = 20,
) -> AgreementResult:
    """Compare a backup series against the venue's own.

    Paired by timestamp, not by position. Two series over the same window can
    have different gaps in them — a venue outage, a Binance maintenance
    window — and comparing them index by index would silently align a 10:00
    bar with a 10:15 one and report a disagreement that is really a
    misalignment.

    Both bars must pass. See the module docstring: correlation alone approves a
    series that moves in lockstep at a 3% offset, and gap alone approves one
    that is at the right level and pure noise.
    """
    paired = _pair_by_timestamp(venue_series.candles, backup_series.candles)
    if len(paired) < min_points:
        return AgreementResult(
            passed=False,
            correlation=None,
            median_gap_bps=None,
            compared_points=len(paired),
            reason=(
                f"only {len(paired)} overlapping bars; at least {min_points} are "
                "needed before a correlation means anything"
            ),
        )

    venue_candles = [pair[0] for pair in paired]
    backup_candles = [pair[1] for pair in paired]

    gaps = [
        abs(backup.close - venue.close) / venue.close * _BPS
        for venue, backup in paired
        if venue.close != 0
    ]
    median_gap = _median(gaps) if gaps else None

    correlation = _correlation(_returns(venue_candles), _returns(backup_candles))

    if correlation is None:
        return AgreementResult(
            passed=False,
            correlation=None,
            median_gap_bps=median_gap,
            compared_points=len(paired),
            reason="one of the series never moves, so no correlation is defined",
        )

    reasons = []
    if correlation < min_correlation:
        reasons.append(f"correlation {correlation:.4f} is below {min_correlation}")
    if median_gap is None or median_gap > max_median_gap_bps:
        reasons.append(f"median gap {median_gap} bps is above {max_median_gap_bps}")

    return AgreementResult(
        passed=not reasons,
        correlation=correlation,
        median_gap_bps=median_gap,
        compared_points=len(paired),
        reason="; ".join(reasons) or None,
    )


def _pair_by_timestamp(
    venue: Sequence[Candle], backup: Sequence[Candle]
) -> list[tuple[Candle, Candle]]:
    by_ts = {candle.ts: candle for candle in backup}
    return [
        (candle, by_ts[candle.ts])
        for candle in sorted(venue, key=lambda c: c.ts)
        if candle.ts in by_ts
    ]


def history_window(
    *,
    now: datetime,
    resolution: Resolution,
    days_1m: int,
    years_1d: int,
) -> tuple[datetime, datetime]:
    """How far back to load, from spec 01's figures.

    180 days of 1-minute and 3 years of daily (config: BINANCE_HISTORY_DAYS_1M,
    BINANCE_HISTORY_YEARS_1D). A year is 365 days here: the drift against a leap
    year is under a day at the far end of a three-year window, and the
    alternative is a calendar dependency for a number that is a floor, not a
    boundary.
    """
    if resolution is Resolution.DAY:
        return now - timedelta(days=365 * years_1d), now
    return now - timedelta(days=days_1m), now


def already_loaded(existing: Sequence[datetime], candles: Sequence[Candle]) -> list[Candle]:
    """The candles not already stored. Spec 01: "a re-run loads nothing twice".

    A set difference on timestamps rather than an upsert, because the primary
    key on ``candles`` is (series_id, resolution, ts) and an upsert would hide
    the one case worth noticing: the same bar arriving with different prices,
    which means a reprocessed series rather than a duplicate load.
    """
    have = set(existing)
    return [candle for candle in candles if candle.ts not in have]


def labelled(series: CandleSeries, *, allow_backup: bool) -> CandleSeries | None:
    """Gate a series on whether backup data is acceptable here.

    Spec 01 acceptance test 3: ``get_candles(allow_backup=False)`` never returns
    Binance rows. ``None`` rather than an empty series, so a caller cannot
    mistake "refused" for "no data in that window".
    """
    if series.is_backup and not allow_backup:
        return None
    return series
