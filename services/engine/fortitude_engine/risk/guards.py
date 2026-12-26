"""Revenge-trade guards (K2): a cooldown, and a stop-out count for the day.

Two defaults he can tighten and never loosen:

- after **any** stop-out, no new entries on that instrument for 30 minutes
- after a **second** stop-out in a day, no new entries from anything, manual
  included, until 05:30 IST

Neither ever touches an open position, its stop, its target or a close. That is
the whole shape of the rule: it stops him opening something new while he is
chasing a loss, and it never stands between him and the exit.

A **stop-out** is a stop order fill that realises a loss, including a gap fill,
and a forced close counts as two (spec, K2 Discuss 1 and 2: Claude's defaults).
STOP, target fills, manual closes and close-all do not count, and neither does a
stop that fills in profit.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, Literal

from fortitude_core.money import Paise
from fortitude_engine.risk.types import GuardState, Limits

__all__ = [
    "FORCED_CLOSE_COUNTS_AS",
    "Stopout",
    "classify_stopout",
    "cooldown_ends_at",
    "entries_blocked_by_guards",
    "is_cooling_off",
    "record_stopout",
]

FORCED_CLOSE_COUNTS_AS: Final = 2
"""A forced close is the worst version of being stopped out, so it counts twice."""


@dataclass(frozen=True, slots=True)
class Stopout:
    """What a fill was, for the purpose of the guards."""

    counts: int
    reason: str

    @property
    def is_stopout(self) -> bool:
        return self.counts > 0


def classify_stopout(
    *,
    role: Literal["entry", "stop", "target", "close", "protective_stop"],
    liquidity: Literal["maker", "taker", "forced"],
    realised_paise: Paise,
) -> Stopout:
    """Decide whether a fill is a stop-out, and for how much."""
    if liquidity == "forced":
        return Stopout(counts=FORCED_CLOSE_COUNTS_AS, reason="forced_close")
    if role not in ("stop", "protective_stop"):
        return Stopout(counts=0, reason=f"{role}_fill_is_not_a_stopout")
    if int(realised_paise) >= 0:
        # A stop hit at breakeven or in profit is not a stop-out (Discuss 1).
        return Stopout(counts=0, reason="stop_filled_without_a_loss")
    return Stopout(counts=1, reason="stop_filled_at_a_loss")


def cooldown_ends_at(guard: GuardState, limits: Limits) -> datetime | None:
    """When new entries on this instrument resume, or ``None`` if they never stopped."""
    if guard.last_stop_at is None:
        return None
    return guard.last_stop_at + timedelta(minutes=limits.cooldown_after_stop_min)


def is_cooling_off(guard: GuardState, limits: Limits, now: datetime) -> bool:
    """True right up to the second the cooldown ends, and false on it."""
    ends = cooldown_ends_at(guard, limits)
    return ends is not None and now < ends


def entries_blocked_by_guards(guard: GuardState, limits: Limits) -> bool:
    """The day-wide block: enough stop-outs today, nothing new from anything."""
    return guard.stopouts_today >= limits.max_stopouts_per_day


def record_stopout(guard: GuardState, *, at: datetime, stopout: Stopout) -> GuardState:
    """The new guard state after a fill. Counting is per fill, so a close-all
    that stops two positions out counts twice (spec's edge table)."""
    if not stopout.is_stopout:
        return guard
    return replace(
        guard,
        last_stop_at=at,
        stopouts_today=guard.stopouts_today + stopout.counts,
    )
