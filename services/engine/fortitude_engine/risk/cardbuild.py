"""The trade card builder: every figure a screen shows, from code, in one place.

Cards are the contract (rule 4) and the model never supplies a number (rule 3).
This module takes what a trader chose (an instrument, a side, a stop, the rupees
he accepts losing) and a :class:`RiskContext`, and returns the sized trade, the
risk engine's verdict at ``card_build`` and every figure the card displays.

Nothing here is invented. Sizing is :func:`size_the_trade`, the risk engine's own
function, so the contracts on the card are the contracts check 2 judged. The
verdict is :func:`check`, run on the finished draft. The figures around them
(margin, fees, what he could make, funding, the forced-close distance) use the
same contract maths as the paper venue.

**Rounding, and which way each one points** (spec 04, "The trade card"):

- contracts round **down**: a trade is never bigger than the risk he named;
- "most you can lose" rounds **up** to the rupee, because a loss shown smaller
  than it is, is the error that costs money;
- "what he could make" rounds **down** to the rupee;
- fees, GST and margin round **up** to the paise: a cost is never understated;
- funding is a signed cost: a cost rounds up, money received rounds down.

**Bounded precision (RECONCILE item 1c).** ``MONEY_CONTEXT`` carries 38
significant digits, so one third and therefore a liquidation price at 3x is 38
characters long, which the audit writer's secret detector refuses. Every
``Decimal`` leaving this module for a screen or an audit payload goes through
:func:`bounded`: eight places, trailing zeros stripped. The comparisons the risk
engine makes are on the full value; only what is displayed is bounded.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Final, Literal
from uuid import UUID

from fortitude_core.money import MONEY_CONTEXT, PAISE_PER_RUPEE, Paise
from fortitude_engine.contracts import (
    DEFAULT_MARGIN_MODE,
    MarginMode,
    fee_usd,
    funding_per_day_usd,
    gst_usd,
    initial_margin_usd,
    notional_usd,
    round_to_tick,
)
from fortitude_engine.risk.checks import (
    MAX_LEVERAGE,
    cross_backing_for_draft,
    forced_close_price,
    size_the_trade,
)
from fortitude_engine.risk.engine import check
from fortitude_engine.risk.types import IntentDraft, OwnerKind, RiskContext, RiskDecision

__all__ = [
    "DEFAULT_HOLD_DAYS",
    "DEFAULT_TARGET_MULTIPLE",
    "DISPLAY_DECIMALS",
    "BuiltCard",
    "CardFigures",
    "CardRefusal",
    "bounded",
    "build_card",
    "choose_leverage",
    "default_target",
]

Side = Literal["long", "short"]

DEFAULT_HOLD_DAYS: Final = Decimal(1)
"""Spec 04: the expected hold for a manual card is one day (Assumption)."""

DEFAULT_TARGET_MULTIPLE: Final = Decimal(2)
"""Spec 04: the default target is twice the stop distance (Assumption)."""

DISPLAY_DECIMALS: Final = Decimal("0.00000001")
"""Eight places: past anything a person reads, inside ``NUMERIC(38,18)`` and
short enough that no figure reaches the secret detector's 32-character floor."""

_HUNDRED: Final = Decimal(PAISE_PER_RUPEE)
_ZERO: Final = Decimal(0)
_ONE: Final = Decimal(1)
_SHOWN_PCT: Final = Decimal("0.0001")


class CardRefusal(Exception):
    """The inputs cannot make a card at all; a plain sentence says why.

    Distinct from a risk block. A block is a verdict on a well-formed trade and
    is returned on the card; a refusal means there is no trade to judge (a stop
    on the wrong side of the price, say), so there is nothing to size.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def bounded(value: Decimal) -> Decimal:
    """A displayed or audited figure: eight places, plain, never exponent form."""
    if not value.is_finite():
        raise ValueError(f"cannot show {value}")
    quantized = value.quantize(DISPLAY_DECIMALS, rounding=ROUND_HALF_UP)
    if quantized == 0:
        return Decimal(0)
    text = f"{quantized:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return Decimal(text)


def _ceil_paise(usd: Decimal, fx: Decimal) -> Paise:
    """Dollars to paise, rounded up (a cost is never understated)."""
    paise = MONEY_CONTEXT.multiply(MONEY_CONTEXT.multiply(usd, fx), _HUNDRED)
    return Paise(int(paise.to_integral_value(rounding=ROUND_CEILING)))


def _floor_rupee_paise(usd: Decimal, fx: Decimal) -> Paise:
    """Dollars to whole rupees, rounded down, as paise (what he could make)."""
    if usd <= 0:
        return Paise(0)
    rupees = MONEY_CONTEXT.multiply(usd, fx).to_integral_value(rounding=ROUND_DOWN)
    return Paise(int(rupees) * PAISE_PER_RUPEE)


def _signed_cost_paise(usd: Decimal, fx: Decimal) -> Paise:
    """A signed cost: positive rounds up, money received rounds toward zero."""
    if usd >= 0:
        return _ceil_paise(usd, fx)
    received = MONEY_CONTEXT.multiply(MONEY_CONTEXT.multiply(-usd, fx), _HUNDRED)
    return Paise(-int(received.to_integral_value(rounding=ROUND_DOWN)))


@dataclass(frozen=True, slots=True)
class CardFigures:
    """Everything a screen displays that is not the verdict. Paise and Decimals only."""

    contracts: int
    leverage: Decimal
    entry: Decimal
    stop: Decimal
    target: Decimal | None
    max_loss_paise: Paise
    target_gain_paise: Paise
    margin_paise: Paise
    entry_fee_paise: Paise
    exit_fee_paise: Paise
    gst_paise: Paise
    funding_per_day_paise: Paise
    funding_rate: Decimal
    funding_interval_hours: int
    liquidation_price: Decimal
    forced_close_pct: Decimal
    stop_pct: Decimal
    margin_mode: MarginMode
    forced_close_pct_isolated: Decimal
    forced_close_pct_cross: Decimal
    backing_paise_isolated: Paise
    """The most a forced close can take in isolated: the trade's own margin."""
    backing_paise_cross: Paise
    """The most a forced close can take in cross: the account's backing."""
    notional_usd: Decimal
    fx_rate: Decimal
    hold_days: Decimal


@dataclass(frozen=True, slots=True)
class BuiltCard:
    """The sized draft, the engine's verdict and the figures, as one object."""

    draft: IntentDraft
    decision: RiskDecision
    figures: CardFigures
    asked_loss_paise: Paise
    nearest_size: bool
    """True when the sized loss is 1% or more below what he asked (spec 04)."""

    @property
    def allowed(self) -> bool:
        return self.decision.passed


def default_target(entry: Decimal, stop: Decimal, side: Side, tick: Decimal) -> Decimal:
    """Twice the stop distance on the profit side, snapped to a tick toward entry.

    Toward entry is the conservative direction: the target a trader is shown is
    never further away than the arithmetic says.
    """
    distance = abs(entry - stop)
    raw = entry + distance * DEFAULT_TARGET_MULTIPLE * (_ONE if side == "long" else -_ONE)
    return round_to_tick(raw, tick=tick, side=side)


def _validate(
    *, side: Side, entry: Decimal, stop: Decimal, target: Decimal | None, ctx: RiskContext
) -> None:
    if entry <= 0:
        raise CardRefusal("NO_PRICE", "There is no price to build this trade from.")
    if stop <= 0:
        raise CardRefusal("BAD_STOP", "The stop has to be a price above zero.")
    if side == "long" and stop >= entry:
        raise CardRefusal("STOP_WRONG_SIDE", "A stop for a buy must be below the price.")
    if side == "short" and stop <= entry:
        raise CardRefusal("STOP_WRONG_SIDE", "A stop for a sell must be above the price.")
    if target is not None:
        if side == "long" and target <= entry:
            raise CardRefusal("TARGET_WRONG_SIDE", "A target for a buy must be above the price.")
        if side == "short" and target >= entry:
            raise CardRefusal("TARGET_WRONG_SIDE", "A target for a sell must be below the price.")
    del ctx


def _figures(
    draft: IntentDraft, ctx: RiskContext, *, requested_target: Decimal | None
) -> CardFigures:
    """The displayed numbers. ``draft`` is already sized, so nothing here sizes."""
    spec, fx = ctx.spec, ctx.fx_rate
    assert fx is not None, "build_card refuses before this when there is no FX figure"
    assert draft.stop is not None
    contracts = draft.size_contracts

    notional = notional_usd(
        price=draft.entry, contract_value=spec.contract_value, contracts=contracts
    )
    margin_usd = initial_margin_usd(notional=notional, leverage=draft.leverage)
    entry_fee = fee_usd(notional=notional, rate=spec.taker_fee_rate)
    stop_notional = notional_usd(
        price=draft.stop, contract_value=spec.contract_value, contracts=contracts
    )
    exit_fee = fee_usd(notional=stop_notional, rate=spec.taker_fee_rate)

    # What he could make: gross move at the target, less the entry fee and the
    # exit fee at the target price, each with its GST. Rounded down.
    gain = Paise(0)
    if requested_target is not None and contracts > 0:
        target_notional = notional_usd(
            price=requested_target, contract_value=spec.contract_value, contracts=contracts
        )
        target_fee = fee_usd(notional=target_notional, rate=spec.taker_fee_rate)
        gross = MONEY_CONTEXT.multiply(
            abs(requested_target - draft.entry), spec.contract_value
        ) * Decimal(contracts)
        net = gross - entry_fee - gst_usd(entry_fee) - target_fee - gst_usd(target_fee)
        gain = _floor_rupee_paise(net, fx)

    # Positive funding rate: longs pay shorts. A short therefore receives it.
    daily = funding_per_day_usd(
        notional=notional, rate=ctx.funding_rate, interval_hours=spec.funding_interval_hours
    )
    paid_by_this_side = daily if draft.side == "long" else -daily

    liq = forced_close_price(draft, ctx, draft.leverage)
    forced_pct = MONEY_CONTEXT.divide(abs(draft.entry - liq), draft.entry) * 100
    # Both modes' distances, so the toggle can say what actually differs before
    # the trader has to choose. The stop and the rupees at risk do not appear
    # here because they do not differ.
    pct_by_mode: dict[MarginMode, Decimal] = {}
    for mode in ("isolated", "cross"):
        mode_liq = forced_close_price(replace(draft, margin_mode=mode), ctx, draft.leverage)
        pct_by_mode[mode] = MONEY_CONTEXT.divide(abs(draft.entry - mode_liq), draft.entry) * 100
    margin_paise = _ceil_paise(margin_usd, fx)
    cross_backing = cross_backing_for_draft(draft, ctx, draft.leverage)
    stop_pct = MONEY_CONTEXT.divide(abs(draft.entry - draft.stop), draft.entry) * 100

    return CardFigures(
        contracts=contracts,
        leverage=draft.leverage,
        entry=bounded(draft.entry),
        stop=bounded(draft.stop),
        target=bounded(requested_target) if requested_target is not None else None,
        max_loss_paise=Paise(0),  # filled by build_card from the engine's sizing
        target_gain_paise=gain,
        margin_paise=margin_paise,
        entry_fee_paise=_ceil_paise(entry_fee, fx),
        exit_fee_paise=_ceil_paise(exit_fee, fx),
        gst_paise=_ceil_paise(gst_usd(entry_fee) + gst_usd(exit_fee), fx),
        funding_per_day_paise=_signed_cost_paise(paid_by_this_side, fx),
        funding_rate=bounded(ctx.funding_rate),
        funding_interval_hours=spec.funding_interval_hours,
        liquidation_price=bounded(liq),
        forced_close_pct=forced_pct.quantize(_SHOWN_PCT, rounding=ROUND_HALF_UP),
        stop_pct=stop_pct.quantize(_SHOWN_PCT, rounding=ROUND_HALF_UP),
        margin_mode=draft.margin_mode,
        forced_close_pct_isolated=pct_by_mode["isolated"].quantize(
            _SHOWN_PCT, rounding=ROUND_HALF_UP
        ),
        forced_close_pct_cross=pct_by_mode["cross"].quantize(_SHOWN_PCT, rounding=ROUND_HALF_UP),
        backing_paise_isolated=margin_paise,
        backing_paise_cross=cross_backing if cross_backing is not None else margin_paise,
        notional_usd=bounded(notional),
        fx_rate=bounded(fx),
        hold_days=draft.hold_days,
    )


def build_card(
    *,
    user_id: UUID,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    target: Decimal | None,
    asked_loss_paise: Paise,
    leverage: Decimal,
    ctx: RiskContext,
    signal_key: str,
    hold_days: Decimal = DEFAULT_HOLD_DAYS,
    trade_card_id: UUID | None = None,
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE,
    set_price: bool = False,
    marketable: bool = True,
    owner_kind: OwnerKind = "manual",
    owner_id: UUID | None = None,
) -> BuiltCard:
    """Size the trade, judge it at ``card_build`` and compute every figure.

    ``entry`` is the price a market order would take (the touch), or, with
    ``set_price``, the price the trader set. ``marketable`` says whether
    that price would take liquidity right now: D2 exempts a resting limit from
    check 5's 0.5% band, so it has to be the caller's honest answer from the
    book and not a default. ``stop`` and ``target`` are already on the tick. Raises
    :class:`CardRefusal`
    when there is no trade to judge; returns a blocked card (``allowed`` False,
    a sentence on ``decision.message``) when there is one the engine will not
    place. Either way nothing is sent: building a card creates no order.
    """
    _validate(side=side, entry=entry, stop=stop, target=target, ctx=ctx)
    if ctx.fx_rate is None:
        raise CardRefusal("NO_FX", "Prices are paused, so this trade cannot be sized.")

    unsized = IntentDraft(
        user_id=user_id,
        instrument_id=ctx.spec.instrument_id,
        side=side,
        order_type="limit" if set_price else "market",
        set_price=set_price,
        entry=entry,
        stop=stop,
        size_contracts=0,
        leverage=leverage,
        max_loss_paise=asked_loss_paise,
        signal_key=signal_key,
        target=target,
        hold_days=hold_days,
        marketable=marketable,
        trade_card_id=trade_card_id,
        margin_mode=margin_mode,
        owner_kind=owner_kind,
        owner_id=owner_id,
    )
    sizing = size_the_trade(unsized, ctx)
    if sizing is None:  # pragma: no cover - stop and FX were validated above
        raise CardRefusal("CANNOT_SIZE", "This trade cannot be sized.")

    draft = replace(unsized, size_contracts=sizing.contracts)
    decision = check(draft, ctx, "card_build")

    figures = replace(
        _figures(draft, ctx, requested_target=target),
        max_loss_paise=sizing.max_loss_paise,
    )
    # "Nearest size" when the sized loss is 1% or more below what he asked.
    nearest = int(sizing.max_loss_paise) * 100 <= int(asked_loss_paise) * 99
    return BuiltCard(
        draft=draft,
        decision=decision,
        figures=figures,
        asked_loss_paise=asked_loss_paise,
        nearest_size=nearest,
    )


def choose_leverage(
    *,
    user_id: UUID,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    target: Decimal | None,
    asked_loss_paise: Paise,
    ctx: RiskContext,
    signal_key: str,
    hold_days: Decimal = DEFAULT_HOLD_DAYS,
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE,
    set_price: bool = False,
    marketable: bool = True,
    owner_kind: OwnerKind = "manual",
    owner_id: UUID | None = None,
) -> Decimal:
    """The lowest whole leverage the risk engine passes, else 1x (spec 04).

    Asked of the engine itself rather than re-derived: the answer is whichever
    level ``check`` lets through, so it cannot disagree with the verdict. If no
    level passes, 1x is returned and the card comes back blocked with the
    engine's sentence for 1x - or, when a higher level is blocked for fewer
    reasons, that level. A day's loss limit blocks every level, and at 1x the
    margin does too; "not enough free money" would hide the real reason.
    """
    cap = min(MAX_LEVERAGE, ctx.limits.max_leverage, ctx.spec.max_leverage_venue)
    level = _ONE
    fallback, fewest = _ONE, None
    while level <= cap:
        built = build_card(
            user_id=user_id,
            side=side,
            entry=entry,
            stop=stop,
            target=target,
            asked_loss_paise=asked_loss_paise,
            leverage=level,
            ctx=ctx,
            signal_key=signal_key,
            hold_days=hold_days,
            margin_mode=margin_mode,
            set_price=set_price,
            marketable=marketable,
            owner_kind=owner_kind,
            owner_id=owner_id,
        )
        if built.allowed:
            return level
        blocks = len(built.decision.codes)
        if fewest is None or blocks < fewest:
            fallback, fewest = level, blocks
        level += _ONE
    return fallback
