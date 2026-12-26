from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fortitude_engine.trading.stopodds import DailyBar, count_stop_odds

NOW = datetime(2026, 11, 13, 12, tzinfo=UTC)
D = Decimal


def bars(n: int, *, low: str = "99", high: str = "101") -> list[DailyBar]:
    return [DailyBar(NOW - timedelta(days=i + 1), D(100), D(high), D(low)) for i in range(n)]


def test_no_candles_says_so_and_states_zero_found() -> None:
    r = count_stop_odds([], stop_pct=D(1), days=90, now=NOW)
    assert (r.status, r.days_found, r.hit_long, r.hit_short) == (
        "not_enough_history",
        0,
        None,
        None,
    )


def test_fewer_than_asked_is_not_padded_or_scaled() -> None:
    r = count_stop_odds(bars(60), stop_pct=D(1), days=90, now=NOW)
    assert r.status == "not_enough_history" and r.days_found == 60
    assert r.hit_long is None and r.hit_short is None


def test_counts_exactly_the_newest_n_days() -> None:
    data = bars(10)
    # Make the oldest 5 big movers; asking for 5 must not see them.
    data = [b if i < 5 else DailyBar(b.ts, b.open, D(110), D(90)) for i, b in enumerate(data)]
    r = count_stop_odds(data, stop_pct=D(5), days=5, now=NOW)
    assert (r.status, r.hit_long, r.hit_short) == ("ok", 0, 0)
    assert count_stop_odds(data, stop_pct=D(5), days=10, now=NOW).hit_long == 5


def test_threshold_is_inclusive_and_exact() -> None:
    r = count_stop_odds(bars(3, low="99", high="101"), stop_pct=D(1), days=3, now=NOW)
    assert (r.hit_long, r.hit_short) == (3, 3)
    r = count_stop_odds(bars(3, low="99.01", high="100.99"), stop_pct=D(1), days=3, now=NOW)
    assert (r.hit_long, r.hit_short) == (0, 0)


def test_old_history_is_not_the_recent_days() -> None:
    old = [DailyBar(NOW - timedelta(days=100 + i), D(100), D(101), D(99)) for i in range(90)]
    assert count_stop_odds(old, stop_pct=D(1), days=90, now=NOW).status == "not_enough_history"


def test_zero_stop_is_rejected() -> None:
    with pytest.raises(ValueError):
        count_stop_odds(bars(3), stop_pct=D(0), days=3, now=NOW)


# ---------------------------------------------------------------------------
# Whose bars were counted (oil's backup series)
# ---------------------------------------------------------------------------


def test_the_source_defaults_to_the_venues_own() -> None:
    """Every instrument answers from its own history unless told otherwise, so
    a caller that forgets to pass a source cannot accidentally label an answer
    as a stand-in."""
    assert count_stop_odds(bars(90), stop_pct=D(1), days=90, now=NOW).source == "venue"
    assert count_stop_odds([], stop_pct=D(1), days=90, now=NOW).source == "venue"


def test_a_backup_answer_says_so_in_both_outcomes() -> None:
    """A label that survived only the happy path would be worse than none: the
    'not enough history' answer is the one oil gives today."""
    ok = count_stop_odds(bars(90), stop_pct=D(1), days=90, now=NOW, source="backup")
    assert (ok.status, ok.source) == ("ok", "backup")
    short = count_stop_odds(bars(10), stop_pct=D(1), days=90, now=NOW, source="backup")
    assert (short.status, short.source) == ("not_enough_history", "backup")


def test_the_count_is_scale_free_so_a_series_at_another_level_gives_the_same_answer() -> None:
    """Why a backup series may be counted at all.

    Oil's backup (WTI, ``CLUSDT``) trades about 60% below the venue's oil. Both
    measures here are a fraction of the bar's own open, so the level divides
    out: the same day's shape at 87 and at 145 is the same answer. Anything
    that read a level instead - a chart, a mark, a fill - would be wrong by
    that 60%, which is why nothing else may touch these bars.
    """
    venue = [
        DailyBar(NOW - timedelta(days=i + 1), D(145), D("147.9"), D("142.1")) for i in range(90)
    ]
    backup = [
        DailyBar(NOW - timedelta(days=i + 1), D(87), D("88.74"), D("85.26")) for i in range(90)
    ]
    at_venue = count_stop_odds(venue, stop_pct=D(2), days=90, now=NOW)
    at_backup = count_stop_odds(backup, stop_pct=D(2), days=90, now=NOW, source="backup")
    assert (at_venue.hit_long, at_venue.hit_short) == (90, 90)
    assert (at_backup.hit_long, at_backup.hit_short) == (at_venue.hit_long, at_venue.hit_short)
