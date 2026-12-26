"""Time (R11): store UTC, display IST, measure the day in UTC.

Three clocks matter and they are not interchangeable:

- **UTC** is storage and arithmetic. Every ``timestamptz`` column is written in
  UTC, and every comparison happens here.
- **IST** is the trader. Asia/Kolkata, a fixed UTC+05:30 — India has no
  daylight saving, so this needs no timezone database.
- **America/New_York** decides whether the US market is open, which gates new
  entries in stock, silver and oil perps. That lives in ``market_hours.py``
  (F6), because it needs the holiday table.

**The trading day starts at 00:00 UTC, which is 05:30 IST.** Daily loss limits,
trade counts and stop-out counts are all measured against it. That is a day
boundary in the middle of his early morning, not at his midnight, so anything
that shows a daily figure says which day it means — see ``trading_day_label``.

A naive datetime is refused everywhere here. The alternative is guessing a
timezone, and a guess that is wrong by five and a half hours puts a loss in the
wrong day and lets him trade past a limit he already hit.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Final

__all__ = [
    "IST",
    "format_ist",
    "in_quiet_hours",
    "is_aware",
    "to_ist",
    "trading_day",
    "trading_day_bounds",
    "trading_day_label",
    "utc_now",
]

IST: Final = timezone(timedelta(hours=5, minutes=30), "IST")
"""Asia/Kolkata as a fixed offset.

India has observed no daylight saving since 1945, so a fixed offset is exactly
right and avoids depending on the host's tz database.
"""

_RESET_IST: Final = "05:30 IST"


def is_aware(moment: datetime) -> bool:
    """Does this datetime know what timezone it is in?"""
    return moment.tzinfo is not None and moment.tzinfo.utcoffset(moment) is not None


def _require_aware(moment: datetime, what: str = "moment") -> datetime:
    if not is_aware(moment):
        raise ValueError(
            f"{what} must be timezone-aware; a naive datetime means guessing a "
            "timezone, and guessing wrong by 05:30 puts a loss in the wrong "
            "trading day"
        )
    return moment


def utc_now() -> datetime:
    """Now, in UTC, aware. The only way this codebase asks the time."""
    return datetime.now(UTC)


def to_ist(moment: datetime) -> datetime:
    """The same instant, as the trader's clock shows it. Display only."""
    return _require_aware(moment).astimezone(IST)


def format_ist(moment: datetime) -> str:
    """``2026-11-05 15:45 IST`` — a timestamp on a screen or in an alert."""
    return to_ist(moment).strftime("%Y-%m-%d %H:%M IST")


def trading_day(moment: datetime) -> date:
    """Which trading day an instant belongs to.

    Converts to UTC first and takes the calendar date there, so an input in any
    timezone lands on the same day as the database would put it.
    """
    return _require_aware(moment).astimezone(UTC).date()


def trading_day_bounds(day: date | datetime) -> tuple[datetime, datetime]:
    """``[start, end)`` in UTC for a trading day.

    The end is exclusive and equal to the next day's start, so a fill exactly on
    the boundary counts once, in the later day. Every day is exactly 24 hours,
    which is the reason the boundary is defined in UTC rather than in IST.
    """
    if isinstance(day, datetime):
        day = trading_day(day)
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return start, start + timedelta(days=1)


def trading_day_label(moment: datetime) -> str:
    """``2026-11-05 UTC (resets 05:30 IST)``.

    Used wherever a daily figure is shown, because "today" on a limits screen is
    not "today" on his wall clock and the difference is five and a half hours of
    trading.
    """
    return f"{trading_day(moment).isoformat()} UTC (resets {_RESET_IST})"


def in_quiet_hours(now: datetime, start: time, end: time) -> bool:
    """Is ``now`` inside his quiet-hours window (N2), on the IST wall clock?

    The window may cross midnight (23:00 to 07:00 is the default). A window
    whose start equals its end is no window at all. Here rather than in the api
    because the engine raises alerts too - a fill, a stop or a target hit - in
    the same transaction as the fill, and both must hold an alert the same way.
    """
    local = to_ist(now).time().replace(tzinfo=None)
    if start == end:
        return False
    if start < end:
        return start <= local < end
    return local >= start or local < end
