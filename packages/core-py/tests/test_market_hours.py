"""Spec 01 acceptance test 3: a normal day, a US holiday, an early close, both
daylight-saving changes, and gold across a weekend.

Every expected UTC time below is worked out by hand in the comment above it,
from the New York local time and that date's offset, so this file doubles as the
spreadsheet (CLAUDE.md, Testing).

The offsets that matter, for 2026:

* EST is UTC-5. 09:30 local is 14:30 UTC, 16:00 local is 21:00 UTC.
* EDT is UTC-4. 09:30 local is 13:30 UTC, 16:00 local is 20:00 UTC.
* Daylight saving starts Sun 8 Mar 2026 and ends Sun 1 Nov 2026 (US rule:
  second Sunday in March, first Sunday in November).

The one-hour difference is the whole reason this module converts rather than
computing in UTC: a UTC-only implementation is correct for eight months a year.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time

import pytest

from fortitude_core.market_hours import (
    EARLY_CLOSE,
    ClosedReason,
    HolidayKind,
    MarketHolidays,
    calendar_from_rows,
    market_status,
)

# The fixtures spec 01 names, "dates to verify at build" (see OPEN-QUESTIONS Q9:
# the seeded NYSE calendar was written from memory and not checked against the
# published one). These tests do not depend on the dates being the *real* NYSE
# holidays — they depend on a date in `closed` behaving as closed.
INDEPENDENCE_DAY_OBSERVED_2026 = date(2026, 7, 3)
THANKSGIVING_HALF_DAY_2026 = date(2026, 11, 27)
CHRISTMAS_EVE_HALF_DAY_2026 = date(2026, 12, 24)

NYSE = MarketHolidays(
    closed=frozenset({INDEPENDENCE_DAY_OBSERVED_2026}),
    early_closes={
        THANKSGIVING_HALF_DAY_2026: EARLY_CLOSE,
        CHRISTMAS_EVE_HALF_DAY_2026: EARLY_CLOSE,
    },
)


def utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


class TestAlwaysOpen:
    """The `always` profile: the fake feed, and anything genuinely 24/7."""

    def test_it_is_open_on_a_sunday_at_three_in_the_morning(self) -> None:
        status = market_status("always", utc(2026, 11, 8, 3))
        assert status.open
        assert status.reason is None

    def test_it_does_not_promise_a_close(self) -> None:
        """A session that never ends has no next close to show."""
        assert market_status("always", utc(2026, 11, 8, 3)).next_close_utc is None


class TestUsEquityOnANormalDay:
    """Mon-Fri 09:30-16:00 New York. Monday 9 Nov 2026 is EST (UTC-5)."""

    def test_the_middle_of_the_session_is_open(self) -> None:
        # Mon 9 Nov 2026, 15:00 UTC = 10:00 EST. Session is 14:30-21:00 UTC.
        status = market_status("us_equity", utc(2026, 11, 9, 15), NYSE)
        assert status.open
        # Close is 16:00 EST = 21:00 UTC.
        assert status.next_close_utc == utc(2026, 11, 9, 21)

    def test_before_the_open_is_shut_and_names_the_open(self) -> None:
        # Mon 9 Nov 2026, 13:00 UTC = 08:00 EST, ninety minutes early.
        status = market_status("us_equity", utc(2026, 11, 9, 13), NYSE)
        assert not status.open
        assert status.reason is ClosedReason.BEFORE_OPEN
        # 09:30 EST the same morning = 14:30 UTC.
        assert status.next_open_utc == utc(2026, 11, 9, 14, 30)

    def test_the_opening_bell_itself_is_open(self) -> None:
        """09:30:00 is inside the session. A strict `>` would lose the first tick."""
        assert market_status("us_equity", utc(2026, 11, 9, 14, 30), NYSE).open

    def test_the_closing_bell_itself_is_shut(self) -> None:
        """16:00:00 is outside it. The two boundaries point opposite ways on
        purpose, so the session is [open, close) and one instant belongs to one
        session only."""
        status = market_status("us_equity", utc(2026, 11, 9, 21), NYSE)
        assert not status.open
        assert status.reason is ClosedReason.AFTER_CLOSE

    def test_after_the_close_points_at_the_next_morning(self) -> None:
        # Mon 9 Nov 2026, 22:00 UTC = 17:00 EST. Next open is Tue 10 Nov
        # 09:30 EST = 14:30 UTC.
        status = market_status("us_equity", utc(2026, 11, 9, 22), NYSE)
        assert status.next_open_utc == utc(2026, 11, 10, 14, 30)

    def test_a_saturday_is_the_weekend_not_a_holiday(self) -> None:
        # Sat 14 Nov 2026. Next open is Mon 16 Nov 09:30 EST = 14:30 UTC.
        status = market_status("us_equity", utc(2026, 11, 14, 15), NYSE)
        assert not status.open
        assert status.reason is ClosedReason.WEEKEND
        assert status.next_open_utc == utc(2026, 11, 16, 14, 30)

    def test_a_sunday_too(self) -> None:
        status = market_status("us_equity", utc(2026, 11, 15, 15), NYSE)
        assert status.reason is ClosedReason.WEEKEND
        assert status.next_open_utc == utc(2026, 11, 16, 14, 30)


class TestUsEquityOnAHoliday:
    def test_a_holiday_is_shut_all_day(self) -> None:
        # Fri 3 Jul 2026, 15:00 UTC = 11:00 EDT: mid-session on a normal day.
        status = market_status("us_equity", utc(2026, 7, 3, 15), NYSE)
        assert not status.open
        assert status.reason is ClosedReason.HOLIDAY

    def test_the_holiday_is_skipped_when_looking_for_the_next_open(self) -> None:
        # Thu 2 Jul 2026 22:00 UTC = 18:00 EDT, after the close. Friday is the
        # observed holiday and the weekend follows, so the next open is
        # Mon 6 Jul 09:30 EDT = 13:30 UTC.
        status = market_status("us_equity", utc(2026, 7, 2, 22), NYSE)
        assert status.next_open_utc == utc(2026, 7, 6, 13, 30)

    def test_without_the_calendar_a_holiday_looks_like_a_normal_day(self) -> None:
        """The reason `holidays` is not optional in practice.

        Spelled out as a test because the failure mode is silent: an entry
        allowed on a day the market is shut, with a price that is hours stale.
        """
        assert market_status("us_equity", utc(2026, 7, 3, 15)).open


class TestUsEquityOnAHalfDay:
    def test_the_morning_is_open(self) -> None:
        # Fri 27 Nov 2026, 15:00 UTC = 10:00 EST.
        status = market_status("us_equity", utc(2026, 11, 27, 15), NYSE)
        assert status.open
        # Early close is 13:00 EST = 18:00 UTC, not 21:00.
        assert status.next_close_utc == utc(2026, 11, 27, 18)

    def test_the_afternoon_is_shut(self) -> None:
        # 19:00 UTC = 14:00 EST, an hour after the early bell. On a normal day
        # this is mid-session, which is what makes it the case worth testing.
        status = market_status("us_equity", utc(2026, 11, 27, 19), NYSE)
        assert not status.open
        assert status.reason is ClosedReason.AFTER_CLOSE

    def test_a_half_day_still_opens_at_the_usual_time(self) -> None:
        status = market_status("us_equity", utc(2026, 11, 27, 13), NYSE)
        assert status.next_open_utc == utc(2026, 11, 27, 14, 30)

    def test_christmas_eve_is_the_same_shape(self) -> None:
        # Thu 24 Dec 2026, 19:00 UTC = 14:00 EST.
        assert not market_status("us_equity", utc(2026, 12, 24, 19), NYSE).open


class TestBothDaylightSavingChanges:
    """The case a UTC-only implementation gets wrong for four months a year.

    The same local session maps to different UTC windows either side of the
    changeover, and the error is exactly one hour — small enough to look like a
    rounding problem and large enough to allow an entry after the bell.
    """

    def test_the_friday_before_dst_starts_is_est(self) -> None:
        # Fri 6 Mar 2026 is EST (UTC-5). 09:30 local = 14:30 UTC,
        # 16:00 local = 21:00 UTC.
        status = market_status("us_equity", utc(2026, 3, 6, 15), NYSE)
        assert status.open
        assert status.next_close_utc == utc(2026, 3, 6, 21)

    def test_the_monday_after_dst_starts_is_edt(self) -> None:
        # DST starts Sun 8 Mar 2026. Mon 9 Mar is EDT (UTC-4):
        # 09:30 local = 13:30 UTC, 16:00 local = 20:00 UTC.
        status = market_status("us_equity", utc(2026, 3, 9, 15), NYSE)
        assert status.open
        assert status.next_close_utc == utc(2026, 3, 9, 20)

    def test_1330_utc_is_shut_in_winter_and_open_in_summer(self) -> None:
        """One instant-of-day, two answers. This is the bug, stated directly."""
        # 13:30 UTC = 08:30 EST on 6 Mar: an hour before the open.
        assert not market_status("us_equity", utc(2026, 3, 6, 13, 30), NYSE).open
        # 13:30 UTC = 09:30 EDT on 9 Mar: the opening bell.
        assert market_status("us_equity", utc(2026, 3, 9, 13, 30), NYSE).open

    def test_2030_utc_is_open_in_winter_and_shut_in_summer(self) -> None:
        # 20:30 UTC = 15:30 EST on 6 Mar: half an hour before the close.
        assert market_status("us_equity", utc(2026, 3, 6, 20, 30), NYSE).open
        # 20:30 UTC = 16:30 EDT on 9 Mar: half an hour after it.
        assert not market_status("us_equity", utc(2026, 3, 9, 20, 30), NYSE).open

    def test_the_friday_before_dst_ends_is_edt(self) -> None:
        # DST ends Sun 1 Nov 2026. Fri 30 Oct is still EDT (UTC-4).
        status = market_status("us_equity", utc(2026, 10, 30, 15), NYSE)
        assert status.open
        assert status.next_close_utc == utc(2026, 10, 30, 20)

    def test_the_monday_after_dst_ends_is_est(self) -> None:
        # Mon 2 Nov 2026 is EST (UTC-5).
        status = market_status("us_equity", utc(2026, 11, 2, 15), NYSE)
        assert status.open
        assert status.next_close_utc == utc(2026, 11, 2, 21)

    def test_the_next_open_crosses_the_changeover_correctly(self) -> None:
        # Fri 30 Oct 2026 21:00 UTC = 17:00 EDT, after the close. The next open
        # is Mon 2 Nov, by which time the clocks have gone back: 09:30 EST =
        # 14:30 UTC, not 13:30.
        status = market_status("us_equity", utc(2026, 10, 30, 21), NYSE)
        assert status.next_open_utc == utc(2026, 11, 2, 14, 30)


class TestGoldAcrossAWeekend:
    """(Assumption) Shut Fri 17:00 to Sun 18:00 New York. Spec 01's default."""

    def test_midweek_is_open(self) -> None:
        status = market_status("gold_24x5", utc(2026, 11, 11, 3))
        assert status.open

    def test_three_in_the_morning_on_a_tuesday_is_open(self) -> None:
        """The point of 24x5: gold trades while India is asleep and while New
        York is. Only the weekend is shut."""
        assert market_status("gold_24x5", utc(2026, 11, 10, 8)).open

    def test_friday_before_five_is_open(self) -> None:
        # Fri 13 Nov 2026, 21:00 UTC = 16:00 EST, an hour before the close.
        status = market_status("gold_24x5", utc(2026, 11, 13, 21))
        assert status.open
        # Close is 17:00 EST = 22:00 UTC.
        assert status.next_close_utc == utc(2026, 11, 13, 22)

    def test_friday_evening_is_shut(self) -> None:
        # Fri 13 Nov 2026, 22:00 UTC = 17:00 EST exactly.
        status = market_status("gold_24x5", utc(2026, 11, 13, 22))
        assert not status.open
        assert status.reason is ClosedReason.WEEKEND
        # Opens Sun 15 Nov 18:00 EST = Sun 23:00 UTC.
        assert status.next_open_utc == utc(2026, 11, 15, 23)

    def test_saturday_is_shut(self) -> None:
        status = market_status("gold_24x5", utc(2026, 11, 14, 12))
        assert not status.open
        assert status.next_open_utc == utc(2026, 11, 15, 23)

    def test_sunday_before_six_is_shut(self) -> None:
        # Sun 15 Nov 2026, 22:00 UTC = 17:00 EST, an hour early.
        status = market_status("gold_24x5", utc(2026, 11, 15, 22))
        assert not status.open
        assert status.next_open_utc == utc(2026, 11, 15, 23)

    def test_sunday_evening_reopens(self) -> None:
        # Sun 15 Nov 2026, 23:00 UTC = 18:00 EST exactly.
        status = market_status("gold_24x5", utc(2026, 11, 15, 23))
        assert status.open
        # Next close is Fri 20 Nov 17:00 EST = 22:00 UTC.
        assert status.next_close_utc == utc(2026, 11, 20, 22)

    def test_gold_ignores_nyse_holidays(self) -> None:
        """Gold is not an equity. 3 Jul shuts the stock perps, not this one."""
        assert market_status("gold_24x5", utc(2026, 7, 3, 15), NYSE).open

    def test_the_weekend_window_shifts_with_daylight_saving(self) -> None:
        # Fri 30 Oct 2026 is EDT (UTC-4), so 17:00 local = 21:00 UTC.
        assert not market_status("gold_24x5", utc(2026, 10, 30, 21)).open
        # An hour earlier is still inside the week.
        assert market_status("gold_24x5", utc(2026, 10, 30, 20, 59)).open


class TestFailingClosed:
    def test_an_unknown_profile_raises(self) -> None:
        """Rule 11. An unknown profile means a schema CHECK let something
        through, and the safe answer to "may he enter?" is not "yes"."""
        with pytest.raises(ValueError, match="unknown market_hours_profile"):
            market_status("nse_equity", utc(2026, 11, 9, 15))

    def test_a_naive_instant_is_refused(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            market_status("us_equity", datetime(2026, 11, 9, 15, 0), NYSE)  # noqa: DTZ001


class TestBuildingTheCalendarFromRows:
    def test_closed_and_early_close_rows_both_land(self) -> None:
        calendar = calendar_from_rows(
            [
                (date(2026, 7, 3), "closed", None),
                (date(2026, 11, 27), "early_close", time(13, 0)),
            ]
        )
        assert calendar.kind(date(2026, 7, 3)) is HolidayKind.CLOSED
        assert calendar.kind(date(2026, 11, 27)) is HolidayKind.EARLY_CLOSE
        assert calendar.close_time(date(2026, 11, 27)) == time(13, 0)

    def test_an_ordinary_day_has_no_kind_and_the_regular_close(self) -> None:
        calendar = calendar_from_rows([])
        assert calendar.kind(date(2026, 11, 9)) is None
        assert calendar.close_time(date(2026, 11, 9)) == time(16, 0)

    def test_an_early_close_with_no_time_is_refused(self) -> None:
        """The schema forbids it, so reaching here means the constraint went.

        Treating the day as a full session would allow entries ninety minutes
        after the bell, which is the kind of wrong that looks like nothing.
        """
        with pytest.raises(ValueError, match="close_time_local"):
            calendar_from_rows([(date(2026, 11, 27), "early_close", None)])

    def test_an_unknown_kind_is_refused(self) -> None:
        with pytest.raises(ValueError, match=r"unknown market_holidays\.kind"):
            calendar_from_rows([(date(2026, 11, 27), "half_day", time(13, 0))])
