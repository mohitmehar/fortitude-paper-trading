"""The eight risk checks, as pure functions (K3).

``docs/DECISIONS.md`` D2 is the authority here and it overrides both the PRD's
one-line summary and the spec's table:

- **check 2** enforces the per-trade limit. Size comes from the rupees he will
  lose at the stop, and the trade is refused if that loss is above the limit
  (2% of budget by default) or below the minimum contract.
- **check 5**'s 0.5% band applies to **marketable orders only**. A resting
  limit or a chart-dragged entry is exempt, and is still sized and checked by
  the other seven.
- **check 7** enforces the total loss limit as well as the daily ones.
- **"20% spare"** in check 4 means 20% of the paper account's **equity** stays
  free after this order's margin.
- **Approvable versus hard.** Only an outside-mandate breach (instrument, size
  or leverage) and the per-strategy counts can become a one-off confirm card.
  Everything else is hard and cannot be approved: no stop, above 5x, the
  forced-close buffer, account limits, revenge guards, stale price and market
  hours.

Every check is evaluated on every run — none short-circuits — because the
``risk_checks`` row is what a block sentence is generated from later and a
half-filled row cannot answer "why was this refused".

No ``float`` lives here; ``scripts/check_no_float_money.py`` guards it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Final

from fortitude_core.money import (
    MONEY_CONTEXT,
    PAISE_PER_RUPEE,
    Paise,
    bps_of,
    format_paise,
)
from fortitude_engine.contracts import (
    backing_ratio,
    cross_backing_paise,
    fee_usd,
    gst_usd,
    initial_margin_usd,
    liquidation_price,
    loss_per_contract_usd,
    notional_usd,
    size_from_risk,
)
from fortitude_engine.risk.stoprisk import loss_from_per_contract_paise
from fortitude_engine.risk.types import CheckResult, IntentDraft, RiskContext

__all__ = [
    "ENTRY_BAND",
    "FREE_MARGIN_FRACTION_BPS",
    "LIQ_STOP_MULTIPLE",
    "PRICE_BLOCK_SECONDS",
    "PRICE_WARN_SECONDS",
    "Sizing",
    "check_1_instrument",
    "check_2_size",
    "check_3_leverage",
    "check_4_margin",
    "check_5_price",
    "check_6_duplicate",
    "check_7_losses",
    "check_8_counts",
    "cross_backing_for_draft",
    "forced_close_price",
    "gates",
    "size_the_trade",
]

#: Check 5. ``|E - mark| / mark`` above this blocks a marketable entry.
ENTRY_BAND: Final = Decimal("0.005")

#: Check 4. D2: 20% of the paper account's equity stays free after this margin.
FREE_MARGIN_FRACTION_BPS: Final = 2000

#: Check 3. The forced close stays at least this many stop distances away.
LIQ_STOP_MULTIPLE: Final = Decimal(3)

#: R11. Older than this blocks a new entry; past the warning it is only flagged.
PRICE_BLOCK_SECONDS: Final = 30
PRICE_WARN_SECONDS: Final = 10

#: R6/O1. The ceiling, whatever a signed row or a venue says.
MAX_LEVERAGE: Final = Decimal(5)

_HUNDRED: Final = Decimal(PAISE_PER_RUPEE)


class Sizing:
    """What check 2 computed, so checks 4 and 7 use the same numbers.

    Not a dataclass: it is built once per run and read by three checks, and
    making it a plain object keeps the ``None`` case (no stop, so no sizing)
    obvious at every use.
    """

    __slots__ = ("contracts", "loss_per_contract_paise", "max_loss_paise")

    def __init__(
        self,
        *,
        contracts: int,
        loss_per_contract_paise: Paise,
        max_loss_paise: Paise,
    ) -> None:
        self.contracts = contracts
        self.loss_per_contract_paise = loss_per_contract_paise
        self.max_loss_paise = max_loss_paise


def _ceil_paise(amount_usd: Decimal, *, fx_rate: Decimal) -> Paise:
    """Dollars to paise, rounded **up** — a loss is never shown smaller."""
    rupees = MONEY_CONTEXT.multiply(amount_usd, fx_rate)
    paise = MONEY_CONTEXT.multiply(rupees, _HUNDRED)
    return Paise(int(paise.to_integral_value(rounding=ROUND_CEILING)))


def size_the_trade(draft: IntentDraft, ctx: RiskContext) -> Sizing | None:
    """Contracts from the rupees he will lose at the stop, fees and funding in.

    ``None`` when the trade cannot be sized at all — no stop, or no FX figure.
    Both are blocks in their own right, so this returns nothing rather than
    guessing.
    """
    if draft.stop is None or ctx.fx_rate is None or draft.stop == draft.entry:
        return None
    per_contract_usd = loss_per_contract_usd(
        entry=draft.entry,
        stop=draft.stop,
        spec=ctx.spec,
        hold_days=draft.hold_days,
        funding_rate=ctx.funding_rate,
    )
    per_contract = _ceil_paise(per_contract_usd, fx_rate=ctx.fx_rate)
    contracts = size_from_risk(draft.max_loss_paise, loss_per_contract_paise=per_contract)
    return Sizing(
        contracts=contracts,
        loss_per_contract_paise=per_contract,
        # "Most you can lose" rounds up to the rupee (R10). The same conversion
        # an open position's loss at stop uses, so the two cannot drift apart.
        max_loss_paise=loss_from_per_contract_paise(per_contract_usd, contracts, ctx.fx_rate),
    )


# ---------------------------------------------------------------------------
# the gates (check 0): recorded with the same row as the eight
# ---------------------------------------------------------------------------


def gates(draft: IntentDraft, ctx: RiskContext) -> list[CheckResult]:
    """STOP, expired limits, the feed, FX and the robustness gate.

    The spec lists these as "also enforced with the same record". They are
    check 0 so that a ``risk_checks`` row always answers for them, and every
    one of them is hard: none can be approved as a one-off (D2).
    """
    out: list[CheckResult] = []

    if ctx.stopped:
        out.append(
            _fail(
                0,
                "gates",
                "STOPPED",
                "Trading is paused by STOP. Turn it back on from the STOP page: "
                "Let me place trades again.",
            )
        )
    if ctx.limits.expires_at is not None and ctx.now >= ctx.limits.expires_at:
        out.append(
            _fail(
                0,
                "gates",
                "LIMITS_EXPIRED",
                "Your limits ended. Sign again to continue.",
            )
        )
    if ctx.feed_state != "live":
        out.append(
            _fail(
                0,
                "gates",
                "FEED_UNKNOWN",
                "Prices are paused, so new trades are on hold.",
                values={"feed_state": ctx.feed_state},
            )
        )
    if ctx.fx_rate is None:
        out.append(_fail(0, "gates", "NO_FX", "Prices are paused."))
    if not ctx.robustness_passed:
        out.append(
            _fail(
                0,
                "gates",
                "ROBUSTNESS_GATE_NOT_PASSED",
                "This strategy has not passed its checks yet, so it cannot trade.",
            )
        )

    return out or [_pass(0, "gates")]


#: How many decimal places a figure carried in ``CheckResult.values`` keeps.
#:
#: ``MONEY_CONTEXT`` has 38 significant digits, so ``1 / 3`` and therefore every
#: liquidation price and every drift fraction is 38 digits long. Two reasons that
#: cannot go straight into ``values``:
#:
#: 1. ``fortitude_core.logging.find_secret`` treats any opaque run of 32 or more
#:    characters as a secret, and ``write_audit`` **refuses** rather than
#:    redacting — so a perfectly ordinary liquidation price made every
#:    ``risk.checked`` audit row impossible to write. That is how this was
#:    found: the first time the engine wrote a risk row to a real database.
#: 2. ``NUMERIC(38,18)`` cannot hold 38 decimal places anyway, so the string
#:    would not round-trip through the column it is stored in.
#:
#: The comparisons are all made on the full-precision value; this is only what
#: is recorded and shown. Eight places is far past anything a trader reads and
#: well inside both limits.
VALUE_DECIMALS: Final = Decimal("0.00000001")


def _shown(value: Decimal) -> str:
    """A ``values`` figure, bounded. See :data:`VALUE_DECIMALS`."""
    if not value.is_finite():
        return str(value)
    quantized = value.quantize(VALUE_DECIMALS, rounding=ROUND_HALF_UP)
    # `normalize` would turn 2000.00000000 into 2E+3, which is accurate and
    # unreadable; stripping trailing zeros by hand keeps it a plain number.
    text = f"{quantized:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


# ---------------------------------------------------------------------------
# check 1: instrument, hours, owner, cooldown
# ---------------------------------------------------------------------------


def check_1_instrument(draft: IntentDraft, ctx: RiskContext) -> list[CheckResult]:
    """Four questions in one, so four possible sentences (spec's own note)."""
    out: list[CheckResult] = []
    name = "instrument_hours_owner_cooldown"

    if not ctx.spec.listed:
        out.append(
            _fail(
                1,
                name,
                "NOT_LISTED",
                f"{ctx.spec.display_name} is not available for trading yet.",
            )
        )

    if not ctx.market_open:
        out.append(
            _fail(
                1,
                name,
                "MARKET_SHUT",
                f"{ctx.spec.display_name} is shut for new trades while its market is closed.",
            )
        )

    if ctx.position_is_foreign:
        out.append(
            _fail(
                1,
                name,
                "FOREIGN_POSITION",
                f"There is a {ctx.spec.display_name} position we did not open, "
                "so it is blocked until that is sorted out.",
            )
        )

    if ctx.instrument_owner is not None and ctx.instrument_owner != (
        draft.owner_kind,
        draft.owner_id,
    ):
        out.append(
            _fail(
                1,
                name,
                "WRONG_OWNER",
                f"Something else is already trading {ctx.spec.display_name}. "
                "One owner per instrument at a time.",
                values={"owner": str(ctx.instrument_owner[0])},
            )
        )

    cooling_until = cooldown_until(ctx)
    if cooling_until is not None and ctx.now < cooling_until:
        out.append(
            _fail(
                1,
                name,
                "COOLDOWN_ACTIVE",
                f"{ctx.spec.display_name} is cooling off after a stop. "
                f"New trades resume at {_hhmm(cooling_until)}.",
                values={"until": cooling_until.isoformat()},
            )
        )

    mandate = ctx.mandate
    if (
        mandate is not None
        and mandate.instrument_ids is not None
        and draft.instrument_id not in mandate.instrument_ids
    ):
        out.append(
            _fail(
                1,
                name,
                "OUTSIDE_MANDATE_INSTRUMENT",
                f"{ctx.spec.display_name} is outside what you allowed this strategy to trade.",
                check_class="mandate",
            )
        )

    return out or [_pass(1, name)]


def cooldown_until(ctx: RiskContext) -> datetime | None:
    """When the K2 cooldown on this instrument ends, or ``None``."""
    if ctx.guard.last_stop_at is None:
        return None
    return ctx.guard.last_stop_at + timedelta(minutes=ctx.limits.cooldown_after_stop_min)


# ---------------------------------------------------------------------------
# check 2: size and the per-trade limit (D2)
# ---------------------------------------------------------------------------


def check_2_size(draft: IntentDraft, ctx: RiskContext, sizing: Sizing | None) -> list[CheckResult]:
    """R5's other half: a trade with no stop is not a trade."""
    out: list[CheckResult] = []
    name = "size_and_per_trade_limit"

    if draft.stop is None:
        return [
            _fail(
                2,
                name,
                "NO_STOP",
                "This trade has no stop, so it cannot be placed.",
            )
        ]
    if draft.stop == draft.entry:
        return [
            _fail(
                2,
                name,
                "NO_STOP",
                "The stop is on the entry price, so there is nothing to size from.",
            )
        ]
    if sizing is None:
        return [_fail(2, name, "NO_FX", "Prices are paused.")]

    per_trade_limit = bps_of(ctx.limits.budget_paise, ctx.limits.per_trade_loss_bps)
    values = {
        "contracts": str(sizing.contracts),
        "loss_per_contract_paise": str(int(sizing.loss_per_contract_paise)),
        "max_loss_paise": str(int(sizing.max_loss_paise)),
        "per_trade_limit_paise": str(int(per_trade_limit)),
    }

    if int(draft.max_loss_paise) > int(per_trade_limit):
        out.append(
            _fail(
                2,
                name,
                "OVER_PER_TRADE_LIMIT",
                f"You asked to risk {format_paise(draft.max_loss_paise, whole=True)}, "
                f"above your {format_paise(per_trade_limit, whole=True)} limit for one trade.",
                values=values,
            )
        )

    minimum_lot_loss = Paise(int(sizing.loss_per_contract_paise) * ctx.spec.min_size_contracts)
    if int(minimum_lot_loss) > int(per_trade_limit):
        out.append(
            _fail(
                2,
                name,
                "OVER_PER_TRADE_LIMIT",
                f"One contract risks {format_paise(minimum_lot_loss, whole=True)}, "
                f"above your {format_paise(per_trade_limit, whole=True)} limit.",
                values=values,
            )
        )
    elif sizing.contracts < ctx.spec.min_size_contracts:
        out.append(
            _fail(
                2,
                name,
                "BELOW_MIN_SIZE",
                f"{format_paise(draft.max_loss_paise, whole=True)} is not enough for "
                f"one contract of {ctx.spec.display_name}, which risks "
                f"{format_paise(sizing.loss_per_contract_paise, whole=True)}.",
                values=values,
            )
        )

    mandate = ctx.mandate
    if (
        mandate is not None
        and mandate.max_size_contracts is not None
        and draft.size_contracts > mandate.max_size_contracts
    ):
        out.append(
            _fail(
                2,
                name,
                "OUTSIDE_MANDATE_SIZE",
                f"{draft.size_contracts} contracts is more than the "
                f"{mandate.max_size_contracts} you allowed this strategy.",
                check_class="mandate",
                values=values,
            )
        )

    return out or [_pass(2, name, values=values)]


# ---------------------------------------------------------------------------
# check 3: leverage and the forced-close distance
# ---------------------------------------------------------------------------


def check_3_leverage(draft: IntentDraft, ctx: RiskContext) -> list[CheckResult]:
    """5x is the ceiling, and the forced close stays 3 stop distances away.

    The spec's review note asks for the minimum leverage margin allows as well,
    and for a block when no leverage fits both. That is ``NO_LEVERAGE_FITS``:
    the buffer wants leverage **low** and the margin check wants it **high**, and
    when the two windows do not overlap there is no trade to place at any size.
    """
    out: list[CheckResult] = []
    name = "leverage_and_forced_close"
    cap = min(MAX_LEVERAGE, ctx.limits.max_leverage, ctx.spec.max_leverage_venue)
    values = {"leverage": _shown(draft.leverage), "cap": _shown(cap)}

    if draft.leverage > cap or draft.leverage < 1:
        out.append(
            _fail(
                3,
                name,
                "LEVERAGE_ABOVE_CAP",
                f"{draft.leverage}x is outside your 1x to {cap}x range.",
                values=values,
            )
        )

    if draft.stop is not None and draft.stop != draft.entry:
        stop_distance = abs(draft.entry - draft.stop)
        liq = forced_close_price(draft, ctx, draft.leverage)
        liq_distance = abs(draft.entry - liq)
        values["margin_mode"] = draft.margin_mode
        values["liq_price"] = _shown(liq)
        values["liq_distance"] = _shown(liq_distance)
        values["stop_distance"] = _shown(stop_distance)

        if liq_distance < MONEY_CONTEXT.multiply(LIQ_STOP_MULTIPLE, stop_distance):
            suggestion = _highest_leverage_that_fits_the_buffer(draft, ctx, cap)
            if draft.margin_mode == "cross":
                # In cross the backing is the account, not the leverage, so no
                # other leverage moves the forced close and none is suggested.
                tail = " Make the stop tighter or the trade smaller."
            elif suggestion is not None:
                tail = f" Use {suggestion}x or less."
            else:
                tail = " No leverage keeps it far enough away."
            out.append(
                _fail(
                    3,
                    name,
                    "FORCED_CLOSE_TOO_NEAR",
                    f"At {draft.leverage}x a forced close sits nearer than three times "
                    f"your stop distance.{tail}",
                    values=values,
                )
            )

        if _no_leverage_fits(draft, ctx, cap):
            out.append(
                _fail(
                    3,
                    name,
                    "NO_LEVERAGE_FITS",
                    "At any leverage that keeps the forced close safely away, this trade "
                    "needs more free margin than you have, so risk less on it.",
                    values=values,
                )
            )

    mandate = ctx.mandate
    if (
        mandate is not None
        and mandate.max_leverage is not None
        and draft.leverage > mandate.max_leverage
    ):
        out.append(
            _fail(
                3,
                name,
                "OUTSIDE_MANDATE_LEVERAGE",
                f"{draft.leverage}x is more than the {mandate.max_leverage}x "
                "you allowed this strategy.",
                check_class="mandate",
                values=values,
            )
        )

    return out or [_pass(3, name, values=values)]


def cross_backing_for_draft(
    draft: IntentDraft, ctx: RiskContext, leverage: Decimal
) -> Paise | None:
    """What backs a cross position, or ``None`` when there is nothing to measure.

    Everything the account holds, less the margin other trades and in-flight
    orders have claimed, less the walled-off reserve; never below this
    position's own margin. See :func:`fortitude_engine.contracts.cross_backing_paise`.
    """
    if ctx.fx_rate is None or leverage <= 0 or draft.size_contracts <= 0:
        return None
    notional = notional_usd(
        price=draft.entry, contract_value=ctx.spec.contract_value, contracts=draft.size_contracts
    )
    own = _ceil_paise(initial_margin_usd(notional=notional, leverage=leverage), fx_rate=ctx.fx_rate)
    return cross_backing_paise(
        equity_paise=ctx.equity_paise,
        other_margin_paise=Paise(int(ctx.locked_margin_paise) + int(ctx.in_flight_margin_paise)),
        own_margin_paise=own,
        reserve_bps=ctx.cross_reserve_bps,
    )


def forced_close_price(draft: IntentDraft, ctx: RiskContext, leverage: Decimal) -> Decimal:
    """Where the forced close sits, for the draft's margin mode.

    One liquidation formula, parameterised on what backs the position. Isolated
    passes nothing and gets the formula as it always was. Cross passes the
    account's backing over the position's notional. With no size there is no
    notional to divide by, so cross falls back to isolated for that (unsized,
    already-blocked) draft.
    """
    ratio: Decimal | None = None
    if draft.margin_mode == "cross":
        backing = cross_backing_for_draft(draft, ctx, leverage)
        if backing is not None and ctx.fx_rate is not None:
            notional = notional_usd(
                price=draft.entry,
                contract_value=ctx.spec.contract_value,
                contracts=draft.size_contracts,
            )
            backing_usd = MONEY_CONTEXT.divide(
                Decimal(int(backing)), MONEY_CONTEXT.multiply(ctx.fx_rate, _HUNDRED)
            )
            ratio = backing_ratio(backing_usd=backing_usd, notional=notional)
    return liquidation_price(
        entry=draft.entry,
        leverage=leverage,
        maintenance_margin_fraction=ctx.spec.maintenance_margin_fraction,
        side=draft.side,
        backing_to_notional=ratio,
    )


def _buffer_fits(draft: IntentDraft, ctx: RiskContext, leverage: Decimal) -> bool:
    if draft.stop is None or draft.stop == draft.entry:
        return True
    stop_distance = abs(draft.entry - draft.stop)
    liq = forced_close_price(draft, ctx, leverage)
    return abs(draft.entry - liq) >= MONEY_CONTEXT.multiply(LIQ_STOP_MULTIPLE, stop_distance)


def _highest_leverage_that_fits_the_buffer(
    draft: IntentDraft, ctx: RiskContext, cap: Decimal
) -> int | None:
    for candidate in range(int(cap), 0, -1):
        if _buffer_fits(draft, ctx, Decimal(candidate)):
            return candidate
    return None


def _no_leverage_fits(draft: IntentDraft, ctx: RiskContext, cap: Decimal) -> bool:
    """Whole leverages only (1-5), which is what O1 offers."""
    for candidate in range(1, int(cap) + 1):
        leverage = Decimal(candidate)
        if _buffer_fits(draft, ctx, leverage) and not _margin_short(draft, ctx, leverage):
            return False
    return True


# ---------------------------------------------------------------------------
# check 4: margin with 20% spare of equity (D2)
# ---------------------------------------------------------------------------


def _required_margin_paise(draft: IntentDraft, ctx: RiskContext, leverage: Decimal) -> Paise | None:
    """This order's margin plus its entry-fee reserve, in paise."""
    if ctx.fx_rate is None or leverage <= 0:
        return None
    notional = notional_usd(
        price=draft.entry,
        contract_value=ctx.spec.contract_value,
        contracts=draft.size_contracts,
    )
    margin = initial_margin_usd(notional=notional, leverage=leverage)
    fee = fee_usd(notional=notional, rate=ctx.spec.taker_fee_rate)
    reserve = fee + gst_usd(fee)
    return _ceil_paise(margin + reserve, fx_rate=ctx.fx_rate)


def _margin_short(draft: IntentDraft, ctx: RiskContext, leverage: Decimal) -> bool:
    required = _required_margin_paise(draft, ctx, leverage)
    if required is None:
        return False
    free_after = (
        int(ctx.equity_paise)
        - int(ctx.locked_margin_paise)
        - int(ctx.in_flight_margin_paise)
        - int(required)
    )
    spare = int(bps_of(ctx.equity_paise, FREE_MARGIN_FRACTION_BPS))
    return free_after < spare


def check_4_margin(draft: IntentDraft, ctx: RiskContext) -> list[CheckResult]:
    """D2: 20% of the paper account's equity stays free after this order."""
    name = "margin_with_spare"
    required = _required_margin_paise(draft, ctx, draft.leverage)
    if required is None:
        return [_fail(4, name, "NO_FX", "Prices are paused.")]

    free_after = Paise(
        int(ctx.equity_paise)
        - int(ctx.locked_margin_paise)
        - int(ctx.in_flight_margin_paise)
        - int(required)
    )
    spare = bps_of(ctx.equity_paise, FREE_MARGIN_FRACTION_BPS)
    values = {
        "required_paise": str(int(required)),
        "free_after_paise": str(int(free_after)),
        "spare_required_paise": str(int(spare)),
        "equity_paise": str(int(ctx.equity_paise)),
    }

    if draft.margin_mode == "cross":
        # D2's spare, in cross. The floor is the same test, so cross cannot be
        # looser than isolated. What changes is what the spare *means*: with no
        # per-position allocation to be spare of, the 20% is walled off from the
        # forced close (check 3 backs a cross position with the free balance
        # *less* this reserve), so a forced close can never reach it.
        backing = cross_backing_for_draft(draft, ctx, draft.leverage)
        values["margin_mode"] = "cross"
        if backing is not None:
            values["cross_backing_paise"] = str(int(backing))

    if int(free_after) < int(spare):
        sentence = (
            f"You'd have {format_paise(free_after, whole=True)} free; you must keep "
            f"{format_paise(spare, whole=True)}, which is 20% of your account."
        )
        if draft.margin_mode == "cross":
            sentence += (
                " In cross mode the rest backs all your trades, so that 20% stays untouched."
            )
        return [_fail(4, name, "INSUFFICIENT_FREE_MARGIN", sentence, values=values)]
    return [_pass(4, name, values=values)]


# ---------------------------------------------------------------------------
# check 5: entry near mark, price fresh (D2)
# ---------------------------------------------------------------------------


def check_5_price(draft: IntentDraft, ctx: RiskContext) -> list[CheckResult]:
    """The band is marketable-only; freshness is not (R11)."""
    out: list[CheckResult] = []
    name = "entry_near_mark_and_price_fresh"
    age = ctx.mark_age_seconds
    values = {
        "mark": _shown(ctx.mark) if ctx.mark is not None else "",
        "mark_age_seconds": str(age) if age is not None else "",
        "stale_warning": "true" if age is not None and age > PRICE_WARN_SECONDS else "false",
        "marketable": "true" if draft.marketable else "false",
    }

    if ctx.mark is None or ctx.mark <= 0:
        out.append(_fail(5, name, "NO_MARK", "There is no price right now.", values=values))
    elif draft.marketable:
        drift = MONEY_CONTEXT.divide(abs(draft.entry - ctx.mark), ctx.mark)
        values["drift"] = _shown(drift)
        if drift > ENTRY_BAND:
            percent = MONEY_CONTEXT.multiply(drift, Decimal(100)).quantize(Decimal("0.1"))
            out.append(
                _fail(
                    5,
                    name,
                    "ENTRY_FAR_FROM_MARK",
                    f"The price moved {percent}% from your entry. Rebuild the trade.",
                    values=values,
                )
            )

    if age is None or age >= PRICE_BLOCK_SECONDS:
        shown = "unknown" if age is None else f"{age} s"
        out.append(
            _fail(
                5,
                name,
                "STALE_PRICE",
                f"The price is {shown} old, so trading is paused.",
                values=values,
            )
        )

    return out or [_pass(5, name, values=values)]


# ---------------------------------------------------------------------------
# check 6: duplicate signal
# ---------------------------------------------------------------------------


def check_6_duplicate(draft: IntentDraft, ctx: RiskContext) -> list[CheckResult]:
    name = "duplicate_signal"
    if ctx.duplicate_signal_order_id:
        return [
            _fail(
                6,
                name,
                "DUPLICATE_SIGNAL",
                f"This signal already placed order {ctx.duplicate_signal_order_id}.",
                values={"signal_key": draft.signal_key},
            )
        ]
    return [_pass(6, name, values={"signal_key": draft.signal_key})]


# ---------------------------------------------------------------------------
# check 7: loss budgets and stop-outs (D2)
# ---------------------------------------------------------------------------


def check_7_losses(draft: IntentDraft, ctx: RiskContext) -> list[CheckResult]:
    """Today's losses plus this trade's risk, the total limit, and the stop-outs.

    Unrealised losses count and gains do not offset them (spec, Discuss 2:
    Claude's default), because a paused owner with a losing position open has
    already lost the money in every sense that matters to a limit.
    """
    out: list[CheckResult] = []
    name = "loss_budgets_and_stopouts"

    at_risk = int(draft.max_loss_paise)
    today = int(ctx.realised_loss_today_paise) + int(ctx.unrealised_loss_paise)
    daily_limit = int(bps_of(ctx.limits.budget_paise, ctx.limits.daily_loss_bps))
    total_limit = int(bps_of(ctx.limits.budget_paise, ctx.limits.total_loss_bps))
    account_limit = int(bps_of(ctx.account_equity_paise, ctx.limits.account_daily_loss_bps))
    values = {
        "today_loss_paise": str(today),
        "at_risk_paise": str(at_risk),
        "daily_limit_paise": str(daily_limit),
        "total_limit_paise": str(total_limit),
        "account_limit_paise": str(account_limit),
        "stopouts_today": str(ctx.guard.stopouts_today),
    }

    # Each sentence says one true thing. "Paused" only when the budget is
    # already used up before this trade (then nothing can be placed today);
    # otherwise the trade is what would pass it, and the figures compared are
    # the ones quoted. `limit_reached` lets the engine rank a real pause ahead
    # of the per-trade limit, and a would-pass behind it.
    def rs(paise: int) -> str:
        return format_paise(Paise(paise), whole=True)

    def flagged(reached: bool) -> dict[str, str]:
        return {**values, "limit_reached": "true" if reached else "false"}

    if today + at_risk > daily_limit:
        reached = today >= daily_limit
        out.append(
            _fail(
                7,
                name,
                "DAILY_LOSS_LIMIT",
                f"Today's losses of {rs(today)} have reached your {rs(daily_limit)} daily "
                "limit. Paused until 05:30."
                if reached
                else f"That risks {rs(at_risk)}; with today's losses of {rs(today)} it would "
                f"pass your {rs(daily_limit)} daily limit.",
                values=flagged(reached),
            )
        )

    account_today = int(ctx.account_loss_today_paise)
    if account_today + at_risk > account_limit:
        reached = account_today >= account_limit
        out.append(
            _fail(
                7,
                name,
                "ACCOUNT_DAILY_LOSS_LIMIT",
                f"Your account is down {rs(account_today)} today, its {rs(account_limit)} "
                "limit. Everything is paused until 05:30."
                if reached
                else f"That risks {rs(at_risk)}; your account is down {rs(account_today)} "
                f"today, so it would pass the {rs(account_limit)} account limit.",
                values=flagged(reached),
            )
        )

    total = int(ctx.total_loss_paise)
    if total + at_risk > total_limit:
        reached = total >= total_limit
        out.append(
            _fail(
                7,
                name,
                "TOTAL_LOSS_LIMIT",
                f"Total losses of {rs(total)} have reached your {rs(total_limit)} total limit."
                if reached
                else f"That risks {rs(at_risk)}; with total losses of {rs(total)} it would "
                f"pass your {rs(total_limit)} total limit.",
                values=flagged(reached),
            )
        )

    if ctx.guard.stopouts_today >= ctx.limits.max_stopouts_per_day:
        out.append(
            _fail(
                7,
                name,
                "TOO_MANY_STOPOUTS",
                f"{ctx.guard.stopouts_today} stops today. New trades resume at 05:30.",
                values=values,
            )
        )

    return out or [_pass(7, name, values=values)]


# ---------------------------------------------------------------------------
# check 8: counts (the one approvable pair besides a mandate breach)
# ---------------------------------------------------------------------------


def check_8_counts(draft: IntentDraft, ctx: RiskContext) -> list[CheckResult]:
    out: list[CheckResult] = []
    name = "counts"
    values = {
        "open_positions": str(ctx.open_positions),
        "entries_today": str(ctx.entries_today),
        "max_open_positions": str(ctx.limits.max_open_positions),
        "max_trades_per_day": str(ctx.limits.max_trades_per_day),
    }

    if ctx.open_positions >= ctx.limits.max_open_positions:
        out.append(
            _fail(
                8,
                name,
                "TOO_MANY_OPEN_POSITIONS",
                f"You already have {ctx.open_positions} open positions, your limit.",
                check_class="mandate",
                values=values,
            )
        )
    if ctx.entries_today >= ctx.limits.max_trades_per_day:
        out.append(
            _fail(
                8,
                name,
                "TOO_MANY_TRADES_TODAY",
                f"You have placed {ctx.entries_today} trades today, your limit.",
                check_class="mandate",
                values=values,
            )
        )

    return out or [_pass(8, name, values=values)]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _pass(check: int, name: str, *, values: dict[str, str] | None = None) -> CheckResult:
    return CheckResult(check=check, name=name, passed=True, values=values or {})


def _fail(
    check: int,
    name: str,
    reason_code: str,
    message: str,
    *,
    check_class: str = "hard",
    values: dict[str, str] | None = None,
) -> CheckResult:
    return CheckResult(
        check=check,
        name=name,
        passed=False,
        reason_code=reason_code,
        check_class=check_class,  # type: ignore[arg-type]
        message=message,
        values=values or {},
    )


def _hhmm(moment: datetime) -> str:
    """``14:35`` in the trader's clock, for a cooldown sentence."""
    from fortitude_core.timeutil import to_ist

    return to_ist(moment).strftime("%H:%M")
