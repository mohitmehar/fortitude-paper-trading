"""What it costs to trade a perpetual.

Three things, and the third is the one an equity-shaped cost model has no place
for:

1. **Trading fees** - maker or taker basis points on notional, charged twice
   per round trip. On an Indian venue, GST applies to the fee as a service.
2. **Slippage** - not a charge but a worse price, so it moves the fill and
   never appears in a fee breakdown.
3. **Funding** - exchanged between longs and shorts at every settlement, for as
   long as the position is open. **On anything held beyond a few hours this is
   usually the largest cost**, and a model that leaves it out does not slightly
   understate costs, it reports a different strategy.

=============================================================================
RATES ARE UNVERIFIED PLACEHOLDERS. DO NOT SHOW RESULTS BUILT ON THEM.
=============================================================================
The fee figures below are structure filled with plausible numbers, not quoted
rates. They differ per venue, per volume tier, per maker/taker and change
without much notice. Replace them from each venue's own fee page, set
`verified=True`, and record the date. `/health` reports whether any card is
still unverified.

Indian tax on crypto derivatives is unsettled, deliberately so in this file:

- **GST at 18% on the exchange's fee** is treated as standard, because it is a
  fee for a service.
- **1% TDS under section 194S** is modelled but **off by default**. It applies
  to the transfer of a virtual digital asset; whether a cash-settled perpetual
  is such a transfer is contested, and Indian venues have not all treated it
  the same way. Turning it on is a decision for a tax adviser, not for this
  module.
- **30% on gains under section 115BBH** is not modelled here at all. It is an
  annual assessment on net gains, not a per-trade cost, and folding it into a
  backtest's trade costs would misstate both.

None of this is tax advice. Get an opinion before any of it reaches a trader.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum

from fortitude_core.timeutil import trading_day, utc_now
from fortitude_engine.money import ZERO, basis_points, money, percent


class Venue(StrEnum):
    """Matches the `venue` enum in the strategy spec schema."""

    OTHER = "OTHER"
    DELTA = "DELTA"
    MOCHA = "MOCHA"


class Liquidity(StrEnum):
    """Whether the order rested on the book or crossed it."""

    MAKER = "maker"
    TAKER = "taker"


class OrderSide(StrEnum):
    """Direction of a single fill. Opening a long is a BUY; closing it is a SELL."""

    BUY = "buy"
    SELL = "sell"


class PositionSide(StrEnum):
    LONG = "long"
    SHORT = "short"


@dataclass(frozen=True)
class FeeSchedule:
    """Basis points on notional. Maker can be negative where a venue rebates."""

    maker_bps: Decimal
    taker_bps: Decimal

    def bps_for(self, liquidity: Liquidity) -> Decimal:
        return self.maker_bps if liquidity is Liquidity.MAKER else self.taker_bps


@dataclass(frozen=True)
class TaxSettings:
    """Indian indirect tax on trading costs. See the module docstring."""

    #: GST on the exchange's fee, as a percentage of that fee.
    gst_on_fees_pct: Decimal = Decimal(18)
    #: TDS as a percentage of notional. Only charged when `apply_tds` is true.
    tds_pct: Decimal = Decimal(1)
    #: Off by default: whether 194S reaches a cash-settled perp is contested.
    apply_tds: bool = False


@dataclass(frozen=True)
class VenueRateCard:
    """A dated set of rates for one venue. Every run records the card it used."""

    venue: Venue
    effective_from: date
    source_note: str
    fees: FeeSchedule
    tax: TaxSettings = TaxSettings()
    #: False until someone has checked these against the venue's own fee page.
    verified: bool = False


_PLACEHOLDER = (
    "Unverified placeholder. Replace from the venue's published futures fee "
    "schedule for the trader's volume tier, then set verified=True."
)

#: Starting cards. Every one is UNVERIFIED - see the module docstring.
DEFAULT_RATE_CARDS: dict[Venue, VenueRateCard] = {
    Venue.OTHER: VenueRateCard(
        venue=Venue.OTHER,
        effective_from=date(2026, 10, 26),
        source_note=_PLACEHOLDER,
        fees=FeeSchedule(maker_bps=Decimal(2), taker_bps=Decimal(5)),
    ),
    Venue.DELTA: VenueRateCard(
        venue=Venue.DELTA,
        effective_from=date(2026, 10, 26),
        source_note=_PLACEHOLDER,
        fees=FeeSchedule(maker_bps=Decimal(2), taker_bps=Decimal(5)),
    ),
    Venue.MOCHA: VenueRateCard(
        venue=Venue.MOCHA,
        effective_from=date(2026, 10, 26),
        source_note=_PLACEHOLDER,
        fees=FeeSchedule(maker_bps=Decimal(2), taker_bps=Decimal(5)),
    ),
}


def all_cards_verified(cards: dict[Venue, VenueRateCard] | None = None) -> bool:
    """True only when every card has been checked. Surfaced on /health."""
    return all(card.verified for card in (cards or DEFAULT_RATE_CARDS).values())


# --- one fill ----------------------------------------------------------------


@dataclass(frozen=True)
class FillCost:
    """Charges on one fill, itemised so every figure on a card is traceable."""

    notional: Decimal
    fee: Decimal
    gst: Decimal
    tds: Decimal

    @property
    def total(self) -> Decimal:
        return self.fee + self.gst + self.tds

    def as_dict(self) -> dict[str, str]:
        return {
            "notional": str(self.notional),
            "fee": str(self.fee),
            "gst": str(self.gst),
            "tds": str(self.tds),
            "total": str(self.total),
        }


def fill_cost(
    *,
    notional: Decimal,
    liquidity: Liquidity,
    card: VenueRateCard,
) -> FillCost:
    """Charges on one fill. `notional` is quantity x price, in the margin currency."""
    if notional < 0:
        raise ValueError("Notional cannot be negative")

    fee = basis_points(notional, card.fees.bps_for(liquidity))

    # GST is charged on the fee as a service. A maker rebate is a negative fee;
    # there is no GST to collect on money paid out, so the base floors at zero.
    gst = percent(max(fee, ZERO), card.tax.gst_on_fees_pct)

    tds = percent(notional, card.tax.tds_pct) if card.tax.apply_tds else ZERO

    return FillCost(notional=notional, fee=fee, gst=gst, tds=tds)


# --- funding -----------------------------------------------------------------


def funding_payment(
    *,
    notional: Decimal,
    rate: Decimal,
    side: PositionSide,
) -> Decimal:
    """One funding settlement. Positive means the trader paid.

    A positive rate means longs pay shorts, so a short at a positive rate
    receives money and the result is negative. Getting this sign backwards
    turns the most expensive strategies into the most profitable ones.
    """
    paid_by_long = notional * rate
    return paid_by_long if side is PositionSide.LONG else -paid_by_long


def total_funding(
    *,
    notional: Decimal,
    rates: list[Decimal],
    side: PositionSide,
) -> Decimal:
    """Funding across a list of settlements, one rate per settlement.

    Takes the real sequence of rates rather than an average: funding swings with
    positioning, and the periods a strategy holds through are rarely the average
    ones.
    """
    return sum(
        (funding_payment(notional=notional, rate=rate, side=side) for rate in rates),
        ZERO,
    )


# --- a round trip ------------------------------------------------------------


@dataclass(frozen=True)
class RoundTrip:
    """Everything a completed trade cost."""

    entry: FillCost
    exit: FillCost
    funding: Decimal

    @property
    def total(self) -> Decimal:
        return self.entry.total + self.exit.total + self.funding

    @property
    def funding_share(self) -> Decimal:
        """Funding as a fraction of total costs.

        Worth putting on the results card: when this is most of the number, the
        strategy's problem is how long it holds, not how it enters.
        """
        if self.total == 0:
            return ZERO
        return self.funding / self.total


def round_trip_cost(
    *,
    entry_notional: Decimal,
    exit_notional: Decimal,
    entry_liquidity: Liquidity,
    exit_liquidity: Liquidity,
    funding_rates: list[Decimal],
    side: PositionSide,
    card: VenueRateCard,
) -> RoundTrip:
    """Fees on both fills plus funding over every settlement held through."""
    return RoundTrip(
        entry=fill_cost(notional=entry_notional, liquidity=entry_liquidity, card=card),
        exit=fill_cost(notional=exit_notional, liquidity=exit_liquidity, card=card),
        funding=total_funding(notional=entry_notional, rates=funding_rates, side=side),
    )


# --- slippage ----------------------------------------------------------------


def apply_slippage(price: Decimal, *, side: OrderSide, slippage_bps: Decimal | int) -> Decimal:
    """Move a fill price against the trader.

    Slippage is not a charge - it is a worse price - so it is applied here and
    never appears in `FillCost`. Buys fill higher, sells lower, whichever
    direction the position itself is.
    """
    bps = money(slippage_bps)
    if bps < 0:
        raise ValueError("Slippage cannot be negative")

    delta = basis_points(price, bps)
    return price + delta if side is OrderSide.BUY else price - delta


def with_verified_rates(
    card: VenueRateCard, effective_from: date | None = None, **rates: Decimal
) -> VenueRateCard:
    """Build a checked card from a placeholder, for when the real rates arrive.

    `effective_from` defaults to today's **trading day**, which starts at 00:00
    UTC (R11), not to `date.today()`. The two differ for five and a half hours
    every day in IST, and a fee card dated to the wrong day prices the wrong
    trades.
    """
    fees = replace(card.fees, **rates)
    return replace(
        card,
        fees=fees,
        verified=True,
        effective_from=effective_from or trading_day(utc_now()),
    )
