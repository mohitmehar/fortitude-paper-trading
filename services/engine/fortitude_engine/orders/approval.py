"""Confirm-each, automatic, card expiry and re-pricing (K4).

How a card that passed its checks reaches the venue. Manual, chart and
simple-ticket cards need his slide. A strategy or agent card follows that
owner's mode, and in automatic mode a trade beyond a mandate guardrail becomes a
one-off confirm card naming the guardrail — while a hard limit blocks outright
(D2).

Three defaults from the spec's own Discuss boxes are built here:

1. "5 confirmed trades **or** 7 days of confirm-each" — the 7 days need at least
   one confirmed trade, because seven days of nothing proves nothing.
2. Automatic strategies run in quiet hours; only the sound is silenced.
3. An automatic card is never re-priced without him. It expires.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Literal

from fortitude_core.money import MONEY_CONTEXT
from fortitude_core.timeutil import to_ist
from fortitude_engine.risk.types import RiskDecision

__all__ = [
    "DAILY_TTL_MINUTES",
    "INTRADAY_TTL_MINUTES",
    "QUIET_END_IST_HOUR",
    "QUIET_START_IST_HOUR",
    "UNLOCK_CONFIRMED_TRADES",
    "UNLOCK_DAYS",
    "ApprovalRoute",
    "automatic_is_unlocked",
    "card_expires_at",
    "card_ttl",
    "is_quiet_hour",
    "route_for",
    "should_reprice",
]

#: K4: 10 minutes intraday, 60 for a daily strategy.
INTRADAY_TTL_MINUTES: Final = 10
DAILY_TTL_MINUTES: Final = 60

#: Quiet hours in the trader's clock. Cards make no sound and expire as missed.
QUIET_START_IST_HOUR: Final = 23
QUIET_END_IST_HOUR: Final = 7

UNLOCK_CONFIRMED_TRADES: Final = 5
UNLOCK_DAYS: Final = 7

#: D7: a manual confirm card expires after 10 minutes.
Resolution = Literal["intraday", "daily"]


@dataclass(frozen=True, slots=True)
class ApprovalRoute:
    """What happens to a card that has been checked."""

    kind: Literal["needs_slide", "straight_through", "one_off_confirm", "blocked"]
    guardrail: str | None = None
    reason: str | None = None

    @property
    def reaches_the_venue_now(self) -> bool:
        return self.kind == "straight_through"


def card_ttl(resolution: Resolution) -> timedelta:
    minutes = INTRADAY_TTL_MINUTES if resolution == "intraday" else DAILY_TTL_MINUTES
    return timedelta(minutes=minutes)


def card_expires_at(built_at: datetime, resolution: Resolution) -> datetime:
    return built_at + card_ttl(resolution)


def should_reprice(*, price_now: Decimal, price_at_build: Decimal, stop_distance: Decimal) -> bool:
    """True once the price has moved more than half the stop distance.

    Half, not all: a card whose price has moved most of the way to the stop is
    a different trade, and the rupee figure he agreed to no longer describes it.
    """
    if stop_distance <= 0:
        return False
    moved = abs(price_now - price_at_build)
    half = MONEY_CONTEXT.divide(stop_distance, Decimal(2))
    return moved > half


def is_quiet_hour(moment: datetime) -> bool:
    """23:00 to 07:00 IST. Cards are silent and expire as missed."""
    hour = to_ist(moment).hour
    return hour >= QUIET_START_IST_HOUR or hour < QUIET_END_IST_HOUR


def automatic_is_unlocked(
    *, confirmed_trades: int, days_in_confirm_each: int, breaches: int
) -> bool:
    """Per owner: 5 confirmed trades, or 7 clean days with at least one trade."""
    if breaches:
        return False
    if confirmed_trades >= UNLOCK_CONFIRMED_TRADES:
        return True
    return days_in_confirm_each >= UNLOCK_DAYS and confirmed_trades >= 1


def route_for(
    decision: RiskDecision,
    *,
    mode: Literal["confirm_each", "automatic"],
    source_needs_slide: bool = False,
) -> ApprovalRoute:
    """Decide the route for one checked card.

    ``source_needs_slide`` is true for anything he started himself — the simple
    ticket, the chart, a manual card — because those always carry his slide
    whatever the owner's mode says.
    """
    if not decision.passed and not decision.approvable:
        return ApprovalRoute(
            kind="blocked",
            reason=decision.codes[0] if decision.codes else "BLOCKED",
        )

    if not decision.passed and decision.approvable:
        guardrail = next(
            (result.reason_code for result in decision.blocking if result.reason_code),
            None,
        )
        return ApprovalRoute(kind="one_off_confirm", guardrail=guardrail)

    if source_needs_slide or mode == "confirm_each":
        return ApprovalRoute(kind="needs_slide")

    return ApprovalRoute(kind="straight_through")
