"""Joining a backup series onto an instrument's own bars: by returns, refused when unsure."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fortitude_worker.lab.models import DailyBar
from fortitude_worker.lab.splice import (
    SpliceRefused,
    backup_note,
    history_years,
    return_correlation,
    splice_backwards,
)

DAY0 = datetime(2020, 1, 1, tzinfo=UTC)


def walk(days: int, *, start: int = 0, level: str = "100", seed: int = 1) -> list[DailyBar]:
    """A deterministic zig-zag path, so returns vary and correlate with a scaled copy."""
    price = Decimal(level)
    out: list[DailyBar] = []
    for i in range(start, start + days):
        step = Decimal(((i * 7 + seed) % 11) - 5) / 1000  # -0.5% .. +0.5%
        open_ = price
        close = (open_ * (1 + step)).quantize(Decimal("0.0001"))
        out.append(
            DailyBar(
                DAY0 + timedelta(days=i),
                open_,
                max(open_, close) * Decimal("1.002"),
                min(open_, close) * Decimal("0.998"),
                close,
                Decimal(1),
            )
        )
        price = close
    return out


def scaled(bars: list[DailyBar], factor: str) -> list[DailyBar]:
    f = Decimal(factor)
    return [DailyBar(b.ts, b.open * f, b.high * f, b.low * f, b.close * f, b.volume) for b in bars]


def test_the_backup_extends_history_backwards_at_the_instruments_own_level() -> None:
    """A backup trading at 60% of the venue's level: the joined bars carry the venue's level
    and the backup's returns, and the venue's own bars are untouched."""
    full = walk(400)
    own = full[300:]  # the venue has the last 100 days
    backup = scaled(full, "0.6")  # same path, a different price level
    bars, report = splice_backwards(own, backup)

    assert len(bars) == 400 and bars[300:] == own
    assert report.backup_bars == 300 and report.own_bars == 100 and report.overlap_days == 100
    assert report.correlation == Decimal("1.0000")
    # Every joined bar is back at the instrument's level, so no rupee figure moves by the gap.
    for joined, original in zip(bars[:300], full[:300], strict=True):
        assert abs(joined.close - original.close) < Decimal("0.0001")
    # And every return is the backup's own.
    r_joined = bars[150].close / bars[149].close
    r_backup = backup[150].close / backup[149].close
    assert abs(r_joined - r_backup) < Decimal("0.000001")


def test_too_few_shared_days_is_refused() -> None:
    full = walk(200)
    with pytest.raises(SpliceRefused, match="shares 10 days"):
        splice_backwards(full[190:], full)


def test_a_series_that_does_not_move_with_the_instrument_is_refused() -> None:
    """The guard against a wrong symbol: same dates, unrelated path."""
    own = walk(100, start=200, seed=1)
    stranger = walk(300, seed=4)
    with pytest.raises(SpliceRefused, match="correlate"):
        splice_backwards(own, stranger)


def test_an_instrument_with_no_bars_of_its_own_is_refused() -> None:
    with pytest.raises(SpliceRefused, match="no daily bars of its own"):
        splice_backwards([], walk(300))


def test_a_flat_series_has_no_correlation_to_measure() -> None:
    flat = [Decimal(100)] * 40
    with pytest.raises(SpliceRefused, match="does not move"):
        return_correlation(flat, flat)


def test_the_note_says_backup_and_names_nobody() -> None:
    note = backup_note(6, datetime(2026, 3, 26, tzinfo=UTC))
    assert note == (
        "Backtested on 6 years of history from a backup source "
        "(this instrument's own prices from Mar 2026)"
    )
    assert "binance" not in note.lower() and "delta" not in note.lower()
    assert backup_note(1, DAY0).startswith("Backtested on 1 year of")


def test_history_years_is_whole_years_and_at_least_one() -> None:
    assert history_years(walk(2273)) == 6
    assert history_years(walk(30)) == 1
