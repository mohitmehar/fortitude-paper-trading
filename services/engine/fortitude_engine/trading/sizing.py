"""Option A trade sizing: the stop from sign-up, placed by the position he chose.

The rupees he loses at the stop are fixed: his per-trade limit, set at sign-up
and changed only in Limits. He chooses capital and leverage, one of them on a
slider and the other held at a default. Their product is the position, and
the stop goes where losing those rupees on that position puts it::

    stop distance = rupees at the stop / (capital x leverage)

So a bigger position, from either more capital or more leverage, puts the
stop closer, and a closer stop is hit more often. The target is a multiple of
the stop distance (1.5x, 2x or 3x) on the other side of the entry.

These are only the prices. The card builder still sizes the contracts from
the rupees and the stop (rounding down, fees and funding included), so the
most he can lose never exceeds his limit, and every check runs as before.
The prices are rounded so that rounding can only make the trade smaller:
the stop a tick further away, the target a tick nearer.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fortitude_engine.contracts import round_to_tick

Side = Literal["long", "short"]

#: The targets the ticket offers, as multiples of the stop distance.
TARGET_MULTIPLES: tuple[Decimal, ...] = (Decimal("1.5"), Decimal(2), Decimal(3))

_PCT_PLACES = Decimal("0.0001")


def stop_for_position(
    *,
    entry: Decimal,
    side: Side,
    risk_paise: int,
    position_paise: int,
    tick: Decimal,
) -> Decimal | None:
    """Where the stop goes so the rupees at risk are lost on this position.

    None when there is no such price: nothing at risk, no position, or a buy
    whose stop would be at or below zero.
    """
    if risk_paise <= 0 or position_paise <= 0 or entry <= 0:
        return None
    distance = entry * Decimal(risk_paise) / Decimal(position_paise)
    raw = entry - distance if side == "long" else entry + distance
    if raw <= 0:
        return None
    # round_to_tick rounds a long down and a short up: for a stop, that is
    # away from the entry, so the position can only come out smaller.
    stop = round_to_tick(raw, tick=tick, side=side)
    return stop if stop > 0 else None


def target_from_multiple(
    *,
    entry: Decimal,
    stop: Decimal,
    side: Side,
    multiple: Decimal,
    tick: Decimal,
) -> Decimal:
    """The target ``multiple`` stop distances on the winning side of the entry.

    Rounded toward the entry (a buy's target down, a sell's up), so what it
    says he could make is never more than the distance he chose.
    """
    distance = abs(entry - stop) * multiple
    raw = entry + distance if side == "long" else entry - distance
    return round_to_tick(raw, tick=tick, side=side)


def distance_pct(entry: Decimal, price: Decimal) -> Decimal:
    """How far a price is from the entry, in percent, to four places."""
    return (abs(price - entry) / entry * 100).quantize(_PCT_PLACES, rounding=ROUND_HALF_UP)
