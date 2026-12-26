"""``check(draft, ctx, phase)`` — the one entry point to the risk engine.

Three properties the rest of Module 2 leans on:

**It is pure.** No clock, no database, no model. The same draft and context
always produce the same results and the same ``intent_digest``, which is what
``pre_send`` compares against ``card_build``.

**It never short-circuits.** Every check runs, every result is stored, and he is
shown exactly one sentence — the highest-priority one (spec, K3 step 2).

**It fails closed for entries and open for exits.** A stale price, an unknown
feed state or a missing risk context blocks a new entry (R11). A stop, a target
or a reduce-only close is never blocked by anything, which is why the exit path
returns before any check runs.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Final

from fortitude_core.audit import payload_hash
from fortitude_core.money import Paise, bps_of, format_paise
from fortitude_engine.risk.checks import (
    check_1_instrument,
    check_2_size,
    check_3_leverage,
    check_4_margin,
    check_5_price,
    check_6_duplicate,
    check_7_losses,
    check_8_counts,
    gates,
    size_the_trade,
)
from fortitude_engine.risk.types import (
    CheckResult,
    GuardState,
    IntentDraft,
    Phase,
    RiskContext,
    RiskDecision,
    StopMoveDraft,
)

__all__ = [
    "ENGINE_VERSION",
    "MESSAGE_PRIORITY",
    "STOP_MOVE_PRIORITY",
    "check",
    "check_stop_move",
    "intent_digest",
]

ENGINE_VERSION: Final = "module-2.1"

MESSAGE_PRIORITY: Final[tuple[str, ...]] = (
    # Spec, K3: STOPPED, hard loss limits (7), forced close (3), margin (4),
    # size (2), instrument (1), price (5), duplicate (6), counts (8). The gates
    # other than STOPPED sit with it, because none of them is a limit he can
    # act on — they say the system is not in a state to trade.
    #
    # One refinement, from user testing (19 Nov 2026): a loss limit means two
    # different things. Already reached ("...:reached"), trading really is
    # paused, and that outranks everything below. Only passed *by this trade*,
    # the cause he can act on is his own per-trade limit, which a Rs 5,000 risk
    # on a Rs 500 limit breaks first - so the per-trade limit (and the stop it
    # is sized from) comes before the would-pass budgets and before forced close
    # and margin, which an oversized trade fails only as a consequence.
    "STOPPED",
    "NO_RISK_CONTEXT",
    "LIMITS_EXPIRED",
    "FEED_UNKNOWN",
    "NO_FX",
    "ROBUSTNESS_GATE_NOT_PASSED",
    "ACCOUNT_DAILY_LOSS_LIMIT:reached",
    "TOTAL_LOSS_LIMIT:reached",
    "DAILY_LOSS_LIMIT:reached",
    "TOO_MANY_STOPOUTS",
    "NO_STOP",
    "OVER_PER_TRADE_LIMIT",
    "ACCOUNT_DAILY_LOSS_LIMIT",
    "TOTAL_LOSS_LIMIT",
    "DAILY_LOSS_LIMIT",
    "NO_LEVERAGE_FITS",
    "FORCED_CLOSE_TOO_NEAR",
    "LEVERAGE_ABOVE_CAP",
    "OUTSIDE_MANDATE_LEVERAGE",
    "INSUFFICIENT_FREE_MARGIN",
    "BELOW_MIN_SIZE",
    "OUTSIDE_MANDATE_SIZE",
    "NOT_LISTED",
    "MARKET_SHUT",
    "FOREIGN_POSITION",
    "WRONG_OWNER",
    "COOLDOWN_ACTIVE",
    "OUTSIDE_MANDATE_INSTRUMENT",
    "NO_MARK",
    "STALE_PRICE",
    "ENTRY_FAR_FROM_MARK",
    "DUPLICATE_SIGNAL",
    "TOO_MANY_OPEN_POSITIONS",
    "TOO_MANY_TRADES_TODAY",
)

_APPROVABLE_CODES: Final[frozenset[str]] = frozenset(
    {
        # D2, exactly: a trade outside a mandate guardrail, or over the
        # per-strategy counts. Nothing else. Adding to this set weakens a rule,
        # so it is a decision for the owner, not a convenience.
        "OUTSIDE_MANDATE_INSTRUMENT",
        "OUTSIDE_MANDATE_SIZE",
        "OUTSIDE_MANDATE_LEVERAGE",
        "TOO_MANY_OPEN_POSITIONS",
        "TOO_MANY_TRADES_TODAY",
    }
)


def intent_digest(draft: IntentDraft) -> bytes:
    """A sha256 of the intent, so ``pre_send`` can prove it is the same trade."""
    fields: dict[str, object] = {
        "user_id": str(draft.user_id),
        "instrument_id": str(draft.instrument_id),
        "side": draft.side,
        "order_type": draft.order_type,
        "entry": str(draft.entry),
        "stop": str(draft.stop) if draft.stop is not None else None,
        "target": str(draft.target) if draft.target is not None else None,
        "size_contracts": draft.size_contracts,
        "leverage": str(draft.leverage),
        "max_loss_paise": int(draft.max_loss_paise),
        "signal_key": draft.signal_key,
        "owner_kind": draft.owner_kind,
        "owner_id": str(draft.owner_id) if draft.owner_id else None,
        "hold_days": str(draft.hold_days),
        "marketable": draft.marketable,
        "is_exit": draft.is_exit,
    }
    if draft.margin_mode != "isolated":
        # Only when it differs, so every isolated digest is the one it always was.
        fields["margin_mode"] = draft.margin_mode
    return payload_hash(fields)


def check(draft: IntentDraft, ctx: RiskContext | None, phase: Phase) -> RiskDecision:
    """Run every check and return one decision.

    ``ctx`` is ``None`` when the engine could not assemble a context. For an
    entry that is a block (R11). For an exit it is not: refusing to close a
    position because a limit row could not be read is the one failure mode
    worse than closing it.
    """
    digest = intent_digest(draft)

    if draft.is_exit:
        return RiskDecision(
            passed=True,
            phase=phase,
            results=(
                CheckResult(
                    check=0,
                    name="exit_is_never_blocked",
                    passed=True,
                    values={"rule": "R11"},
                ),
            ),
            intent_digest=digest,
            engine_version=ENGINE_VERSION,
        )

    if ctx is None:
        return RiskDecision(
            passed=False,
            phase=phase,
            results=(
                CheckResult(
                    check=0,
                    name="gates",
                    passed=False,
                    reason_code="NO_RISK_CONTEXT",
                    message="We could not check your limits, so this trade is on hold.",
                ),
            ),
            intent_digest=digest,
            engine_version=ENGINE_VERSION,
            message="We could not check your limits, so this trade is on hold.",
        )

    sizing = size_the_trade(draft, ctx)

    results: list[CheckResult] = []
    results += gates(draft, ctx)
    results += check_1_instrument(draft, ctx)
    results += check_2_size(draft, ctx, sizing)
    results += check_3_leverage(draft, ctx)
    results += check_4_margin(draft, ctx)
    results += check_5_price(draft, ctx)
    results += check_6_duplicate(draft, ctx)
    results += check_7_losses(draft, ctx)
    results += check_8_counts(draft, ctx)

    blocking = [result for result in results if not result.passed]
    passed = not blocking

    return RiskDecision(
        passed=passed,
        phase=phase,
        results=tuple(results),
        intent_digest=digest,
        engine_version=ENGINE_VERSION,
        message=_highest_priority_message(blocking),
        approvable=_approvable(blocking),
        sized_contracts=sizing.contracts if sizing else None,
        max_loss_paise=sizing.max_loss_paise if sizing else None,
    )


def _rank(code: str | None) -> int:
    if code is None:
        return len(MESSAGE_PRIORITY)
    try:
        return MESSAGE_PRIORITY.index(code)
    except ValueError:  # pragma: no cover - a new code without a rank
        return len(MESSAGE_PRIORITY)


def _rank_result(result: CheckResult) -> int:
    """A result's place in :data:`MESSAGE_PRIORITY`; a reached loss limit ranks as such."""
    code = result.reason_code
    if code is not None and result.values.get("limit_reached") == "true":
        return _rank(f"{code}:reached")
    return _rank(code)


def _highest_priority_message(blocking: list[CheckResult]) -> str | None:
    if not blocking:
        return None
    best = min(blocking, key=_rank_result)
    return best.message


def _approvable(blocking: list[CheckResult]) -> bool:
    """One-off confirm only when **every** block is a mandate-class one (D2).

    A single hard block beside an approvable one makes the whole thing a hard
    block. The alternative — approving the mandate part and leaving the hard
    part — is how a rule becomes a suggestion.
    """
    if not blocking:
        return False
    return all(
        result.check_class == "mandate" and result.reason_code in _APPROVABLE_CODES
        for result in blocking
    )


# ---------------------------------------------------------------------------
# a stop move (rule 5 on an order change)
# ---------------------------------------------------------------------------

#: The order a stop-move refusal is explained in. The per-trade limit comes
#: before the day's budgets: it is the limit he set for *this* trade.
STOP_MOVE_PRIORITY: Final[tuple[str, ...]] = (
    "STOPPED",
    "NO_RISK_CONTEXT",
    "LIMITS_EXPIRED",
    "FEED_UNKNOWN",
    "NO_FX",
    "NO_MARK",
    "STALE_PRICE",
    "OVER_PER_TRADE_LIMIT",
    "DAILY_LOSS_LIMIT",
    "ACCOUNT_DAILY_LOSS_LIMIT",
    "TOTAL_LOSS_LIMIT",
)

_ONLY_CLOSER: Final = "so the stop can only move closer to the price for now."

#: The gate and freshness sentences, said for a stop rather than a new trade.
_STOP_GATE_MESSAGES: Final[dict[str, str]] = {
    "STOPPED": f"Everything is stopped, {_ONLY_CLOSER}",
    "LIMITS_EXPIRED": f"Your limits ended, {_ONLY_CLOSER}",
    "FEED_UNKNOWN": f"Prices are paused, {_ONLY_CLOSER}",
    "NO_FX": f"Prices are paused, {_ONLY_CLOSER}",
    "ROBUSTNESS_GATE_NOT_PASSED": f"This strategy has not passed its checks, {_ONLY_CLOSER}",
    "NO_MARK": f"There is no price right now, {_ONLY_CLOSER}",
    "STALE_PRICE": f"The price is too old, {_ONLY_CLOSER}",
}

#: Check 7's stop-out count is the revenge guard on *new* trades; this
#: position is already open, so a stop move does not answer to it.
_NOT_FOR_A_STOP_MOVE: Final = frozenset({"TOO_MANY_STOPOUTS"})


def _move_digest(move: StopMoveDraft) -> bytes:
    return payload_hash(
        {
            "kind": "stop_move",
            "user_id": str(move.user_id),
            "instrument_id": str(move.instrument_id),
            "side": move.side,
            "previous_stop": str(move.previous_stop) if move.previous_stop is not None else None,
            "new_stop": str(move.new_stop),
            "new_loss_paise": int(move.new_loss_paise) if move.new_loss_paise is not None else None,
        }
    )


def _rupees(paise: int) -> str:
    return format_paise(Paise(paise), whole=True)


def check_stop_move(move: StopMoveDraft, ctx: RiskContext | None, phase: Phase) -> RiskDecision:
    """Run the risk engine on a stop he wants to move. Pure, like :func:`check`.

    **Closer to the price never blocks** (rule 11): it lowers the loss at the
    stop, so it passes before any limit or gate is read - STOP engaged, a stale
    price and a missing context included.

    **Further from the price** is a bigger bet on the same trade, so it answers
    to what an entry answers to, on the loss code computed from the new stop
    (``move.new_loss_paise``, the Positions screen's own figure):

    - the gates (check 0) and the price's freshness (check 5 for a resting
      order: no entry band), reused as they are, said for a stop;
    - the per-trade limit, check 2's ``per_trade_loss_bps`` of budget;
    - the daily, account and total budgets: check 7 itself, with the new loss
      as the amount at risk. The caller leaves this position's own open loss
      out of ``ctx.unrealised_loss_paise``, because the loss at the new stop
      already includes it.

    Counts, duplicates, market hours, leverage and margin are about opening a
    position and are not re-run. A stop locking in a gain counts as zero risk,
    as check 7 never lets a gain offset a loss.
    """
    digest = _move_digest(move)

    if not move.widens:
        return RiskDecision(
            passed=True,
            phase=phase,
            results=(
                CheckResult(
                    check=0,
                    name="stop_closer_never_blocked",
                    passed=True,
                    values={"rule": "R11", "new_stop": str(move.new_stop)},
                ),
            ),
            intent_digest=digest,
            engine_version=ENGINE_VERSION,
        )

    if ctx is None:
        message = "We could not check your limits, so the stop stays where it was."
        return RiskDecision(
            passed=False,
            phase=phase,
            results=(
                CheckResult(
                    check=0,
                    name="gates",
                    passed=False,
                    reason_code="NO_RISK_CONTEXT",
                    message=message,
                ),
            ),
            intent_digest=digest,
            engine_version=ENGINE_VERSION,
            message=message,
        )

    at_risk = max(0, int(move.new_loss_paise)) if move.new_loss_paise is not None else None
    if at_risk is None:
        # No loss figure is no figure to judge a bigger bet by (rule 11).
        ctx = replace(ctx, fx_rate=None)
    draft = IntentDraft(
        user_id=move.user_id,
        instrument_id=move.instrument_id,
        side=move.side,
        order_type="stop_limit",
        entry=ctx.mark if ctx.mark is not None else move.new_stop,
        stop=move.new_stop,
        size_contracts=0,
        leverage=Decimal(1),
        max_loss_paise=Paise(at_risk or 0),
        signal_key=f"stop_move:{move.instrument_id}",
        marketable=False,
        trade_card_id=move.trade_card_id,
    )

    results: list[CheckResult] = []
    results += [_for_a_stop(r) for r in gates(draft, ctx)]
    results += [_for_a_stop(r) for r in check_5_price(draft, ctx)]

    if at_risk is not None:
        per_trade_limit = int(bps_of(ctx.limits.budget_paise, ctx.limits.per_trade_loss_bps))
        values = {
            "previous_loss_paise": str(int(move.previous_loss_paise))
            if move.previous_loss_paise is not None
            else "",
            "new_loss_paise": str(at_risk),
            "per_trade_limit_paise": str(per_trade_limit),
        }
        over = at_risk > per_trade_limit
        results.append(
            CheckResult(
                check=2,
                name="size_and_per_trade_limit",
                passed=not over,
                reason_code="OVER_PER_TRADE_LIMIT" if over else None,
                message=(
                    f"That stop would risk {_rupees(at_risk)} on this trade; "
                    f"your limit is {_rupees(per_trade_limit)}."
                )
                if over
                else None,
                values=values,
            )
        )
        budgets = [
            r for r in check_7_losses(draft, ctx) if r.reason_code not in _NOT_FOR_A_STOP_MOVE
        ]
        failing = [r for r in budgets if not r.passed]
        if failing:
            results += [_budget_sentence(r, at_risk) for r in failing]
        else:
            seven = check_7_losses(draft, replace(ctx, guard=GuardState()))
            results.append(replace(seven[0], passed=True, reason_code=None, message=None))

    blocking = [r for r in results if not r.passed]
    return RiskDecision(
        passed=not blocking,
        phase=phase,
        results=tuple(results),
        intent_digest=digest,
        engine_version=ENGINE_VERSION,
        message=_first_by(blocking, STOP_MOVE_PRIORITY),
        max_loss_paise=Paise(at_risk) if at_risk is not None else None,
    )


def _for_a_stop(result: CheckResult) -> CheckResult:
    """A gate or freshness result, its sentence said for a stop move."""
    if result.passed or result.reason_code not in _STOP_GATE_MESSAGES:
        return result
    return replace(result, message=_STOP_GATE_MESSAGES[str(result.reason_code)])


def _budget_sentence(result: CheckResult, at_risk: int) -> CheckResult:
    """Check 7's verdict said for a stop move: the figure compared, the limit, no pause.

    Check 7's own sentences describe a new trade ("Paused until 05:30"); for a
    refused stop move nothing is paused and the old stop stays.
    """
    v = result.values
    risk = _rupees(at_risk)
    if result.reason_code == "DAILY_LOSS_LIMIT":
        text = (
            f"That stop would risk {risk}; with today's losses of "
            f"{_rupees(int(v['today_loss_paise']))} that passes your "
            f"{_rupees(int(v['daily_limit_paise']))} daily limit."
        )
    elif result.reason_code == "ACCOUNT_DAILY_LOSS_LIMIT":
        text = (
            f"That stop would risk {risk}; that passes your account's "
            f"{_rupees(int(v['account_limit_paise']))} limit for today."
        )
    else:  # TOTAL_LOSS_LIMIT
        text = (
            f"That stop would risk {risk}; that passes your "
            f"{_rupees(int(v['total_limit_paise']))} total loss limit."
        )
    return replace(result, message=text)


def _first_by(blocking: list[CheckResult], order: tuple[str, ...]) -> str | None:
    if not blocking:
        return None

    def rank(r: CheckResult) -> int:
        code = r.reason_code or ""
        return order.index(code) if code in order else len(order)

    return min(blocking, key=rank).message
