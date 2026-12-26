"""Watching the "wrong if" condition. Code only; the model is not involved.

Three kinds, all checkable: a price cross on mark price, a time after the
event, and an event result entered by hand on the calendar. Checked on every
15-minute cycle. If it fires before approval the card is withdrawn; if it fires
after a fill, the runner builds a close proposal (stop and target stay).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from fortitude_agent.domain import CalendarEvent, PriceTick


def fired(
    invalidation: dict[str, str],
    *,
    mark: PriceTick | None,
    event: CalendarEvent | None,
    now: datetime,
) -> str | None:
    """A plain sentence if the condition has fired, else ``None``."""
    kind = invalidation.get("kind")
    if kind == "price_cross" and mark is not None:
        level = Decimal(invalidation["level"])
        if invalidation.get("direction") == "below" and mark.price < level:
            return f"price closed below {level}"
        if invalidation.get("direction") == "above" and mark.price > level:
            return f"price closed above {level}"
    elif kind == "time" and event is not None:
        due = event.ts + timedelta(minutes=int(invalidation["minutes_after_event"]))
        if now >= due:
            return "the time limit after the event has passed"
    elif kind == "event_result" and event is not None and event.result is not None:
        return (
            f"the result came in {event.result.replace('_', ' ')}"
            if (event.result == invalidation.get("result"))
            else None
        )
    return None


def fraction_left(invalidation: dict[str, str], mark: PriceTick, entry: Decimal) -> Decimal | None:
    """How much of the entry-to-level distance is left, 0 to 1. ``None`` if not a price level."""
    if invalidation.get("kind") != "price_cross":
        return None
    level = Decimal(invalidation["level"])
    total = abs(entry - level)
    if total == 0:
        return Decimal(0)
    left = abs(mark.price - level)
    return min(Decimal(1), left / total)
