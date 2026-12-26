"""What an open trade loses if its stop fills, and what the account loses if all do.

Home's money card ("If every stop hit") and each Positions row ("₹40 from your
stop") read these. They are the card's own arithmetic, never a second formula:

- :func:`loss_at_stop_paise` is :func:`fortitude_engine.contracts.
  stop_result_per_contract_usd` times the contracts held, converted once, the
  way :func:`fortitude_engine.risk.checks.size_the_trade` turns the same per-
  contract figure into the card's "most you can lose" - and ``size_the_trade``
  calls this function for it. A trade that filled exactly as its card said
  therefore shows exactly the card's figure, in either margin mode (ADR 0007:
  the stop and the rupees at risk do not depend on the mode).
- :func:`distance_to_stop_paise` is the rupee move from the mark to the stop on
  the contracts held: how much further the trade can go against him before
  the stop fills.
- :func:`at_risk_if_all_stops_hit_paise` adds the losses up the way check 7
  counts losses: a gain never offsets one.

Rounding points against the trade (R10): a loss rounds **up** to the rupee, a
gain locked in by a stop past the entry rounds **down** to the rupee, and the
distance to the stop rounds down (never further away than the truth).

No ``float`` lives here; ``scripts/check_no_float_money.py`` guards it.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Final

from fortitude_core.money import MONEY_CONTEXT, PAISE_PER_RUPEE, Paise, loss_paise_round_up
from fortitude_engine.contracts import InstrumentSpec, Side, stop_result_per_contract_usd

__all__ = [
    "at_risk_if_all_stops_hit_paise",
    "distance_to_stop_paise",
    "loss_at_stop_paise",
    "loss_from_per_contract_paise",
    "price_move_paise",
]

_HUNDRED: Final = Decimal(PAISE_PER_RUPEE)


def loss_from_per_contract_paise(
    per_contract_usd: Decimal, contracts: int, fx_rate: Decimal
) -> Paise:
    """``per contract x contracts x FX``, as paise rounded against the trade.

    A loss (positive) rounds up to the whole rupee, exactly as the card's "most
    you can lose" does; a gain (negative) rounds toward zero to the whole rupee,
    so a locked-in profit is never shown larger than it is.
    """
    total_usd = MONEY_CONTEXT.multiply(per_contract_usd, Decimal(contracts))
    rupees = MONEY_CONTEXT.multiply(total_usd, fx_rate)
    if rupees >= 0:
        return loss_paise_round_up(rupees)
    whole = rupees.to_integral_value(rounding=ROUND_CEILING)
    return Paise(int(whole) * PAISE_PER_RUPEE)


def loss_at_stop_paise(
    *,
    side: Side,
    contracts: int,
    entry: Decimal,
    stop: Decimal,
    spec: InstrumentSpec,
    hold_days: Decimal,
    funding_rate: Decimal,
    fx_rate: Decimal,
) -> Paise:
    """The rupees an open trade loses if its stop fills at its price. Positive is a loss.

    Both taker fees with their GST and the expected funding are in, as on the
    card. ``entry`` is the average fill, ``contracts`` what is actually held -
    so a partly-filled entry counts only what filled. Negative when the stop
    has been moved far enough past the entry to lock in a gain after costs.
    """
    if contracts < 0:
        raise ValueError(f"contracts cannot be negative, got {contracts}")
    per_contract = stop_result_per_contract_usd(
        entry=entry,
        stop=stop,
        side=side,
        spec=spec,
        hold_days=hold_days,
        funding_rate=funding_rate,
    )
    return loss_from_per_contract_paise(per_contract, contracts, fx_rate)


def price_move_paise(
    *,
    side: Side,
    contracts: int,
    entry: Decimal,
    mark: Decimal,
    contract_value: Decimal,
    fx_rate: Decimal,
) -> Paise:
    """Profit or loss on the price move alone, in paise, rounded down (floor).

    Floor always: a loss (negative) grows in size, a gain rounds down.
    """
    move = (mark - entry) if side == "long" else (entry - mark)
    paise = MONEY_CONTEXT.multiply(
        MONEY_CONTEXT.multiply(
            MONEY_CONTEXT.multiply(move, contract_value) * Decimal(contracts), fx_rate
        ),
        _HUNDRED,
    )
    return Paise(int(paise.to_integral_value(rounding=ROUND_FLOOR)))


def distance_to_stop_paise(
    *,
    side: Side,
    contracts: int,
    mark: Decimal,
    stop: Decimal,
    spec: InstrumentSpec,
    fx_rate: Decimal,
) -> Paise:
    """How many rupees the trade can still move against him before the stop fills.

    The price move from the mark to the stop on the contracts held, costs left
    out (they are in :func:`loss_at_stop_paise`). Rounded down, so the stop is
    never shown further away than it is. Negative when the mark is already
    through the stop (a gap the stop has not filled yet).
    """
    return price_move_paise(
        side=side,
        contracts=contracts,
        entry=stop,
        mark=mark,
        contract_value=spec.contract_value,
        fx_rate=fx_rate,
    )


def at_risk_if_all_stops_hit_paise(losses: Iterable[Paise | int | None]) -> Paise | None:
    """The account's loss if every open stop filled: the sum of the losses.

    A stop that locks in a gain adds nothing and takes nothing off, because
    check 7 never lets a gain offset a loss. One unknown loss (no stop price,
    no FX figure) makes the whole figure unknown: a total that quietly left a
    position out would be smaller than the truth.
    """
    total = 0
    for value in losses:
        if value is None:
            return None
        total += max(0, int(value))
    return Paise(total)
