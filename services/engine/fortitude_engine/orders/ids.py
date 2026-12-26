"""Fortitude order IDs: ``FT-MMDD-NNNN``, minted **before** anything is sent.

The id exists before the order does, which is what makes two things true:

- a **retry** reuses it, so the venue sees the same ``client_order_id`` and
  never creates a second order
- a **restart** can ask the venue "what happened to FT-1124-0047?" instead of
  guessing, which is the whole of O4's recovery

Children hang off the entry's id: ``-S`` for the stop, ``-T`` for the target,
``-C`` for a close. A reader can tell at a glance which order protects which
(Assumption, spec's own default).

The counter is global per day and resets at 00:00 IST, so the date in the id is
the calendar date he would say out loud (spec, O2 Discuss 1: Claude's default).
That is **not** the trading day, which starts at 00:00 UTC — the two differ by
five and a half hours and this one is deliberately the human-facing one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Final, Literal, Protocol

from fortitude_core.timeutil import to_ist

__all__ = [
    "ID_PATTERN",
    "InMemorySequencer",
    "OrderIdRole",
    "Sequencer",
    "child_id",
    "id_day",
    "mint",
    "parse",
]

OrderIdRole = Literal["entry", "stop", "target", "close", "protective_stop"]

_SUFFIX: Final[dict[str, str]] = {
    "entry": "",
    "stop": "-S",
    "protective_stop": "-S",
    "target": "-T",
    "close": "-C",
}

ID_PATTERN: Final = re.compile(r"^FT-(\d{2})(\d{2})-(\d{4})(-[STC])?$")

_MAX_COUNTER: Final = 9_999


def id_day(moment: datetime) -> date:
    """The calendar date the id carries: the IST date, not the trading day."""
    return to_ist(moment).date()


def mint(moment: datetime, counter: int, *, role: OrderIdRole = "entry") -> str:
    """``FT-1124-0047``, with the role's suffix."""
    if not 1 <= counter <= _MAX_COUNTER:
        raise ValueError(
            f"the daily counter is 1..{_MAX_COUNTER}, got {counter}; past that the "
            "id format itself has to change, which is a decision not a wrap-around"
        )
    day = id_day(moment)
    return f"FT-{day.month:02d}{day.day:02d}-{counter:04d}{_SUFFIX[role]}"


def child_id(entry_client_order_id: str, role: OrderIdRole) -> str:
    """The stop's, target's or close's id for a given entry."""
    match = ID_PATTERN.match(entry_client_order_id)
    if match is None:
        raise ValueError(f"not a Fortitude order id: {entry_client_order_id!r}")
    if match.group(4):
        raise ValueError(f"{entry_client_order_id!r} is already a child id; a stop has no stop")
    return f"{entry_client_order_id}{_SUFFIX[role]}"


def parse(client_order_id: str) -> tuple[int, int, int, str | None]:
    """``(month, day, counter, suffix)``, for a log line or a reconcile."""
    match = ID_PATTERN.match(client_order_id)
    if match is None:
        raise ValueError(f"not a Fortitude order id: {client_order_id!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4)


class Sequencer(Protocol):
    """Where the next counter comes from.

    In production this is backed by the ``orders`` table: the engine takes the
    highest counter for today and adds one, and relies on
    ``orders.client_order_id`` being unique to turn a race into a retry rather
    than a duplicate. There is no sequence to migrate, because Module 2 may not
    write migrations.
    """

    def next_counter(self, day: date) -> int: ...


@dataclass
class InMemorySequencer:
    """One process, one counter per day. Used by tests and the replay harness."""

    counters: dict[date, int] = field(default_factory=dict)

    def next_counter(self, day: date) -> int:
        nxt = self.counters.get(day, 0) + 1
        self.counters[day] = nxt
        return nxt
