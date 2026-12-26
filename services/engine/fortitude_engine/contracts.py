"""Contract maths: notional, margin, fees, GST, funding, liquidation and sizing.

Every figure a trader acts on is computed here, from a price in dollars and a
contract specification the venue published, and converted to rupees exactly
once. R10 holds throughout: USD prices and rates are ``Decimal``, rupees are
integer paise, sizes round **down** and losses round **up**.

Two conversions point in opposite directions on purpose and both point against
the trade:

- :func:`size_from_risk` floors, so a position is never larger than the rupees
  he agreed to lose.
- :func:`loss_paise_round_up` (``fortitude_core.money``) ceilings, so "most you
  can lose" is never smaller than the truth.

The liquidation formula is the spec's (Paper venue 3) and is marked
``confirm=True`` in :mod:`fortitude_engine.paper.behaviour`: it has not been
checked against a recorded forced close.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Final, Literal
from uuid import UUID

from fortitude_core.money import MONEY_CONTEXT, PAISE_PER_RUPEE, Paise

__all__ = [
    "CROSS_RESERVE_BPS",
    "DEFAULT_MARGIN_MODE",
    "GST_ON_FEES_BPS",
    "HOURS_IN_A_DAY",
    "InstrumentSpec",
    "MarginMode",
    "Side",
    "backing_ratio",
    "cross_backing_paise",
    "fee_usd",
    "funding_per_day_usd",
    "gst_usd",
    "initial_margin_usd",
    "liquidation_price",
    "loss_per_contract_usd",
    "notional_usd",
    "round_to_tick",
    "size_from_risk",
    "stop_result_per_contract_usd",
    "usd_to_paise",
]

Side = Literal["long", "short"]

MarginMode = Literal["isolated", "cross"]
"""What stands behind a position when it loses.

``isolated``: only the margin allocated to that position. ``cross``: the
account's free balance. The stop, the rupees at risk and the odds of being
stopped do not depend on it; only where the forced close sits does.
"""

DEFAULT_MARGIN_MODE: Final[MarginMode] = "isolated"

CROSS_RESERVE_BPS: Final = 2000
"""Assumption (margin-mode task; mirrors ``RISK_CROSS_RESERVE_BPS`` in config).

D2's "20% spare" means 20% of equity stays free after an order's margin. In
cross there is no per-position allocation for that spare to be spare *of*, so
the reserve is walled off instead: a cross position's forced close is computed
as if the reserve were not there, which makes the spare real in both modes.
Config can raise it, never lower it below D2's 20%.
"""

GST_ON_FEES_BPS: Final = 1800
"""18% of the exchange fee, as a service (spec: Paper venue 2)."""

HOURS_IN_A_DAY: Final = 24

_ZERO: Final = Decimal(0)
_ONE: Final = Decimal(1)
_BPS_DENOMINATOR: Final = Decimal(10_000)
_PAISE: Final = Decimal(PAISE_PER_RUPEE)


def _require_decimal(value: Decimal, what: str) -> None:
    if not isinstance(value, Decimal):
        raise TypeError(f"{what} must be a Decimal, not {type(value).__name__}; floats lose paise")
    if not value.is_finite():
        raise ValueError(f"{what} must be finite, got {value}")


@dataclass(frozen=True, slots=True)
class InstrumentSpec:
    """One row of ``instruments``, as the engine needs it.

    No figure here is hard-coded anywhere in the engine: Module 1 syncs them
    from the venue's product data and this carries them through.

    ``maintenance_margin_fraction`` is the column of that name added by
    migration 0019, named for the field it comes from so the units cannot drift
    apart: it is a **fraction of notional**, not a percentage, and 0019 has a
    ``CHECK (<= 1)``. :mod:`fortitude_engine.instruments` is the only thing that
    builds one of these from a row, and it refuses a null rather than
    substituting a default — see RECONCILE item 3.
    """

    instrument_id: UUID
    symbol: str
    display_name: str
    contract_value: Decimal
    tick_size: Decimal
    min_size_contracts: int
    maker_fee_rate: Decimal
    taker_fee_rate: Decimal
    max_leverage_venue: Decimal
    maintenance_margin_fraction: Decimal
    funding_interval_hours: int
    market_hours_profile: Literal["us_equity", "gold_24x5", "always"]
    listed: bool
    #: The venue's unit for one contract's price ("SLVON"). Internal: a screen names
    #: the unit with the catalogue's plain word (`BetaInstrument.unit`).
    contract_unit: str = ""

    def fee_rate(self, liquidity: Literal["maker", "taker"]) -> Decimal:
        return self.maker_fee_rate if liquidity == "maker" else self.taker_fee_rate


# There is deliberately no DEFAULT_MAINTENANCE_MARGIN_RATE here any more. It
# was 0.5% (Assumption) while `instruments` had no column for the figure; 0019
# added `maintenance_margin_fraction` and `fortitude_engine.instruments` reads
# it. A default would be a wrong liquidation price on seven of the eight
# instruments and nothing on screen to say so.


def notional_usd(*, price: Decimal, contract_value: Decimal, contracts: int) -> Decimal:
    """``price x contract value x contracts`` (spec: Paper venue 2)."""
    _require_decimal(price, "price")
    _require_decimal(contract_value, "contract_value")
    if contracts < 0:
        raise ValueError(f"contracts cannot be negative, got {contracts}")
    return MONEY_CONTEXT.multiply(price, contract_value) * Decimal(contracts)


def initial_margin_usd(*, notional: Decimal, leverage: Decimal) -> Decimal:
    """``notional / leverage``. Isolated margin, per position (Assumption)."""
    _require_decimal(notional, "notional")
    _require_decimal(leverage, "leverage")
    if leverage <= 0:
        raise ValueError(f"leverage must be positive, got {leverage}")
    return MONEY_CONTEXT.divide(notional, leverage)


def fee_usd(*, notional: Decimal, rate: Decimal) -> Decimal:
    """``notional x rate``. The rate is the instrument's maker or taker figure."""
    _require_decimal(notional, "notional")
    _require_decimal(rate, "rate")
    return MONEY_CONTEXT.multiply(notional, rate)


def gst_usd(fee: Decimal) -> Decimal:
    """18% of the fee. A maker rebate is a negative fee and carries no GST."""
    _require_decimal(fee, "fee")
    if fee <= 0:
        return _ZERO
    return MONEY_CONTEXT.multiply(fee, Decimal(GST_ON_FEES_BPS)) / _BPS_DENOMINATOR


def usd_to_paise(amount_usd: Decimal, *, fx_rate: Decimal) -> Paise:
    """Dollars to paise at one frozen FX figure, rounded half-up.

    The rate is stored on every fill, so a figure can always be recomputed from
    the row rather than from today's rate.
    """
    _require_decimal(amount_usd, "amount_usd")
    _require_decimal(fx_rate, "fx_rate")
    if fx_rate <= 0:
        raise ValueError(f"fx_rate must be positive, got {fx_rate}")
    paise = MONEY_CONTEXT.multiply(amount_usd, fx_rate) * _PAISE
    return Paise(int(paise.to_integral_value(rounding=ROUND_HALF_UP)))


def backing_ratio(*, backing_usd: Decimal, notional: Decimal) -> Decimal:
    """``backing / notional``: how much money stands behind each dollar of position."""
    _require_decimal(backing_usd, "backing_usd")
    _require_decimal(notional, "notional")
    if notional <= 0:
        raise ValueError(f"notional must be positive, got {notional}")
    return MONEY_CONTEXT.divide(backing_usd, notional)


def cross_backing_paise(
    *,
    equity_paise: Paise,
    other_margin_paise: Paise,
    own_margin_paise: Paise,
    reserve_bps: int = CROSS_RESERVE_BPS,
) -> Paise:
    """What backs a cross position: the free balance, less the walled-off reserve.

    ``equity - margin held by everything else - reserve``, never below the
    position's own margin, so cross is never nearer than isolated. The engine
    (at card build and pre_send) and the paper venue (at each liquidation test)
    both call this one function, so the card's forced-close price and the
    venue's cannot drift apart. Rounds down: less backing is a nearer forced
    close, which is the side to be wrong on.
    """
    reserve = -(-int(equity_paise) * reserve_bps // 10_000)  # rounds up: a bigger wall
    free = int(equity_paise) - int(other_margin_paise) - reserve
    return Paise(max(free, int(own_margin_paise)))


def liquidation_price(
    *,
    entry: Decimal,
    leverage: Decimal,
    maintenance_margin_fraction: Decimal,
    side: Side,
    backing_to_notional: Decimal | None = None,
) -> Decimal:
    """Long: ``E x (1 - b + mmr)``. Short: ``E x (1 + b - mmr)``.

    ``b`` is ``backing / notional``, the one quantity the two margin modes
    differ in. Isolated is the case where the backing is the position's own
    margin, ``notional / leverage``, so ``b = 1 / leverage`` and this is the
    formula as it was before margin modes. That is what ``backing_to_notional
    is None`` means, and it follows the identical arithmetic path, so no
    isolated number moves. Cross passes the account's backing ratio.

    The spec marks the formula to confirm against recorded data; the paper
    venue's fidelity report lists it as unconfirmed.
    """
    _require_decimal(entry, "entry")
    _require_decimal(leverage, "leverage")
    _require_decimal(maintenance_margin_fraction, "maintenance_margin_fraction")
    if leverage <= 0:
        raise ValueError(f"leverage must be positive, got {leverage}")

    if backing_to_notional is None:
        reciprocal = MONEY_CONTEXT.divide(_ONE, leverage)
    else:
        _require_decimal(backing_to_notional, "backing_to_notional")
        if backing_to_notional <= 0:
            raise ValueError(f"backing_to_notional must be positive, got {backing_to_notional}")
        reciprocal = backing_to_notional
    if side == "long":
        factor = _ONE - reciprocal + maintenance_margin_fraction
        if backing_to_notional is not None and factor < 0:
            factor = _ZERO  # backing exceeds the position: the price cannot go below zero
    else:
        factor = _ONE + reciprocal - maintenance_margin_fraction
    return MONEY_CONTEXT.multiply(entry, factor)


def round_to_tick(price: Decimal, *, tick: Decimal, side: Side) -> Decimal:
    """Round a price to a whole tick, **towards the book**.

    A buy rounds down and a sell rounds up, so rounding never moves the order
    further into the market than the price it was derived from.
    """
    _require_decimal(price, "price")
    _require_decimal(tick, "tick")
    if tick <= 0:
        raise ValueError(f"tick must be positive, got {tick}")
    ticks = MONEY_CONTEXT.divide(price, tick)
    rounding = ROUND_DOWN if side == "long" else ROUND_CEILING
    whole_ticks = ticks.to_integral_value(rounding=rounding)
    return MONEY_CONTEXT.multiply(whole_ticks, tick)


def is_on_tick(price: Decimal, *, tick: Decimal) -> bool:
    """Whether a price is already a whole multiple of the tick size."""
    _require_decimal(price, "price")
    _require_decimal(tick, "tick")
    if tick <= 0:
        raise ValueError(f"tick must be positive, got {tick}")
    remainder = MONEY_CONTEXT.divide(price, tick)
    return remainder == remainder.to_integral_value()


def funding_per_day_usd(*, notional: Decimal, rate: Decimal, interval_hours: int) -> Decimal:
    """``rate x (24 / interval) x notional`` — the card's "costs to hold" figure."""
    _require_decimal(notional, "notional")
    _require_decimal(rate, "rate")
    if interval_hours <= 0:
        raise ValueError(f"interval_hours must be positive, got {interval_hours}")
    per_day = MONEY_CONTEXT.divide(Decimal(HOURS_IN_A_DAY), Decimal(interval_hours))
    return MONEY_CONTEXT.multiply(notional, rate) * per_day


def loss_per_contract_usd(
    *,
    entry: Decimal,
    stop: Decimal,
    spec: InstrumentSpec,
    hold_days: Decimal,
    funding_rate: Decimal,
) -> Decimal:
    """What one contract really loses if the stop fills — fees, GST and funding in.

    This is the number PRD test 1 measures the card against, so it carries the
    exit as well as the entry: a trader stopped out has paid two taker fees,
    GST on both, and funding for however long he held.

    A card's stop is always on the losing side, so this is
    :func:`stop_result_per_contract_usd` for the side the stop implies: one
    formula, which an open position's "loss at stop" uses too.
    """
    _require_decimal(entry, "entry")
    _require_decimal(stop, "stop")
    _require_decimal(hold_days, "hold_days")
    _require_decimal(funding_rate, "funding_rate")
    if entry == stop:
        raise ValueError("a stop on the entry has no distance; the trade cannot be sized")
    side: Side = "long" if stop < entry else "short"
    return stop_result_per_contract_usd(
        entry=entry,
        stop=stop,
        side=side,
        spec=spec,
        hold_days=hold_days,
        funding_rate=funding_rate,
    )


def stop_result_per_contract_usd(
    *,
    entry: Decimal,
    stop: Decimal,
    side: Side,
    spec: InstrumentSpec,
    hold_days: Decimal,
    funding_rate: Decimal,
) -> Decimal:
    """What one contract loses if the stop fills, **signed**: positive is a loss.

    The price move from entry to stop, plus both taker fees, GST on them, and
    funding for ``hold_days`` at the rate's size whichever way it points (a
    cost is never assumed to be income). A stop moved past the entry books a
    gain on the move, so the figure can be negative; the costs are still paid.
    """
    _require_decimal(entry, "entry")
    _require_decimal(stop, "stop")
    _require_decimal(hold_days, "hold_days")
    _require_decimal(funding_rate, "funding_rate")
    if hold_days < 0:
        raise ValueError(f"hold_days cannot be negative, got {hold_days}")

    move = (entry - stop) if side == "long" else (stop - entry)
    price_loss = MONEY_CONTEXT.multiply(move, spec.contract_value)

    entry_notional = notional_usd(price=entry, contract_value=spec.contract_value, contracts=1)
    exit_notional = notional_usd(price=stop, contract_value=spec.contract_value, contracts=1)

    # Both legs are taker: the entry is a marketable limit and a stop-market
    # exit always takes. Assuming maker anywhere here would understate the loss.
    fees = fee_usd(notional=entry_notional, rate=spec.taker_fee_rate) + fee_usd(
        notional=exit_notional, rate=spec.taker_fee_rate
    )
    gst = gst_usd(fees)

    funding = (
        funding_per_day_usd(
            notional=entry_notional,
            rate=abs(funding_rate),
            interval_hours=spec.funding_interval_hours,
        )
        * hold_days
    )

    return price_loss + fees + gst + funding


def size_from_risk(max_loss_paise: Paise, *, loss_per_contract_paise: Paise) -> int:
    """``floor(max loss / loss per contract)``. Zero means below one contract."""
    if int(loss_per_contract_paise) <= 0:
        raise ValueError(
            f"loss per contract must be positive, got {loss_per_contract_paise}; "
            "a trade with no loss at the stop cannot be sized"
        )
    if int(max_loss_paise) <= 0:
        return 0
    return int(max_loss_paise) // int(loss_per_contract_paise)
