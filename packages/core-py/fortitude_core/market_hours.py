"""Is this market open, and if not, when does it open? (Spec 01, O1/T1/K1.)

Three profiles, matching the ``instruments.market_hours_profile`` CHECK:

================  =============================================================
``us_equity``     Mon-Fri 09:30-16:00 New York. Shut on NYSE holidays, and
                  closes at 13:00 on a half day. Silver, oil and the five
                  stock/ETF perps.
``gold_24x5``     Shut from Fri 17:00 to Sun 18:00 New York (Assumption, spec
                  01: the PRD requires a weekend rule and gives no times).
``always``        No session. The fake feed and anything genuinely 24/7.
================  =============================================================

**Why New York and not UTC.** The sessions these perps track are the American
cash sessions, and those are defined in local wall-clock time: the NYSE opens at
09:30 Eastern whether that is 13:30 or 14:30 UTC. Computing in UTC would be
right for eight months a year, which is the worst kind of wrong — so this module
converts to ``America/New_York``, does its comparisons there, and converts back.
``packages/core-py/tests/test_market_hours.py`` covers both daylight-saving
changeovers for exactly that reason.

**Holidays are passed in, not read from the database.** ``market_status`` is a
pure function of (profile, instant, calendar). The calendar comes from the
``market_holidays`` table through :func:`load_calendar`, which is the only part
that needs a connection. That split is what lets the interesting cases — a
holiday, a half day, a Sunday evening — be tested without a database, and it is
why the risk engine can call this inside a transaction without a second query.

**Open is a window, closed is a reason.** When a market is shut the trader is
told why and when it opens, because "US market shut. Price can jump at Monday's
open." is a different warning from "today is a holiday". The reason is a closed
enum so the copy lives in the front end and is translatable.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Final
from zoneinfo import ZoneInfo

__all__ = [
    "EARLY_CLOSE",
    "EXCHANGE_TZ",
    "GOLD_WEEKEND_CLOSE",
    "GOLD_WEEKEND_OPEN",
    "REGULAR_CLOSE",
    "REGULAR_OPEN",
    "ClosedReason",
    "HolidayKind",
    "MarketHolidays",
    "MarketStatus",
    "calendar_from_rows",
    "market_status",
]

EXCHANGE_TZ: Final = ZoneInfo("America/New_York")
"""The clock the US sessions are defined in. Config: MARKET_HOURS_EXCHANGE_TZ."""

REGULAR_OPEN: Final = time(9, 30)
REGULAR_CLOSE: Final = time(16, 0)
EARLY_CLOSE: Final = time(13, 0)
"""NYSE half days close at 13:00 local. Spec 01."""

# (Assumption) Spec 01: "Gold: no new entries from Fri 17:00 to Sun 18:00 New
# York". The PRD requires a weekend rule and names no times; these are the ones
# the spec proposes, and they are config (GOLD_WEEKEND_*_LOCAL) so the owner can
# move them without a release.
GOLD_WEEKEND_CLOSE: Final = time(17, 0)
GOLD_WEEKEND_OPEN: Final = time(18, 0)

_FRIDAY: Final = 4
_SATURDAY: Final = 5
_SUNDAY: Final = 6

# A week is enough: the longest shut period either profile can produce is a
# Friday-afternoon close before a Monday holiday, which is under four days. The
# bound exists so a bad calendar makes the loop stop rather than spin.
_SEARCH_DAYS: Final = 10


class HolidayKind(StrEnum):
    """Matches the ``market_holidays.kind`` CHECK."""

    CLOSED = "closed"
    EARLY_CLOSE = "early_close"


class ClosedReason(StrEnum):
    """Why a market is shut. A closed set, so the wording lives in the UI."""

    WEEKEND = "weekend"
    HOLIDAY = "holiday"
    BEFORE_OPEN = "before_open"
    AFTER_CLOSE = "after_close"


@dataclass(frozen=True, slots=True)
class MarketHolidays:
    """The ``market_holidays`` rows for one market, ready to query.

    ``early_closes`` maps a date to its local closing time. A row of kind
    ``early_close`` must carry a time — the schema says so with
    ``market_holidays_early_close_has_a_time`` — so a missing one here is a
    programming error rather than a half day with unknown hours.
    """

    closed: frozenset[date] = frozenset()
    early_closes: Mapping[date, time] = field(default_factory=dict)

    def kind(self, day: date) -> HolidayKind | None:
        if day in self.closed:
            return HolidayKind.CLOSED
        if day in self.early_closes:
            return HolidayKind.EARLY_CLOSE
        return None

    def close_time(self, day: date) -> time:
        """When trading ends on ``day``: the half-day time, or the regular one."""
        return self.early_closes.get(day, REGULAR_CLOSE)


@dataclass(frozen=True, slots=True)
class MarketStatus:
    """The answer, with both edges of the current or next window.

    ``next_open_utc`` is populated when shut and ``next_close_utc`` when open,
    and both are UTC because that is what the rest of the system compares
    against. A caller showing one to the trader converts to IST at the edge.
    """

    open: bool
    reason: ClosedReason | None = None
    next_open_utc: datetime | None = None
    next_close_utc: datetime | None = None


def _require_aware(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ValueError(
            "at_utc must be timezone-aware; a naive datetime means guessing a "
            "timezone, and a wrong guess opens the market five hours early"
        )
    return moment


def _local(moment: datetime) -> datetime:
    return _require_aware(moment).astimezone(EXCHANGE_TZ)


def _at(day: date, clock: time) -> datetime:
    """A local wall-clock time on ``day``, as an aware New York datetime.

    Built with ``tzinfo=`` rather than ``localize``-style arithmetic so that a
    changeover day resolves the offset for that date, not for today.
    """
    return datetime.combine(day, clock, tzinfo=EXCHANGE_TZ)


# ---------------------------------------------------------------------------
# us_equity
# ---------------------------------------------------------------------------


def _is_us_trading_day(day: date, holidays: MarketHolidays) -> bool:
    return day.weekday() < _SATURDAY and holidays.kind(day) is not HolidayKind.CLOSED


def _next_us_open(after: datetime, holidays: MarketHolidays) -> datetime | None:
    """The next local 09:30 strictly at or after ``after``."""
    day = after.date()
    for _ in range(_SEARCH_DAYS):
        if _is_us_trading_day(day, holidays):
            opening = _at(day, REGULAR_OPEN)
            if opening >= after:
                return opening.astimezone(UTC)
        day += timedelta(days=1)
    return None


def _us_equity_status(now_local: datetime, holidays: MarketHolidays) -> MarketStatus:
    day = now_local.date()

    if day.weekday() >= _SATURDAY:
        return MarketStatus(
            open=False,
            reason=ClosedReason.WEEKEND,
            next_open_utc=_next_us_open(now_local, holidays),
        )

    if holidays.kind(day) is HolidayKind.CLOSED:
        return MarketStatus(
            open=False,
            reason=ClosedReason.HOLIDAY,
            next_open_utc=_next_us_open(now_local, holidays),
        )

    opening = _at(day, REGULAR_OPEN)
    # The half-day time when there is one, which is the whole point of storing
    # `close_time_local` rather than a boolean.
    closing = _at(day, holidays.close_time(day))

    if now_local < opening:
        return MarketStatus(
            open=False,
            reason=ClosedReason.BEFORE_OPEN,
            next_open_utc=opening.astimezone(UTC),
        )

    if now_local >= closing:
        # Strictly after this instant, so "now" on the closing bell does not
        # return the close that has just happened as the next open.
        return MarketStatus(
            open=False,
            reason=ClosedReason.AFTER_CLOSE,
            next_open_utc=_next_us_open(now_local + timedelta(seconds=1), holidays),
        )

    return MarketStatus(open=True, next_close_utc=closing.astimezone(UTC))


# ---------------------------------------------------------------------------
# gold_24x5
# ---------------------------------------------------------------------------


def _gold_weekend_open(after: datetime) -> datetime:
    """The next Sunday 18:00 local at or after ``after``."""
    day = after.date()
    for _ in range(_SEARCH_DAYS):
        if day.weekday() == _SUNDAY:
            opening = _at(day, GOLD_WEEKEND_OPEN)
            if opening >= after:
                return opening.astimezone(UTC)
        day += timedelta(days=1)
    raise AssertionError("a Sunday within ten days is guaranteed")


def _gold_weekend_close(at_or_after: datetime) -> datetime:
    """The next Friday 17:00 local at or after ``at_or_after``."""
    day = at_or_after.date()
    for _ in range(_SEARCH_DAYS):
        if day.weekday() == _FRIDAY:
            closing = _at(day, GOLD_WEEKEND_CLOSE)
            if closing >= at_or_after:
                return closing.astimezone(UTC)
        day += timedelta(days=1)
    raise AssertionError("a Friday within ten days is guaranteed")


def _gold_status(now_local: datetime) -> MarketStatus:
    weekday, clock = now_local.weekday(), now_local.timetz().replace(tzinfo=None)

    shut = (
        (weekday == _FRIDAY and clock >= GOLD_WEEKEND_CLOSE)
        or weekday == _SATURDAY
        or (weekday == _SUNDAY and clock < GOLD_WEEKEND_OPEN)
    )
    if shut:
        return MarketStatus(
            open=False,
            reason=ClosedReason.WEEKEND,
            next_open_utc=_gold_weekend_open(now_local),
        )

    return MarketStatus(open=True, next_close_utc=_gold_weekend_close(now_local))


# ---------------------------------------------------------------------------
# The entry point
# ---------------------------------------------------------------------------


def market_status(
    profile: str,
    at_utc: datetime,
    holidays: MarketHolidays | None = None,
) -> MarketStatus:
    """Is ``profile`` open at ``at_utc``, and when does it next open or close?

    ``holidays`` defaults to an empty calendar, which is right for ``always``
    and ``gold_24x5`` and **wrong for ``us_equity``** — without it every NYSE
    holiday reads as a normal trading day. Callers that mean ``us_equity`` pass
    the calendar; :func:`calendar_from_rows` builds it from ``market_holidays``.
    """
    holidays = holidays or MarketHolidays()
    now_local = _local(at_utc)

    if profile == "always":
        return MarketStatus(open=True)
    if profile == "us_equity":
        return _us_equity_status(now_local, holidays)
    if profile == "gold_24x5":
        return _gold_status(now_local)

    # Fail closed (rule 11). An unknown profile is a schema CHECK that let
    # something through, and the safe answer to "may he enter?" is no.
    raise ValueError(
        f"unknown market_hours_profile {profile!r}; expected one of us_equity, gold_24x5, always"
    )


def calendar_from_rows(rows: Iterable[tuple[date, str, time | None]]) -> MarketHolidays:
    """Build a :class:`MarketHolidays` from ``market_holidays`` rows.

    Takes ``(date, kind, close_time_local)`` tuples rather than a connection, so
    that the one place this module touches the database is a ``select`` the
    caller already has open — and so nothing here has to import SQLAlchemy.

    An ``early_close`` row with no time is refused. The schema already forbids
    it (``market_holidays_early_close_has_a_time``), so reaching here means the
    constraint was dropped, and silently treating the day as a full session
    would let an entry through ninety minutes after the bell.
    """
    closed: set[date] = set()
    early: dict[date, time] = {}

    for day, kind, close_time in rows:
        if kind == HolidayKind.CLOSED:
            closed.add(day)
        elif kind == HolidayKind.EARLY_CLOSE:
            if close_time is None:
                raise ValueError(
                    f"market_holidays row for {day} is an early_close with no "
                    "close_time_local; treating it as a full session would allow "
                    "entries after the bell"
                )
            early[day] = close_time
        else:
            raise ValueError(f"unknown market_holidays.kind {kind!r} for {day}")

    return MarketHolidays(closed=frozenset(closed), early_closes=early)
