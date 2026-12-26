"""Clock, session and sub-day conditions on intraday bars (Q25).

Hand-checkable: flat prices, round numbers, and instants worked out on a calendar.
The US session is checked on both sides of the daylight-saving changeover, because
09:30 New York is 14:30 UTC in January and 13:30 UTC in July.
"""

from __future__ import annotations

import copy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from fortitude_core.market_hours import MarketHolidays
from fortitude_worker.lab.backtest import run_backtest
from fortitude_worker.lab.models import DailyBar, RefAccount
from fortitude_worker.lab.rules import Evaluator, SpecError, validate_spec
from fortitude_worker.lab.testing_data import HAND_COSTS, HAND_INSTRUMENT

ACCOUNT = RefAccount(budget_paise=2_500_000, risk_per_trade_paise=100_000)
MONDAY = datetime(2026, 3, 2, tzinfo=UTC)


def bars_of(
    start: datetime, count: int, minutes: int, price: str = "100", **overrides: dict[str, str]
) -> list[DailyBar]:
    out: list[DailyBar] = []
    for i in range(count):
        o = overrides.get(str(i), {})
        p = Decimal(price)
        out.append(
            DailyBar(
                start + timedelta(minutes=minutes * i),
                Decimal(o.get("open", p)),
                Decimal(o.get("high", p)),
                Decimal(o.get("low", p)),
                Decimal(o.get("close", p)),
            )
        )
    return out


def spec_of(timeframe: str, entry: list[dict[str, Any]], **case: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "c",
        "label": "test",
        "direction": "long",
        "entry": {"all_of": entry},
        "stop": {"pct_from_entry": "5"},
    }
    body.update(case)
    return {
        "name": "t",
        "version": 1,
        "instrument": "TEST",
        "timeframe": timeframe,
        "cases": [body],
    }


AT_14_UTC = {"type": "time_of_day", "op": "at", "time": "14:00", "tz": "UTC"}


# --------------------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "timeframe, cond",
    [
        ("1d", AT_14_UTC),
        ("1d", {"type": "us_session", "state": "closes"}),
        ("1d", {"type": "price_change", "window_hours": 6, "op": "<=", "pct": "-2"}),
        ("1h", {"type": "us_session", "state": "opens"}),  # 09:30 is not an hour boundary
        ("1h", {"type": "time_of_day", "op": "at", "time": "09:30", "tz": "UTC"}),
        ("1h", {"type": "time_of_day", "op": "at", "time": "09:00", "tz": "Asia/Kolkata"}),
    ],
)
def test_what_the_timeframe_cannot_see_is_refused(timeframe: str, cond: dict[str, Any]) -> None:
    with pytest.raises(SpecError):
        validate_spec(spec_of(timeframe, [cond]))


@pytest.mark.parametrize(
    "timeframe, cond",
    [
        ("1d", {"type": "weekday", "days": ["mon"], "tz": "UTC"}),
        ("1h", AT_14_UTC),
        ("1h", {"type": "us_session", "state": "closes"}),
        ("15m", {"type": "us_session", "state": "opens"}),
        ("15m", {"type": "time_of_day", "op": "at", "time": "09:00", "tz": "Asia/Kolkata"}),
        ("1h", {"type": "price_change", "window_hours": 6, "op": "<=", "pct": "-2"}),
    ],
)
def test_what_the_timeframe_can_see_is_accepted(timeframe: str, cond: dict[str, Any]) -> None:
    validate_spec(spec_of(timeframe, [cond]))


def test_hours_held_needs_intraday_bars() -> None:
    entry = [{"type": "weekday", "days": ["mon"], "tz": "UTC"}]
    with pytest.raises(SpecError):
        validate_spec(spec_of("1d", entry, time_exit={"after_hours": 6}))
    validate_spec(spec_of("1h", entry, time_exit={"after_hours": 6}))


def test_daily_window_under_a_day_still_refused_with_the_old_reason() -> None:
    cond = {"type": "price_change", "window_hours": 12, "op": "<=", "pct": "-1"}
    with pytest.raises(SpecError, match="whole days"):
        validate_spec(spec_of("1d", [cond]))


# --------------------------------------------------------------------------- the session


def _true_indices(spec: dict[str, Any], bars: list[DailyBar], **kw: Any) -> list[datetime]:
    ev = Evaluator(spec, bars, **kw)
    return [bars[i].ts + ev.bar_delta for i in range(len(bars)) if ev.all_of(ev.cases[0].entry, i)]


def test_us_open_and_close_move_an_hour_across_daylight_saving() -> None:
    opens = spec_of("15m", [{"type": "us_session", "state": "opens"}])
    closes = spec_of("1h", [{"type": "us_session", "state": "closes"}])
    # Wed 14 Jan 2026 (winter, UTC-5) and Wed 15 Jul 2026 (summer, UTC-4), a day of bars each.
    winter = bars_of(datetime(2026, 1, 14, tzinfo=UTC), 96, 15)
    summer = bars_of(datetime(2026, 7, 15, tzinfo=UTC), 96, 15)
    assert _true_indices(opens, winter) == [datetime(2026, 1, 14, 14, 30, tzinfo=UTC)]
    assert _true_indices(opens, summer) == [datetime(2026, 7, 15, 13, 30, tzinfo=UTC)]
    winter_h = bars_of(datetime(2026, 1, 14, tzinfo=UTC), 24, 60)
    summer_h = bars_of(datetime(2026, 7, 15, tzinfo=UTC), 24, 60)
    assert _true_indices(closes, winter_h) == [datetime(2026, 1, 14, 21, 0, tzinfo=UTC)]
    assert _true_indices(closes, summer_h) == [datetime(2026, 7, 15, 20, 0, tzinfo=UTC)]


def test_a_holiday_has_no_open_and_a_half_day_closes_at_one() -> None:
    from datetime import time

    holidays = MarketHolidays(
        closed=frozenset({date(2026, 1, 19)}),  # Martin Luther King Day
        early_closes={date(2026, 11, 27): time(13, 0)},  # the day after Thanksgiving
    )
    opens = spec_of("15m", [{"type": "us_session", "state": "opens"}])
    closes = spec_of("1h", [{"type": "us_session", "state": "closes"}])
    mlk = bars_of(datetime(2026, 1, 19, tzinfo=UTC), 96, 15)
    assert _true_indices(opens, mlk, holidays=holidays) == []
    assert len(_true_indices(opens, mlk)) == 1  # without the calendar a Monday is a Monday
    half = bars_of(datetime(2026, 11, 27, tzinfo=UTC), 24, 60)
    assert _true_indices(closes, half, holidays=holidays) == [
        datetime(2026, 11, 27, 18, 0, tzinfo=UTC)  # 13:00 EST
    ]


def test_session_is_new_york_time_not_the_instruments_clock() -> None:
    """A 24/7 perp's bars exist overnight; the session is shut then, and says so."""
    shut = spec_of("1h", [{"type": "us_session", "state": "is_shut"}])
    day = bars_of(datetime(2026, 1, 14, tzinfo=UTC), 24, 60)  # Wednesday
    # Decision instants 00:00..14:00 UTC and 21:00..24:00 UTC are outside 09:30-16:00 EST.
    got = {t.hour for t in _true_indices(shut, day)}
    assert got == set(range(1, 15)) | {21, 22, 23} | {0}


def test_weekday_reads_the_day_the_fill_happens_on() -> None:
    monday_only = spec_of("1h", [{"type": "weekday", "days": ["mon"], "tz": "UTC"}])
    week = bars_of(MONDAY, 24 * 7, 60)
    hits = _true_indices(monday_only, week)
    # Closes at 01:00..23:00 on Monday, and the final bar closing at midnight into next Monday.
    assert hits[0] == MONDAY + timedelta(hours=1) and hits[-1] == MONDAY + timedelta(days=7)
    assert len(hits) == 24


# --------------------------------------------------------------------------- the backtest


def _run(spec: dict[str, Any], bars: list[DailyBar]) -> Any:
    return run_backtest(spec, bars, HAND_INSTRUMENT, account=ACCOUNT, costs=HAND_COSTS)


def test_enter_at_a_time_and_leave_six_hours_later() -> None:
    spec = spec_of("1h", [AT_14_UTC], time_exit={"after_hours": 6})
    result = _run(spec, bars_of(MONDAY, 48, 60))
    first, second = result.trades
    # Signal at the close of the 13:00 bar; the fill is that decision's next open, 14:00.
    assert first.entry_ts == MONDAY + timedelta(hours=14)
    assert first.exit_ts == MONDAY + timedelta(hours=20)
    assert first.exit_reason == "time"
    assert second.entry_ts == MONDAY + timedelta(hours=38)
    assert first.entry_px == Decimal(100)
    # $10 at risk over a $5 stop distance is 2 contracts.
    assert first.contracts == 2


def test_hold_in_days_on_hourly_bars_counts_elapsed_time() -> None:
    spec = spec_of("1h", [AT_14_UTC], time_exit={"after_days": 1})
    result = _run(spec, bars_of(MONDAY, 72, 60))
    trade = result.trades[0]
    assert trade.exit_ts - trade.entry_ts == timedelta(hours=24)


def test_a_fall_over_six_hours_is_readable_on_hourly_bars() -> None:
    cond = {"type": "price_change", "window_hours": 6, "op": "<=", "pct": "-3"}
    spec = spec_of("1h", [cond], time_exit={"after_hours": 2})
    # Flat 100, then it drops to 96 across bars 10..12 and stays there.
    drop = {str(i): {"open": "96", "high": "96", "low": "96", "close": "96"} for i in range(11, 40)}
    bars = bars_of(MONDAY, 40, 60, **drop)
    result = _run(spec, bars)
    # Close of bar 11 is -4% against bar 5's close, so the first signal is bar 11 and fills at 12.
    assert result.trades[0].entry_ts == bars[12].ts


def test_a_hole_in_hourly_data_means_no_signal_not_a_wrong_one() -> None:
    cond = {"type": "price_change", "window_hours": 6, "op": "<=", "pct": "-3"}
    spec = spec_of("1h", [cond], time_exit={"after_hours": 2})
    bars = bars_of(
        MONDAY,
        40,
        60,
        **{str(i): {"close": "96", "open": "96", "high": "96", "low": "96"} for i in range(11, 40)},
    )
    del bars[8]  # one missing hour inside every 6-hour window that spans it
    ev = Evaluator(spec, bars)
    assert ev.condition(spec["cases"][0]["entry"]["all_of"][0], 11) is False  # spans the hole


def test_no_signal_reads_a_later_bar() -> None:
    """Change everything after bar 30; every decision up to then is unchanged."""
    spec = spec_of("1h", [AT_14_UTC], time_exit={"after_hours": 6})
    bars = bars_of(MONDAY, 72, 60)
    changed = copy.copy(bars)
    changed[31:] = bars_of(MONDAY + timedelta(hours=31), 41, 60, price="50")
    base = _run(spec, bars)
    other = _run(spec, changed)
    assert base.trades[0] == other.trades[0]


def test_us_session_rule_warns_when_no_calendar_was_given() -> None:
    spec = spec_of("1h", [{"type": "us_session", "state": "closes"}], time_exit={"after_hours": 2})
    bars = bars_of(datetime(2026, 1, 14, tzinfo=UTC), 72, 60)
    assert any("holidays" in w for w in _run(spec, bars).warnings)
    with_cal = run_backtest(
        spec,
        bars,
        HAND_INSTRUMENT,
        account=ACCOUNT,
        costs=HAND_COSTS,
        holidays=MarketHolidays(),
    )
    assert not any("holidays" in w for w in with_cal.warnings)
