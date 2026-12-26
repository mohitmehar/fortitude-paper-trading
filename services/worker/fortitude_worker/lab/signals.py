"""What a strategy decides when a bar closes: the one copy of that logic (L3, ADR 0015).

The backtest and a switched-on run both ask :class:`Decider`, so a paper run
fires where the backtest says it would. It reads bars up to ``i`` and nothing
later, it holds one small piece of state (the re-entry latch), and it knows
nothing about orders, money or the database.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from fortitude_worker.lab.rules import Case, Evaluator

__all__ = ["Decider", "Decision", "ExitReason", "Held"]

ExitReason = Literal["signal", "time"]

_HOUR = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class Held:
    """The trade that is open when a bar closes."""

    case: Case
    entry_ts: datetime
    #: Bars closed since the entry, the entry's own bar included.
    bars: int


@dataclass(frozen=True, slots=True)
class Decision:
    """At most one of the two is set: a trade is either looked for or looked after."""

    entry: Case | None = None
    exit: ExitReason | None = None


def _hold_over(case: Case, held_bars: int, held_for: timedelta, *, intraday: bool) -> bool:
    """Has the case's time exit come due? Days count bars on daily data (as they always did)
    and elapsed time on intraday data; hours always count elapsed time."""
    if case.time_exit_hours is not None:
        return held_for >= case.time_exit_hours * _HOUR
    if case.time_exit_days is None:
        return False
    if intraday:
        return held_for >= case.time_exit_days * 24 * _HOUR
    return held_bars >= case.time_exit_days


class Decider:
    """Walks closed bars in order. Call :meth:`decide` once for each, never backwards.

    ``armed`` is the re-entry latch: a case that has fired is not armed again
    until its entry condition has turned false. A backtest starts with every case
    armed; a run that carries on passes in what it stored.
    """

    def __init__(self, evaluator: Evaluator, armed: Mapping[str, bool] | None = None) -> None:
        self.evaluator = evaluator
        stored = armed or {}
        self.armed: dict[str, bool] = {c.id: stored.get(c.id, True) for c in evaluator.cases}

    def arm_from(self, i: int) -> None:
        """Start fresh after bar ``i``: a condition already true there is not a new signal."""
        for case in self.evaluator.cases:
            self.armed[case.id] = not self.evaluator.all_of(case.entry, i)

    def exit_due(self, i: int, held: Held) -> ExitReason | None:
        """Does the strategy's own exit rule end this trade at the close of bar ``i``?"""
        ev, case = self.evaluator, held.case
        if case.signal_exit and ev.all_of(case.signal_exit, i):
            return "signal"
        if _hold_over(case, held.bars, ev.ends[i] - held.entry_ts, intraday=ev.intraday):
            return "time"
        return None

    def decide(self, i: int, held: Held | None) -> Decision:
        """The decision at the close of bar ``i``. It is acted on at the next bar's open."""
        ev = self.evaluator
        fired: Case | None = None
        for case in ev.cases:
            now = ev.all_of(case.entry, i)
            if not now:
                self.armed[case.id] = True
            elif held is not None:
                self.armed[case.id] = False  # true while another trade is open: not a new signal
            elif self.armed[case.id] and fired is None:
                fired = case

        if held is not None:
            return Decision(exit=self.exit_due(i, held))
        if fired is not None:
            self.armed[fired.id] = False
        return Decision(entry=fired)
