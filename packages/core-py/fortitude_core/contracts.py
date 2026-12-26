"""Rupee contract maths: "I'll lose Rs 500" into whole contracts. (Spec 01, K1.)

This is the module rule 1 rests on. The trader says a rupee figure; the venue
quotes dollars, contracts and leverage. Everything in between happens here,
once, in exact decimal — and the number that comes out is the number on the
card he taps.

The formula is spec 01's, unchanged:

.. code-block:: text

    loss per contract (Rs) =
        ( |E - S| · CV  +  (E + S) · CV · f_taker · (1 + GST) ) · FX
        +  F_day · H

    contracts = floor( max loss (Rs) / loss per contract (Rs) )

``E`` entry, ``S`` stop, ``CV`` contract value, ``f_taker`` the taker fee rate,
``FX`` rupees per dollar, ``F_day`` funding per contract per day **in rupees**,
``H`` days held (1 intraday).

Three things about that formula are easy to get wrong and are the reason this
module exists rather than the calculation being inlined somewhere:

**Both fees are counted, before the position is even open.** ``(E + S)`` is the
entry notional plus the exit notional: a stopped-out trade pays a taker fee
going in and another coming out, and GST on both. A sizing that counted one fee
would let him take a position whose real loss at the stop is above the limit he
agreed to.

**The two roundings point opposite ways.** Contracts round **down**, so the
position is never larger than the risk he accepted. "Most you can lose" rounds
**up** to the whole rupee, so the figure he agreed to is never smaller than the
truth. Both round against the trade; getting either backwards is a bug that only
ever shows up as money. ``fortitude_core.money`` owns both directions.

**Funding is not a detail.** On anything held beyond a few hours it is usually
larger than the fees, so it is inside the per-contract loss rather than a
footnote — which means a position held for days is sized smaller, as it should
be.

No float anywhere; ``scripts/check_no_float_money.py`` guards this file by name.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum
from typing import Final

from fortitude_core.money import (
    MONEY_CONTEXT,
    Paise,
    cost_paise_round_up,
    loss_paise_round_up,
    paise_to_rupees,
    size_round_down,
)

__all__ = [
    "GST_ON_FEES_BPS_DEFAULT",
    "ContractSpec",
    "Side",
    "Sizing",
    "SizingRefusal",
    "size_for_loss",
]

GST_ON_FEES_BPS_DEFAULT: Final = 1_800
"""18% GST on fees. The config default (``GST_ON_FEES_BPS``), not a literal.

Named here so a caller that has no settings object — a golden test, a notebook —
uses the same number the engine does, instead of inventing one.
"""

_BPS: Final = Decimal(10_000)
_HOURS_PER_DAY: Final = Decimal(24)


class Side(StrEnum):
    """Matches the ``orders.side`` CHECK."""

    LONG = "long"
    SHORT = "short"


class SizingRefusal(StrEnum):
    """Why no position could be sized. A closed set; the copy lives in the UI.

    Each of these is a refusal rather than a smaller position, because the
    alternative in every case is a number the trader would reasonably act on
    and that we cannot stand behind.
    """

    BELOW_MIN_SIZE = "below_min_size"
    """The rupee figure buys fewer than the venue's minimum. Spec 01's edge state:
    "Too small; raise the amount"."""

    STOP_ON_THE_WRONG_SIDE = "stop_on_the_wrong_side"
    """A long's stop is above its entry, or a short's below. Not a small loss —
    a guaranteed one, and a loss-per-contract with the wrong sign."""

    STOP_EQUALS_ENTRY = "stop_equals_entry"
    """Zero stop distance. The division would be by something approaching zero,
    so the size would be enormous and the "most you can lose" meaningless."""

    ABOVE_LEVERAGE_CEILING = "above_leverage_ceiling"
    """Rule 2: leverage never exceeds 5x. Refused here as well as in the risk
    engine, because a card is built before the risk engine sees it."""


@dataclass(frozen=True, slots=True)
class ContractSpec:
    """What sizing needs to know about one instrument.

    Built from a ``ProductSpec`` plus the current funding rate, which is why
    this is a separate type: the venue's product payload is a fact about the
    venue, and this is the subset the money path reads. Keeping them apart means
    a venue field rename does not reach this module.
    """

    symbol: str
    contract_value: Decimal
    """How much of the underlying one contract is. The whole dollar/contract bridge."""

    tick_size: Decimal
    min_size_contracts: int
    taker_fee_rate: Decimal
    maker_fee_rate: Decimal
    max_leverage: Decimal
    """The *effective* ceiling: min(venue cap, rule 2's 5x). Set by the catalogue."""

    funding_rate: Decimal = Decimal(0)
    """The rate for one funding interval, as a fraction of notional.

    Zero is a legal value and means "no funding cost assumed", which is what a
    golden test wants. It is not a safe *default* in production, which is why
    the catalogue sets it from ``funding_rates`` rather than letting it fall
    through.
    """

    funding_interval_hours: int = 8

    initial_margin_fraction: Decimal | None = None
    maintenance_margin_fraction: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Sizing:
    """The answer, with every component the card shows.

    Components rather than one total, because the card shows them separately and
    because a disagreement between the parts and the sum is how a wrong fee rate
    hides. ``loss_at_stop_paise`` is the figure the trader agrees to.
    """

    contracts: int
    loss_at_stop_paise: Paise
    """"Most you can lose", rounded **up** to the whole rupee."""

    loss_per_contract_paise: Paise
    entry_fee_paise: Paise
    exit_fee_paise: Paise
    funding_paise: Paise
    price_loss_paise: Paise
    """The move from entry to stop alone, before costs."""

    notional_usd: Decimal
    margin_paise: Paise
    leverage: Decimal
    refusal: SizingRefusal | None = None

    @property
    def ok(self) -> bool:
        return self.refusal is None

    @classmethod
    def refused(cls, reason: SizingRefusal) -> Sizing:
        """A refusal carries zeros, not a half-computed position.

        Returning partial numbers alongside a refusal is how a caller ends up
        rendering a size it was told not to use.
        """
        zero = Paise(0)
        return cls(
            contracts=0,
            loss_at_stop_paise=zero,
            loss_per_contract_paise=zero,
            entry_fee_paise=zero,
            exit_fee_paise=zero,
            funding_paise=zero,
            price_loss_paise=zero,
            notional_usd=Decimal(0),
            margin_paise=zero,
            leverage=Decimal(0),
            refusal=reason,
        )


def _fee_usd(notional_usd: Decimal, fee_rate: Decimal, gst_bps: int) -> Decimal:
    """A taker fee on ``notional_usd``, with GST on the fee itself.

    GST applies to the fee, not to the notional. Multiplying the notional by
    (1 + GST) would overstate the cost by a factor of about two thousand, which
    is large enough to notice — unlike forgetting GST entirely, which
    understates the real loss by 18% of the fees and looks plausible.
    """
    gst_multiplier = Decimal(1) + Decimal(gst_bps) / _BPS
    return notional_usd * fee_rate * gst_multiplier


def _funding_rupees_per_contract_per_day(
    spec: ContractSpec, entry: Decimal, fx: Decimal
) -> Decimal:
    """``F_day``: funding for one contract for one day, in rupees.

    Spec 01's formula adds ``F_day · H`` *after* the FX multiplication, so
    ``F_day`` is already in rupees — which is why this returns rupees and not
    dollars. Derived from the rate rather than taken as an input because the
    rate is what ``funding_rates`` stores and what a backtest walks.

    Intervals per day is 24 / interval_hours. The schema requires the interval to
    divide 24 evenly (0007), so this is exact: an interval that did not would
    drift a little every day.
    """
    if spec.funding_rate == 0:
        return Decimal(0)
    notional_per_contract_usd = entry * spec.contract_value
    intervals_per_day = _HOURS_PER_DAY / Decimal(spec.funding_interval_hours)
    return notional_per_contract_usd * spec.funding_rate * intervals_per_day * fx


def size_for_loss(
    spec: ContractSpec,
    side: Side | str,
    entry: Decimal,
    stop: Decimal,
    max_loss_paise: int,
    fx: Decimal,
    hold_days: Decimal = Decimal(1),
    *,
    leverage: Decimal | None = None,
    gst_bps: int = GST_ON_FEES_BPS_DEFAULT,
) -> Sizing:
    """Turn a rupee loss limit into whole contracts and a loss he can agree to.

    ``fx`` is rupees per dollar, from ``fx_rates``. The **staleness** of that
    rate is the caller's business, not this function's: spec 01 blocks sizing on
    a rate older than ``FX_RATE_MAX_AGE_HOURS`` (Assumption: 48), and a pure
    function that reached for the clock could not be golden-tested.

    ``leverage`` defaults to the spec's effective ceiling. It is validated here
    as well as in the risk engine because the card is built before the risk
    engine runs, and rule 2 says leverage is set explicitly on every order.
    """
    side = Side(side)
    leverage = spec.max_leverage if leverage is None else leverage

    if leverage <= 0 or leverage > spec.max_leverage:
        return Sizing.refused(SizingRefusal.ABOVE_LEVERAGE_CEILING)
    if stop == entry:
        return Sizing.refused(SizingRefusal.STOP_EQUALS_ENTRY)
    # A long is stopped out below entry and a short above it. The other way
    # round is not a smaller loss but a certain one.
    if (side is Side.LONG and stop > entry) or (side is Side.SHORT and stop < entry):
        return Sizing.refused(SizingRefusal.STOP_ON_THE_WRONG_SIDE)

    # 38 significant digits, matching NUMERIC(38,18). Narrower than the column
    # and Python would round a value Postgres accepted, so the two would
    # disagree about what was stored.
    with localcontext(MONEY_CONTEXT):
        cv = spec.contract_value

        # The price move alone, per contract, in dollars.
        price_loss_usd = abs(entry - stop) * cv

        # Both legs. A stopped-out trade pays a taker fee in and another out.
        entry_fee_usd = _fee_usd(entry * cv, spec.taker_fee_rate, gst_bps)
        exit_fee_usd = _fee_usd(stop * cv, spec.taker_fee_rate, gst_bps)

        funding_per_day = _funding_rupees_per_contract_per_day(spec, entry, fx)
        funding_rupees = funding_per_day * hold_days

        loss_per_contract_rupees = (
            price_loss_usd + entry_fee_usd + exit_fee_usd
        ) * fx + funding_rupees

        if loss_per_contract_rupees <= 0:
            # Defensive: every term above is non-negative and the stop distance
            # is non-zero, so this is unreachable with sane inputs. It is here
            # because the alternative to a refusal is a division by zero or a
            # negative size, and neither is something to discover in production.
            return Sizing.refused(SizingRefusal.STOP_EQUALS_ENTRY)

        budget_rupees = paise_to_rupees(Paise(max_loss_paise))
        contracts = size_round_down(budget_rupees / loss_per_contract_rupees)

        if contracts < spec.min_size_contracts:
            return Sizing.refused(SizingRefusal.BELOW_MIN_SIZE)

        count = Decimal(contracts)
        notional_usd = entry * cv * count
        margin_usd = notional_usd / leverage

        return Sizing(
            contracts=contracts,
            # The one figure he agrees to, so the one that rounds to the whole
            # rupee — up, so it is never below the truth. Spec 01's rounding
            # rule applies to exactly this number.
            loss_at_stop_paise=loss_paise_round_up(loss_per_contract_rupees * count),
            # Everything below is breakdown, and rounds up to the *paise*. A
            # 41-paise fee shown as Rs 1, four times over, is a card whose parts
            # visibly disagree with its total.
            loss_per_contract_paise=cost_paise_round_up(loss_per_contract_rupees),
            entry_fee_paise=cost_paise_round_up(entry_fee_usd * fx * count),
            exit_fee_paise=cost_paise_round_up(exit_fee_usd * fx * count),
            funding_paise=cost_paise_round_up(funding_rupees * count),
            price_loss_paise=cost_paise_round_up(price_loss_usd * fx * count),
            notional_usd=notional_usd,
            # Margin rounds up too: understating what a position ties up is how
            # the "20% spare" check (D2) passes an order that should not.
            margin_paise=cost_paise_round_up(margin_usd * fx),
            leverage=leverage,
        )
