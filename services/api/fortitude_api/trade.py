"""Shaping the engine's trade results into the response models.

No arithmetic on money happens here: every figure arrives computed, rounded the
right way and bounded, and is only re-expressed (a ``Decimal`` as a plain digit
string, a check result as a ``CheckOut``). The sentences come from
``trade_copy`` and from the risk engine's own messages.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from math import ceil
from typing import Literal
from uuid import UUID

from fortitude_api import trade_copy
from fortitude_api.context import ServiceError
from fortitude_api.schemas_trade import (
    AccountOut,
    CandleOut,
    CandlesOut,
    CardOut,
    CheckOut,
    CloseAllOut,
    ClosePositionPreviewOut,
    ClosePreviewOut,
    DetailRow,
    EntryCancelledOut,
    HaltedOwnerOut,
    InstrumentOut,
    LeverageContextOut,
    LeverageLevelOut,
    MarginModeOut,
    OrderOut,
    OrderPlacedOut,
    PastDaysOut,
    PositionClosedOut,
    PositionOut,
    PositionsOut,
    ResumedOut,
    SizedCardOut,
    SizingChoicesOut,
    StopMovedOut,
    StopOddsOut,
    StopPreviewOut,
    StopReceiptOut,
    StopStateOut,
)
from fortitude_core.money import Paise, decimal_str, format_paise
from fortitude_core.timeutil import format_ist
from fortitude_engine.contracts import usd_to_paise
from fortitude_engine.risk.stoprisk import at_risk_if_all_stops_hit_paise
from fortitude_engine.risk.types import CheckResult
from fortitude_engine.trading.models import (
    AccountView,
    CandlesResult,
    CardResult,
    CloseAllOutcome,
    ClosePositionPreview,
    ClosePreviewView,
    EntryCancelled,
    InstrumentView,
    LeverageContext,
    OrderView,
    PlaceResult,
    PositionClosed,
    PositionView,
    ResumedView,
    SizedCard,
    StopMoved,
    StopPreview,
    StopReceiptView,
    StopStateView,
    TradeRefusal,
)
from fortitude_engine.trading.stopodds import StopOdds

__all__ = [
    "account_out",
    "candles_out",
    "card_out",
    "instrument_out",
    "leverage_context_out",
    "order_out",
    "parse_card_id",
    "placed_out",
    "position_out",
    "positions_out",
    "refusal_to_error",
    "sized_card_out",
    "stop_odds_out",
    "stop_preview_out",
]


def _d(value: Decimal | None) -> str | None:
    return None if value is None else decimal_str(value)


def _whole_against(paise: int) -> str:
    """A result in whole rupees, rounded against him: -Rs 589.37 says -Rs 590.

    A tester saw "-Rs 589.37" in a stop sentence. Every figure he acts on is
    whole rupees on screen, and a loss is never shown smaller than it is (R10),
    so the paise are floored: a loss grows to the rupee, a gain shrinks to it.
    """
    return format_paise(Paise((int(paise) // 100) * 100), whole=True)


def _ds(value: Decimal) -> str:
    return decimal_str(value)


def refusal_to_error(refusal: TradeRefusal) -> ServiceError:
    return ServiceError(refusal.status, refusal.message, code=refusal.code.lower())


def _shut_note(next_open: datetime | None) -> str:
    if next_open is None:
        return "Shut for new trades."
    return f"{trade_copy.NEXT_OPEN_PREFIX} {format_ist(next_open)}"


def instrument_out(v: InstrumentView) -> InstrumentOut:
    return InstrumentOut(
        symbol=v.symbol,
        display_name=v.display_name,
        contract_value=_ds(v.contract_value),
        tick_size=_ds(v.tick_size),
        min_size_contracts=v.min_size_contracts,
        taker_fee_rate=_ds(v.taker_fee_rate),
        maker_fee_rate=_ds(v.maker_fee_rate),
        max_leverage=int(v.max_leverage),
        funding_interval_hours=v.funding_interval_hours,
        market_hours_profile=v.market_hours_profile,  # type: ignore[arg-type]
        market_open=v.market_open,
        next_open_at=v.next_open_utc,
        next_close_at=v.next_close_utc,
        shut_note=None if v.market_open else _shut_note(v.next_open_utc),
        mark=_d(v.mark),
        mark_age_seconds=v.mark_age_seconds,
        funding_rate=_d(v.funding_rate),
        mark_paise=v.mark_paise,
        note=v.note,
        unit=v.unit,
        contract_unit=v.contract_unit,
    )


def candles_out(r: CandlesResult) -> CandlesOut:
    return CandlesOut(
        symbol=r.symbol,
        interval=r.interval,  # type: ignore[arg-type]
        range=r.range,  # type: ignore[arg-type]
        status=r.status,
        note=None if r.status == "ok" else trade_copy.NO_CANDLES,
        candles=[
            CandleOut(
                time=c.ts,
                open=_ds(c.open),
                high=_ds(c.high),
                low=_ds(c.low),
                close=_ds(c.close),
                volume=_ds(c.volume),
            )
            for c in r.candles
        ],
    )


def stop_odds_out(symbol: str, r: StopOdds) -> StopOddsOut:
    message = (
        None
        if r.status == "ok"
        else trade_copy.ODDS_REASONS.get(r.reason or "", trade_copy.ODDS_NO_HISTORY)
    )
    return StopOddsOut(
        symbol=symbol,
        status=r.status,
        stop_pct=_ds(r.stop_pct),
        days_requested=r.days_requested,
        days_found=r.days_found,
        hit_long=r.hit_long,
        hit_short=r.hit_short,
        message=message,
        source=r.source,
    )


def _check_out(c: CheckResult) -> CheckOut:
    return CheckOut(
        id=c.check,
        name=c.name,
        passed=c.passed,
        reason=None if c.passed else c.message,
        hard=c.check_class == "hard",
    )


_MODE_TITLE = {"isolated": trade_copy.ISOLATED_TITLE, "cross": trade_copy.CROSS_TITLE}


def _pct(value: Decimal) -> str:
    """A percentage for a sentence: one place, a trailing .0 dropped."""
    shown = f"{value.quantize(Decimal('0.1')):f}"
    return shown[:-2] if shown.endswith(".0") else shown


def _entry_note(r: CardResult, entry: str) -> str | None:
    if r.order_type != "limit":
        return None
    template = trade_copy.ENTRY_RESTS if r.rests else trade_copy.ENTRY_FILLS_NOW
    return template.format(entry=entry)


def leverage_context_out(r: LeverageContext) -> LeverageContextOut:
    levels = [
        LeverageLevelOut(
            level=v.level,
            margin_paise=v.margin_paise,
            forced_close_pct=_ds(v.forced_close_pct),
            allowed=v.allowed,
            reason=v.reason,
            is_default=v.is_default,
        )
        for v in r.levels
    ]
    return LeverageContextOut(
        symbol=r.symbol,
        side=r.side,
        margin_mode=r.margin_mode,
        contracts=r.contracts,
        levels=levels,
        # The trade's own cause (the per-trade limit) when there is one; the
        # buffer sentence only when the leverage really is the reason.
        blocked=None
        if any(v.allowed for v in r.levels)
        else (r.blocked or trade_copy.LEVERAGE_ALL_BLOCKED),
    )


def account_out(v: AccountView) -> AccountOut:
    return AccountOut(
        starting_paise=v.starting_paise,
        balance_paise=v.balance_paise,
        unrealised_paise=v.unrealised_paise,
        equity_paise=v.equity_paise,
        locked_margin_paise=v.locked_margin_paise,
        free_paise=v.free_paise,
        open_positions=v.open_positions,
    )


def card_out(r: CardResult, now: datetime) -> CardOut:
    f = r.figures
    way = "up" if r.side == "long" else "down"
    line = trade_copy.SAFETY_LINE_LONG if r.side == "long" else trade_copy.SAFETY_LINE_SHORT
    details = [
        DetailRow(key="Contracts", value=str(f.contracts)),
        DetailRow(key="Leverage", value=f"{int(f.leverage)}x"),
        DetailRow(key="Entry", value=_ds(f.entry)),
        DetailRow(key="Stop", value=_ds(f.stop)),
        DetailRow(key="Margin held", paise=int(f.margin_paise)),
        DetailRow(key="Entry fee", paise=int(f.entry_fee_paise)),
        DetailRow(key="Exit fee at the stop", paise=int(f.exit_fee_paise)),
        DetailRow(key="GST on fees", paise=int(f.gst_paise)),
        DetailRow(
            key="Funding rate",
            value=f"{_ds(f.funding_rate)} every {f.funding_interval_hours} hours",
        ),
        DetailRow(key="Forced close price", value=_ds(f.liquidation_price)),
    ]
    details.append(DetailRow(key="Margin mode", value=_MODE_TITLE[f.margin_mode]))
    if f.target is not None:
        details.insert(4, DetailRow(key="Target", value=_ds(f.target)))
    return CardOut(
        card_id=None if r.card_id is None else str(r.card_id),
        symbol=r.symbol,
        side=r.side,
        title=f"{r.display_name}, {way}",
        contracts=f.contracts,
        leverage=int(f.leverage),
        leverage_chosen_by_code=r.leverage_chosen_by_code,
        margin_mode=f.margin_mode,
        order_type=r.order_type,
        rests=r.rests,
        entry_note=_entry_note(r, _ds(f.entry)),
        margin_modes=[
            MarginModeOut(
                mode="isolated",
                title=trade_copy.ISOLATED_TITLE,
                summary=trade_copy.ISOLATED_SUMMARY,
                forced_close_pct=_ds(f.forced_close_pct_isolated),
                forced_close_can_cost_paise=int(f.backing_paise_isolated),
            ),
            MarginModeOut(
                mode="cross",
                title=trade_copy.CROSS_TITLE,
                summary=trade_copy.CROSS_SUMMARY,
                forced_close_pct=_ds(f.forced_close_pct_cross),
                forced_close_can_cost_paise=int(f.backing_paise_cross),
            ),
        ],
        same_in_both=trade_copy.SAME_IN_BOTH_MODES,
        max_loss_paise=int(f.max_loss_paise),
        requested_max_loss_paise=r.asked_loss_paise,
        nearest_size=r.nearest_size,
        target_gain_paise=int(f.target_gain_paise),
        funding_per_day_paise=int(f.funding_per_day_paise),
        margin_paise=int(f.margin_paise),
        entry=_ds(f.entry),
        stop=_ds(f.stop),
        target=_d(f.target),
        entry_paise=int(usd_to_paise(f.entry, fx_rate=f.fx_rate)),
        stop_paise=int(usd_to_paise(f.stop, fx_rate=f.fx_rate)),
        target_paise=(None if f.target is None else int(usd_to_paise(f.target, fx_rate=f.fx_rate))),
        liquidation_price=_ds(f.liquidation_price),
        safety_line=line.format(forced=_pct(f.forced_close_pct), stop=_pct(f.stop_pct)),
        gap_warning=trade_copy.GAP_WARNING if r.gap_close_at is not None else None,
        why=trade_copy.WHY_MANUAL.format(name=r.display_name, way=way, stop=_pct(f.stop_pct)),
        checks=[_check_out(c) for c in r.checks],
        allowed=r.allowed,
        approvable=r.approvable,
        block_reason=r.block_message,
        details=details,
        expires_at=r.expires_at,
        expires_in_seconds=max(0, ceil((r.expires_at - now).total_seconds())),
    )


def placed_out(r: PlaceResult) -> OrderPlacedOut:
    """The reply to a placed order, with one true sentence about its stop.

    ``stop_status``: ``in_place`` once the entry filled and its stop is
    confirmed; ``after_fill`` while the entry rests unfilled (the stop does not
    exist until it fills); ``not_confirmed`` when it filled but the stop is not
    confirmed yet. ``None`` when nothing was placed.
    """
    status: Literal["in_place", "after_fill", "not_confirmed"] | None
    if not r.placed:
        status, message = None, r.block_message or trade_copy.NOT_PLACED
    elif r.protected:
        status, message = "in_place", trade_copy.PLACED
    elif r.filled_contracts == 0:
        status, message = "after_fill", trade_copy.PLACED_RESTING
    else:
        status, message = "not_confirmed", trade_copy.PLACED_STOP_PENDING
    return OrderPlacedOut(
        card_id=str(r.card_id),
        margin_mode=r.margin_mode,
        placed=r.placed,
        stop_status=status,
        message=message,
        reason_code=r.reason_code,
        block_reason=None if r.placed else r.block_message,
        entry_order_id=r.entry_order_id,
        stop_order_id=r.stop_order_id,
        target_order_id=r.target_order_id,
        protected=r.protected,
        filled_contracts=r.filled_contracts,
        average_entry=_d(r.average_entry),
        checks=[_check_out(c) for c in r.checks],
    )


def position_out(v: PositionView) -> PositionOut:
    return PositionOut(
        symbol=v.symbol,
        display_name=v.display_name,
        side=v.side,
        contracts=v.contracts,
        average_entry=_ds(v.average_entry),
        mark=_d(v.mark),
        mark_age_seconds=v.mark_age_seconds,
        unrealised_paise=v.unrealised_paise,
        realised_paise=v.realised_paise,
        leverage=None if v.leverage is None else int(v.leverage),
        margin_paise=v.margin_paise,
        liquidation_price=_d(v.liquidation_price),
        margin_mode=v.margin_mode,
        stop_price=_d(v.stop_price),
        target_price=_d(v.target_price),
        protected=v.protected,
        opened_at=v.opened_at,
        loss_at_stop_paise=v.loss_at_stop_paise,
        distance_to_stop_paise=v.distance_to_stop_paise,
        gain_at_target_paise=v.gain_at_target_paise,
    )


def positions_out(rows: list[PositionView]) -> PositionsOut:
    """Every open position, and what the account loses if all their stops fill.

    The total is the engine's :func:`at_risk_if_all_stops_hit_paise` over the
    engine's per-position figures: the api adds nothing of its own (rule 3's
    "every number comes from code" means the engine's code, once).
    """
    total = at_risk_if_all_stops_hit_paise(r.loss_at_stop_paise for r in rows)
    return PositionsOut(
        positions=[position_out(r) for r in rows],
        at_risk_if_all_stops_hit_paise=None if total is None else int(total),
    )


def order_out(v: OrderView) -> OrderOut:
    return OrderOut(
        order_id=v.client_order_id,
        symbol=v.symbol,
        display_name=v.display_name,
        role=v.role,  # type: ignore[arg-type]
        side=v.side,
        order_type=v.order_type,
        size_contracts=v.size_contracts,
        filled_contracts=v.filled_contracts,
        limit_price=_d(v.limit_price),
        stop_price=_d(v.stop_price),
        state=v.state,
        state_reason=v.state_reason,
        created_at=v.created_at,
    )


def parse_card_id(raw: str) -> UUID:
    try:
        return UUID(raw)
    except ValueError as bad:
        raise ServiceError(422, "That trade card id is not valid.", code="bad_card_id") from bad


# --- STOP (S26, K5) ---------------------------------------------------------


def _trades(n: int) -> str:
    return "trade" if n == 1 else "trades"


def stop_receipt_out(v: StopReceiptView) -> StopReceiptOut:
    """The receipt, worded. Rule 1: what he keeps is said in trades, not ids."""
    if v.repeat:
        message = trade_copy.STOP_ALREADY
    elif v.nothing_was_running:
        message = trade_copy.STOP_NOTHING_RUNNING
    else:
        message = trade_copy.STOP_DONE
    kept = (
        trade_copy.STOP_KEEPS_STOPS.format(
            n=v.positions_kept,
            trades=_trades(v.positions_kept),
            verb="keeps" if v.positions_kept == 1 else "keep",
            poss="its" if v.positions_kept == 1 else "their",
        )
        if v.positions_kept
        else None
    )
    return StopReceiptOut(
        engaged_at=v.engaged_at,
        halted=[HaltedOwnerOut(kind=o.kind, owner_id=str(o.owner_id), was=o.was) for o in v.halted],
        cancelled_entries=list(v.cancelled_entries),
        cancelled_cards=list(v.cancelled_cards),
        kept_stops=list(v.kept_stops),
        positions_kept=v.positions_kept,
        elapsed_ms=v.elapsed_ms,
        repeat=v.repeat,
        message=message,
        kept_message=kept,
    )


def stop_state_out(v: StopStateView) -> StopStateOut:
    message: str | None = None
    if v.by_platform:
        # Z1: his own screen says Fortitude paused it, never why. The reason on
        # the row is ours and can name an incident.
        message = trade_copy.STOP_BY_PLATFORM
    elif v.stopped:
        message = trade_copy.STOP_DONE
    return StopStateOut(
        stopped=v.stopped,
        by_platform=v.by_platform,
        message=message,
        receipt=stop_receipt_out(v.receipt) if v.receipt else None,
    )


def resumed_out(v: ResumedView) -> ResumedOut:
    return ResumedOut(
        resumed=v.resumed,
        owner_id=str(v.owner_id) if v.owner_id else None,
        still_halted=v.still_halted,
        message=trade_copy.RESUMED_USER if v.resumed == "user" else trade_copy.RESUMED_OWNER,
    )


def close_preview_out(v: ClosePreviewView) -> ClosePreviewOut:
    """The figure he is about to confirm, or the plain reason there is none."""
    if v.blocked == "stale_price":
        message = trade_copy.CLOSE_ALL_STALE_PRICE
    elif v.blocked == "no_book":
        message = trade_copy.CLOSE_ALL_NO_BOOK
    elif not v.per_position:
        message = trade_copy.CLOSE_ALL_NOTHING
    else:
        message = trade_copy.CLOSE_ALL_CONFIRM.format(result=format_paise(Paise(v.result_paise)))
    confirmable = v.blocked is None and bool(v.per_position)
    return ClosePreviewOut(
        token=str(v.token) if confirmable else None,
        issued_at=v.issued_at,
        expires_at=v.expires_at,
        result_paise=v.result_paise,
        per_position=[DetailRow(key=name, paise=paise) for name, paise in v.per_position],
        blocked=v.blocked,
        message=message,
    )


def close_all_out(v: CloseAllOutcome) -> CloseAllOut:
    return CloseAllOut(
        positions_closed=v.positions_closed,
        result_paise=v.result_paise,
        message=trade_copy.CLOSE_ALL_DONE.format(
            n=v.positions_closed,
            trades=_trades(v.positions_closed),
            result=format_paise(Paise(v.result_paise)),
        ),
    )


def parse_owner_id(raw: str | None) -> UUID | None:
    if raw is None:
        return None
    try:
        return UUID(raw)
    except ValueError:
        raise ServiceError(404, trade_copy.NOT_HALTED, code="not_halted") from None


def parse_token(raw: str) -> UUID:
    """A token we did not issue is the same answer as one that expired."""
    try:
        return UUID(raw)
    except ValueError:
        raise ServiceError(409, trade_copy.CLOSE_ALL_MOVED, code="close_all_stale") from None


# --- one position's exits (S25, O6) -----------------------------------------


def close_one_preview_out(v: ClosePositionPreview) -> ClosePositionPreviewOut:
    """The rupee result first (rule 1); its age said, never obeyed (rule 11)."""
    if v.result_paise is None:
        message = trade_copy.CLOSE_ONE_NO_BOOK
    elif v.price_age_seconds is None:
        message = trade_copy.CLOSE_ONE_NO_PRICE
    elif v.stale:
        message = trade_copy.CLOSE_ONE_STALE.format(age=v.price_age_seconds)
    else:
        message = trade_copy.CLOSE_ONE_PREVIEW.format(result=format_paise(Paise(v.result_paise)))
    details = [DetailRow(key="Contracts", value=str(v.contracts))]
    if v.price is not None:
        details.append(DetailRow(key="Closing price", value=f"${decimal_str(v.price)}"))
    return ClosePositionPreviewOut(
        symbol=v.symbol,
        display_name=v.display_name,
        result_paise=v.result_paise,
        price_age_seconds=v.price_age_seconds,
        stale=v.stale,
        message=message,
        details=details,
    )


def position_closed_out(v: PositionClosed) -> PositionClosedOut:
    result = format_paise(Paise(v.result_paise))
    message = (
        trade_copy.CLOSE_ONE_PART.format(result=result)
        if v.still_open
        else trade_copy.CLOSE_ONE_DONE.format(result=result)
    )
    return PositionClosedOut(
        symbol=v.symbol,
        display_name=v.display_name,
        order_id=v.client_order_id,
        result_paise=v.result_paise,
        still_open=v.still_open,
        message=message,
    )


def stop_moved_out(v: StopMoved) -> StopMovedOut:
    if v.direction == "unchanged":
        message = trade_copy.STOP_UNCHANGED
    elif v.loss_at_stop_paise is None:
        message = trade_copy.STOP_MOVED_NO_FIGURE
    elif v.direction == "widened" and v.previous_loss_at_stop_paise is not None:
        message = trade_copy.STOP_WIDENED.format(
            result=_whole_against(v.loss_at_stop_paise),
            before=_whole_against(v.previous_loss_at_stop_paise),
        )
    else:
        message = trade_copy.STOP_MOVED.format(result=_whole_against(v.loss_at_stop_paise))
    return StopMovedOut(
        symbol=v.symbol,
        display_name=v.display_name,
        order_id=v.stop_client_order_id,
        stop_price=decimal_str(v.stop_price),
        previous_stop_price=_d(v.previous_stop_price),
        direction=v.direction,
        loss_at_stop_paise=v.loss_at_stop_paise,
        previous_loss_at_stop_paise=v.previous_loss_at_stop_paise,
        at_risk_paise=v.at_risk_paise,
        previous_at_risk_paise=v.previous_at_risk_paise,
        message=message,
    )


def stop_preview_out(v: StopPreview) -> StopPreviewOut:
    return StopPreviewOut(
        symbol=v.symbol,
        display_name=v.display_name,
        stop_price=decimal_str(v.stop_price),
        previous_stop_price=_d(v.previous_stop_price),
        direction=v.direction,
        loss_at_stop_paise=v.loss_at_stop_paise,
        at_risk_paise=v.at_risk_paise,
        previous_at_risk_paise=v.previous_at_risk_paise,
        allowed=v.allowed,
        refusal_code=v.refusal_code,
        message=v.refusal,
    )


def entry_cancelled_out(v: EntryCancelled) -> EntryCancelledOut:
    return EntryCancelledOut(
        order_id=v.client_order_id,
        display_name=v.display_name,
        filled_contracts=v.filled_contracts,
        size_contracts=v.size_contracts,
        message=trade_copy.ENTRY_REST_CANCELLED
        if v.filled_contracts
        else trade_copy.ENTRY_CANCELLED,
    )


def parse_stop(raw: str) -> Decimal:
    value = Decimal(raw)  # the request pattern already allows only digits
    if value <= 0:
        raise ServiceError(422, "The stop has to be above zero.", code="bad_number")
    return value


def _past_days(r: StopOdds, *, side: Literal["long", "short"]) -> PastDaysOut:
    """One count, read for ``side``: ``hit_long`` counts days that fell that far."""
    message = (
        None
        if r.status == "ok"
        else trade_copy.ODDS_REASONS.get(r.reason or "", trade_copy.ODDS_NO_HISTORY)
    )
    return PastDaysOut(
        status=r.status,
        pct=_ds(r.stop_pct),
        days_requested=r.days_requested,
        days_found=r.days_found,
        count=r.hit_long if side == "long" else r.hit_short,
        message=message,
        source=r.source,
    )


def sized_card_out(r: SizedCard, choices: SizingChoicesOut, now: datetime) -> SizedCardOut:
    side = r.card.side
    other: Literal["long", "short"] = "short" if side == "long" else "long"
    return SizedCardOut(
        card=card_out(r.card, now),
        capital_paise=r.capital_paise,
        leverage=r.leverage,
        position_paise=r.position_paise,
        target_multiple=_ds(r.target_multiple),
        stop_pct=_ds(r.stop_pct),
        target_pct=_d(r.target_pct),
        # His stop is hit by a move against his side; the target is reached by
        # a move his way, which is the count the other side's stop would use.
        stop_hit=_past_days(r.stop_odds, side=side),
        target_reached=None if r.target_odds is None else _past_days(r.target_odds, side=other),
        choices=choices,
    )
