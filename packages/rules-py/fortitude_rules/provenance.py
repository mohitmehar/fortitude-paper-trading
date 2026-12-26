"""Did he say it? Code checks the model's claim against his own words.

The model labels each value it filled in. That label is a claim, not a fact, and
the read-back's whole point (CLAUDE.md rule 4) is that a value he did not give
is amber. So code reads his text for itself:

- A number counts as *stated* only if it appears in his words, as digits or as a
  number word ("two", "fifty").
- A window or a hold counts as stated only if his words carry a matching unit
  ("a day" is 24 hours, "a week" is 7 days, "3 days" is 72 hours).
- A stop counts as stated only if his words also *talk about a stop*. The number
  alone is not enough: "sell at 3% up" has a number and is not a stop. Rule 2
  makes this the one thing the parser may never infer silently.

Every check errs toward amber. If the model says "stated" and code cannot find
it, the value is shown amber and he confirms it. The reverse never happens: code
never hides an amber the model raised.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Final

__all__ = [
    "Words",
    "numbers_in",
    "says_stop",
    "says_target",
    "text_amounts",
    "windows_in_hours",
]

_WORDS: Final[dict[str, Decimal]] = {
    "zero": Decimal(0),
    "one": Decimal(1),
    "two": Decimal(2),
    "three": Decimal(3),
    "four": Decimal(4),
    "five": Decimal(5),
    "six": Decimal(6),
    "seven": Decimal(7),
    "eight": Decimal(8),
    "nine": Decimal(9),
    "ten": Decimal(10),
    "eleven": Decimal(11),
    "twelve": Decimal(12),
    "fifteen": Decimal(15),
    "twenty": Decimal(20),
    "thirty": Decimal(30),
    "forty": Decimal(40),
    "fifty": Decimal(50),
    "sixty": Decimal(60),
    "seventy": Decimal(70),
    "eighty": Decimal(80),
    "ninety": Decimal(90),
    "hundred": Decimal(100),
    "half": Decimal("0.5"),
}

_DIGITS = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{2,3})+|\d+)(\.\d+)?\s*(k\b)?", re.I)
_WORD = re.compile(r"\b(" + "|".join(_WORDS) + r")\b", re.I)

_UNIT_HOURS: Final[dict[str, int]] = {
    "hour": 1,
    "hr": 1,
    "day": 24,
    "week": 168,
    "fortnight": 336,
    "month": 720,
}
_UNIT = re.compile(
    r"(?:(\d+|" + "|".join(_WORDS) + r"|an?)\s*[- ]?\s*)?"
    r"(hours?|hrs?|days?|daily|weeks?|weekly|fortnights?|months?|monthly)\b",
    re.I,
)
_STOP = re.compile(
    r"\b(stop|stops|stoploss|stop-loss|sl|cut (?:my |the |it |losses|loss)|bail|"
    r"get out if|exit if (?:it|price)|protect)\b",
    re.I,
)
_TARGET = re.compile(
    r"\b(target|take profit|take profits|book profit|sell at|sell when it|sell if it|"
    r"exit at|close at|profit of|up \d|gains? of)\b",
    re.I,
)


def _to_decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def numbers_in(text: str) -> frozenset[Decimal]:
    """Every number his words contain, as digits or as number words."""
    found: set[Decimal] = set()
    for m in _DIGITS.finditer(text):
        whole = m.group(1).replace(",", "")
        value = _to_decimal(whole + (m.group(2) or ""))
        if value is None:
            continue
        found.add(value)
        if m.group(3):  # "1k"
            found.add(value * 1000)
    for m in _WORD.finditer(text):
        found.add(_WORDS[m.group(1).lower()])
    return frozenset(found)


def windows_in_hours(text: str) -> frozenset[int]:
    """Spans he named, in hours: "a day" is 24, "3 days" is 72, "a week" is 168."""
    found: set[int] = set()
    for m in _UNIT.finditer(text):
        unit = m.group(2).lower().rstrip("s")
        unit = {"daily": "day", "weekly": "week", "monthly": "month", "hr": "hour"}.get(unit, unit)
        if unit not in _UNIT_HOURS:
            continue
        count_raw = (m.group(1) or "1").lower()
        if count_raw in {"a", "an"}:
            count = Decimal(1)
        elif count_raw in _WORDS:
            count = _WORDS[count_raw]
        else:
            count = _to_decimal(count_raw) or Decimal(1)
        hours = count * _UNIT_HOURS[unit]
        if hours == hours.to_integral_value():
            found.add(int(hours))
    return frozenset(found)


def says_stop(text: str) -> bool:
    return bool(_STOP.search(text))


def says_target(text: str) -> bool:
    return bool(_TARGET.search(text))


def text_amounts(text: str) -> frozenset[Decimal]:
    """Alias kept for readability where the number is a rupee amount."""
    return numbers_in(text)


_DAY_WORDS: Final[dict[str, re.Pattern[str]]] = {
    day: re.compile(rf"\b({full}|{day})s?\b", re.I)
    for day, full in (
        ("mon", "monday"),
        ("tue", "tuesday"),
        ("wed", "wednesday"),
        ("thu", "thursday"),
        ("fri", "friday"),
        ("sat", "saturday"),
        ("sun", "sunday"),
    )
}
_ZONE_WORDS: Final[dict[str, re.Pattern[str]]] = {
    "Asia/Kolkata": re.compile(r"\b(ist|india|indian|kolkata|mumbai)\b", re.I),
    "UTC": re.compile(r"\b(utc|gmt)\b", re.I),
    "America/New_York": re.compile(
        r"\b(new york|ny|nyse|et|est|edt|eastern|us time|american time)\b", re.I
    ),
}


class Words:
    """His own typed words for one draft, pre-parsed once."""

    __slots__ = ("numbers", "raw", "stop_talk", "target_talk", "windows")

    def __init__(self, raw: str) -> None:
        self.raw = raw
        self.numbers = numbers_in(raw)
        self.windows = windows_in_hours(raw)
        self.stop_talk = says_stop(raw)
        self.target_talk = says_target(raw)

    def has_number(self, value: Decimal) -> bool:
        return abs(value).normalize() in {n.normalize() for n in self.numbers}

    def has_window(self, hours: int) -> bool:
        return hours in self.windows

    def has_days(self, days: int) -> bool:
        return days * 24 in self.windows or Decimal(days) in self.numbers

    def clock_stated(self, hhmm: str) -> bool:
        """Did he name this clock time? Hour and minute must both be in his words.

        "2pm" carries the 2 for 14:00; a minute of :00 needs no number of its own.
        """
        hour, minute = (int(x) for x in hhmm.split(":"))
        whole = {int(n) for n in self.numbers if n == n.to_integral_value()}
        hour_ok = hour in whole or (hour > 12 and hour - 12 in whole) or (hour == 0 and 12 in whole)
        return hour_ok and (minute == 0 or minute in whole)

    def zone_stated(self, tz: str) -> bool:
        """Did he name the clock this time is on (India time, UTC, New York time)?"""
        pattern = _ZONE_WORDS.get(tz)
        return bool(pattern and pattern.search(self.raw))

    def days_named(self, days: list[str]) -> bool:
        """Did he name every one of these weekdays (or say "weekdays" for Monday to Friday)?"""
        if set(days) == {"mon", "tue", "wed", "thu", "fri"} and re.search(
            r"\bweek-?days?\b", self.raw, re.I
        ):
            return True
        return all(_DAY_WORDS[d].search(self.raw) for d in days)

    def mentions(self, *needles: str) -> bool:
        low = self.raw.lower()
        return any(n in low for n in needles)
