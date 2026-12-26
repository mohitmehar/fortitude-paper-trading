"""R11: UTC storage, IST display, and a trading day that starts at 00:00 UTC.

The boundary is the interesting part. Daily loss limits, trade counts and
stop-out counts all reset at 00:00 UTC, which is **05:30 IST** — an hour the
trader is asleep, and not the hour his wall clock calls midnight. Every case
below is about either side of that line.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from fortitude_core.timeutil import (
    IST,
    format_ist,
    is_aware,
    to_ist,
    trading_day,
    trading_day_bounds,
    trading_day_label,
    utc_now,
)


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


class TestNaiveDatetimesAreRefused:
    """A naive datetime is a bug waiting for a timezone to be guessed."""

    def test_trading_day_refuses_one(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            trading_day(datetime(2026, 11, 5, 10, 15))  # noqa: DTZ001

    def test_to_ist_refuses_one(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            to_ist(datetime(2026, 11, 5, 10, 15))  # noqa: DTZ001

    def test_is_aware_says_which_is_which(self) -> None:
        assert is_aware(utc("2026-11-05T10:15:00"))
        assert not is_aware(datetime(2026, 11, 5, 10, 15))  # noqa: DTZ001


class TestTheTradingDay:
    def test_it_is_the_utc_calendar_date(self) -> None:
        assert trading_day(utc("2026-11-05T10:15:00")) == date(2026, 11, 5)

    def test_it_has_rolled_over_at_midnight_utc(self) -> None:
        assert trading_day(utc("2026-11-05T00:00:00")) == date(2026, 11, 5)

    def test_one_microsecond_before_midnight_is_still_yesterday(self) -> None:
        assert trading_day(utc("2026-11-04T23:59:59.999999")) == date(2026, 11, 4)

    def test_an_ist_evening_is_the_same_utc_day(self) -> None:
        # 23:00 IST on 5 Nov is 17:30 UTC on 5 Nov.
        assert trading_day(utc("2026-11-05T17:30:00")) == date(2026, 11, 5)

    def test_an_ist_early_morning_is_still_the_previous_day(self) -> None:
        """This is the case that catches a wall-clock implementation.

        05:00 IST on 5 Nov is 23:30 UTC on 4 Nov, so a loss taken then still
        counts against the 4th's daily limit.
        """
        assert trading_day(utc("2026-11-04T23:30:00")) == date(2026, 11, 4)

    def test_0530_ist_is_exactly_the_rollover(self) -> None:
        before = utc("2026-11-04T23:59:59")
        after = utc("2026-11-05T00:00:00")
        assert format_ist(after) == "2026-11-05 05:30 IST"
        assert trading_day(before) != trading_day(after)

    def test_it_accepts_an_ist_input_and_still_answers_in_utc(self) -> None:
        """Converting first would be the obvious mistake, so it is tested."""
        ist_morning = datetime(2026, 11, 5, 5, 0, tzinfo=IST)  # 23:30 UTC on the 4th
        assert trading_day(ist_morning) == date(2026, 11, 4)


class TestTradingDayBounds:
    def test_they_are_midnight_to_midnight_utc(self) -> None:
        start, end = trading_day_bounds(date(2026, 11, 5))
        assert start == utc("2026-11-05T00:00:00")
        assert end == utc("2026-11-06T00:00:00")

    def test_the_end_is_exclusive_so_days_do_not_overlap(self) -> None:
        _, end_of_fifth = trading_day_bounds(date(2026, 11, 5))
        start_of_sixth, _ = trading_day_bounds(date(2026, 11, 6))
        assert end_of_fifth == start_of_sixth
        assert trading_day(end_of_fifth) == date(2026, 11, 6)

    def test_a_day_is_exactly_24_hours_because_utc_has_no_dst(self) -> None:
        # The same window in IST or New York would be 23 or 25 hours twice a
        # year, which is why the trading day is defined in UTC.
        for day in (date(2026, 3, 8), date(2026, 11, 1), date(2026, 11, 5)):
            start, end = trading_day_bounds(day)
            assert end - start == timedelta(hours=24)

    def test_it_accepts_a_datetime_too(self) -> None:
        start, end = trading_day_bounds(utc("2026-11-05T10:15:00"))
        assert start == utc("2026-11-05T00:00:00")
        assert end == utc("2026-11-06T00:00:00")


class TestIstDisplay:
    def test_ist_is_a_fixed_five_and_a_half_hours(self) -> None:
        """India has no daylight saving, so no timezone database is needed."""
        assert IST.utcoffset(None) == timedelta(hours=5, minutes=30)

    def test_it_shifts_by_five_thirty(self) -> None:
        assert to_ist(utc("2026-11-05T10:15:00")).hour == 15
        assert to_ist(utc("2026-11-05T10:15:00")).minute == 45

    def test_it_crosses_the_date_line_correctly(self) -> None:
        # 20:00 UTC is 01:30 IST the next day.
        shifted = to_ist(utc("2026-11-05T20:00:00"))
        assert shifted.date() == date(2026, 11, 6)
        assert format_ist(utc("2026-11-05T20:00:00")) == "2026-11-06 01:30 IST"

    def test_the_label_says_when_a_daily_limit_resets(self) -> None:
        """A limit that resets while he sleeps is a surprise unless we say so."""
        assert trading_day_label(utc("2026-11-05T10:15:00")) == (
            "2026-11-05 UTC (resets 05:30 IST)"
        )


class TestUtcNow:
    def test_it_is_aware_and_in_utc(self) -> None:
        now = utc_now()
        assert now.tzinfo is UTC

    def test_it_is_actually_now(self) -> None:
        before = datetime.now(UTC)
        sampled = utc_now()
        after = datetime.now(UTC)
        assert before <= sampled <= after
