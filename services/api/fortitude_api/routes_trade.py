"""HTTP routes for the trade screens: instruments, candles, odds, cards, orders.

Thin, like the other trader routes: authenticate, parse, hand to the trading
port, shape the reply. Every route declares a typed response model, so the
generated client types it.

Nothing here can create an order except ``POST /orders``, and that only calls
``place_order`` on the port, which runs the engine's ``OrderEngine`` (risk
engine at ``card_build``, approval, risk engine at ``pre_send``, paper venue).
The routes build no order, import no venue and write no row themselves.

Reads need a signed-in session; the two POSTs also need the CSRF header, and
``PushOriginGuard`` refuses them from a push or chat channel (rule 15).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query

from fortitude_api import indicators, nudge_service, trade
from fortitude_api.context import ServiceError
from fortitude_api.nudges import Pattern
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.routes import CtxDep, CurrentDep
from fortitude_api.schemas_trade import (
    AccountOut,
    CandlesOut,
    CardOut,
    CardRequest,
    CloseAllOut,
    CloseAllRequest,
    ClosePositionPreviewOut,
    ClosePreviewOut,
    EntryCancelledOut,
    IndicatorsOut,
    InstrumentsOut,
    LeverageContextOut,
    OrderPlacedOut,
    OrderRequest,
    OrdersOut,
    PositionClosedOut,
    PositionsOut,
    ResumedOut,
    ResumeRequest,
    SizedCardOut,
    SizedCardRequest,
    SizingChoicesOut,
    StopMovedOut,
    StopMoveRequest,
    StopOddsOut,
    StopPreviewOut,
    StopReceiptOut,
    StopStateOut,
)
from fortitude_core.money import Paise, bps_of
from fortitude_engine.risk.checks import FREE_MARGIN_FRACTION_BPS
from fortitude_engine.trading.models import TradeRefusal

__all__ = ["trade_router"]

trade_router = APIRouter(prefix="/v1")

Interval = Literal["1m", "5m", "15m", "1h", "4h", "1d"]
Range = Literal["1d", "5d", "1mo", "3mo", "1y"]


async def _gate(ctx: CtxDep, authed: CurrentDep) -> None:
    async with ctx.store.user(authed.user.id) as tx:
        await require_gate_complete(ctx, tx)


def _decimal(raw: str, what: str) -> Decimal:
    try:
        value = Decimal(raw)
    except InvalidOperation as bad:
        raise ServiceError(422, f"The {what} is not a number.", code="bad_number") from bad
    if not value.is_finite() or value <= 0:
        raise ServiceError(422, f"The {what} has to be above zero.", code="bad_number")
    return value


@trade_router.get("/instruments", response_model=InstrumentsOut)
async def get_instruments(authed: CurrentDep, ctx: CtxDep) -> InstrumentsOut:
    await _gate(ctx, authed)
    try:
        rows = await ctx.trading.instruments(authed.user.id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return InstrumentsOut(instruments=[trade.instrument_out(r) for r in rows])


@trade_router.get("/instruments/{symbol}/candles", response_model=CandlesOut)
async def get_candles(
    symbol: str,
    authed: CurrentDep,
    ctx: CtxDep,
    interval: Interval = "1m",
    range: Range = "1d",
) -> CandlesOut:
    await _gate(ctx, authed)
    try:
        result = await ctx.trading.candles(authed.user.id, symbol, interval, range)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.candles_out(result)


@trade_router.get("/instruments/{symbol}/indicators", response_model=IndicatorsOut)
async def get_indicators(
    symbol: str,
    authed: CurrentDep,
    ctx: CtxDep,
    interval: Interval = "1m",
    range: Range = "1d",
    names: Annotated[str | None, Query(max_length=400)] = None,
) -> IndicatorsOut:
    """SMA, EMA, RSI, MACD, Bollinger and VWAP over the candles route's own bars.

    Same interval, same range, same read: so ``times`` is exactly the candles'
    timestamps and the chart lays one array over the other by index. Computed
    by ``fortitude_indicators`` (D7), the library the rules read.
    """
    await _gate(ctx, authed)
    try:
        result = await ctx.trading.candles(authed.user.id, symbol, interval, range)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    computed = indicators.compute(result.candles, indicators.parse_names(names))
    return IndicatorsOut(
        symbol=result.symbol,
        interval=interval,
        range=range,
        status=result.status,
        indicator_version=indicators.INDICATOR_VERSION,
        times=[c.ts for c in result.candles],
        series={
            name: [indicators.decimal_out(v) for v in values]
            for name, values in computed.series.items()
        },
        unavailable=computed.unavailable,
    )


@trade_router.get("/instruments/{symbol}/stop-odds", response_model=StopOddsOut)
async def get_stop_odds(
    symbol: str,
    authed: CurrentDep,
    ctx: CtxDep,
    stop_pct: Annotated[str, Query(max_length=12, pattern=r"^\d+(\.\d+)?$")],
    days: Annotated[int, Query(ge=20, le=500)] = 90,
) -> StopOddsOut:
    await _gate(ctx, authed)
    pct = _decimal(stop_pct, "stop distance")
    try:
        result = await ctx.trading.stop_odds(authed.user.id, symbol, pct, days)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.stop_odds_out(symbol, result)


@trade_router.post("/cards", response_model=CardOut)
async def post_card(body: CardRequest, authed: CurrentDep, ctx: CtxDep) -> CardOut:
    await _gate(ctx, authed)
    stop = _decimal(body.stop, "stop")
    target = _decimal(body.target, "target") if body.target is not None else None
    entry = _decimal(body.entry, "entry price") if body.entry is not None else None
    try:
        result = await ctx.trading.build_card(
            authed.user.id,
            symbol=body.symbol,
            side=body.side,
            stop=stop,
            risk_paise=body.risk_paise,
            leverage=body.leverage,
            target=target,
            hold_days=Decimal(body.expected_days),
            margin_mode=body.margin_mode,
            entry=entry,
        )
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.card_out(result, ctx.now())


@trade_router.post("/signals/{signal_id}/card", response_model=CardOut)
async def post_signal_card(signal_id: UUID, authed: CurrentDep, ctx: CtxDep) -> CardOut:
    """Open the trade a strategy or rule is asking about: its card at the live price now.

    The card is placed like any other, with ``POST /orders`` and his slide.
    """
    await _gate(ctx, authed)
    try:
        result = await ctx.trading.review_signal(authed.user.id, signal_id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.card_out(result, ctx.now())


def sizing_choices(
    *,
    free_paise: int,
    equity_paise: int,
    min_paise: int,
    max_paise: int,
    step_paise: int,
    default_capital_paise: int,
    default_leverage: int,
) -> SizingChoicesOut:
    """The capital slider's range, never above what a trade may use, and the defaults.

    What a trade may use is his free money less the spare the margin check keeps
    (20% of equity, check 4), so no capital on the slider is one the engine
    would refuse for that alone. The top is that, rounded down to a step, or
    the configured top, whichever is less. With less than the configured
    bottom, the slider is that one amount.
    """
    step = max(1, step_paise)
    usable = free_paise - int(bps_of(Paise(max(0, equity_paise)), FREE_MARGIN_FRACTION_BPS))
    free_top = max(0, usable) // step * step
    top = min(max_paise, free_top)
    bottom = min(min_paise, top)
    return SizingChoicesOut(
        capital_min_paise=bottom,
        capital_max_paise=top,
        capital_step_paise=step,
        default_capital_paise=min(max(default_capital_paise, bottom), top),
        default_leverage=min(5, max(1, default_leverage)),
        target_multiples=["1.5", "2", "3"],
    )


@trade_router.post("/cards/sized", response_model=SizedCardOut)
async def post_sized_card(body: SizedCardRequest, authed: CurrentDep, ctx: CtxDep) -> SizedCardOut:
    """Option A (docs/design/kisa/trade-options.html): his stop from Limits, his choice of size.

    The rupees at the stop are his per-trade limit. He chooses leverage or
    capital; the other takes the configured default. The engine places the stop
    and target, builds and checks the card as any other, and counts how often
    the last 90 days reached each.
    """
    await _gate(ctx, authed)
    try:
        account = await ctx.trading.account(authed.user.id)
        choices = sizing_choices(
            free_paise=account.free_paise,
            equity_paise=account.equity_paise,
            min_paise=ctx.config.sizing_min_capital_paise,
            max_paise=ctx.config.sizing_max_capital_paise,
            step_paise=ctx.config.sizing_capital_step_paise,
            default_capital_paise=ctx.config.sizing_default_capital_paise,
            default_leverage=ctx.config.sizing_default_leverage,
        )
        if choices.capital_max_paise <= 0:
            raise TradeRefusal(
                422, "NO_FREE_MONEY", "There is no free money for a new trade right now."
            )
        capital = (
            choices.default_capital_paise
            if body.capital_paise is None
            else min(max(body.capital_paise, choices.capital_min_paise), choices.capital_max_paise)
        )
        result = await ctx.trading.sized_card(
            authed.user.id,
            symbol=body.symbol,
            side=body.side,
            capital_paise=capital,
            leverage=choices.default_leverage if body.leverage is None else body.leverage,
            target_multiple=Decimal(body.target_multiple),
            hold_days=Decimal(body.expected_days),
            margin_mode=body.margin_mode,
            entry=_decimal(body.entry, "entry price") if body.entry is not None else None,
        )
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.sized_card_out(result, choices, ctx.now())


@trade_router.get("/leverage/context", response_model=LeverageContextOut)
async def get_leverage_context(
    authed: CurrentDep,
    ctx: CtxDep,
    symbol: Annotated[str, Query(min_length=1, max_length=20)],
    side: Literal["long", "short"],
    stop: Annotated[str, Query(max_length=24, pattern=r"^\d+(\.\d+)?$")],
    risk_paise: Annotated[int, Query(ge=1, le=100_000_000)],
    margin_mode: Literal["isolated", "cross"] = "isolated",
    entry: Annotated[str | None, Query(max_length=24, pattern=r"^\d+(\.\d+)?$")] = None,
    expected_days: Annotated[int, Query(ge=1, le=30)] = 1,
) -> LeverageContextOut:
    """Which of the five leverage levels the risk engine allows. Saves nothing.

    The ladder used to build five real cards per refresh, each leaving a saved
    card behind. This asks the same question of the same checks and writes no
    card, no audit row and no order.
    """
    await _gate(ctx, authed)
    try:
        result = await ctx.trading.leverage_context(
            authed.user.id,
            symbol=symbol,
            side=side,
            stop=_decimal(stop, "stop"),
            risk_paise=risk_paise,
            margin_mode=margin_mode,
            entry=_decimal(entry, "entry price") if entry is not None else None,
            hold_days=Decimal(expected_days),
        )
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.leverage_context_out(result)


@trade_router.get("/account", response_model=AccountOut)
async def get_account(authed: CurrentDep, ctx: CtxDep) -> AccountOut:
    """Equity, locked margin and free money: closed trades, fees and funding included."""
    await _gate(ctx, authed)
    try:
        view = await ctx.trading.account(authed.user.id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.account_out(view)


@trade_router.post("/orders", response_model=OrderPlacedOut)
async def post_order(body: OrderRequest, authed: CurrentDep, ctx: CtxDep) -> OrderPlacedOut:
    card_id = trade.parse_card_id(body.card_id)
    async with ctx.store.user(authed.user.id) as tx:
        await require_gate_complete(ctx, tx)
        # T12: a card he chose to wait on does not go out until the wait has
        # run. The habits it matched are read now, before this entry is in his
        # history, and tagged on the position once it exists.
        brief = await tx.card_brief(card_id)
        patterns: list[Pattern] = []
        if brief is not None:
            await nudge_service.refuse_if_held(ctx, tx, card_id)
            patterns = await nudge_service.patterns_for_card(ctx, tx, brief)
    try:
        result = await ctx.trading.place_order(authed.user.id, card_id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    if brief is not None and result.placed:
        await nudge_service.tag_entry(ctx, authed.user.id, brief, patterns)
    return trade.placed_out(result)


@trade_router.get("/positions", response_model=PositionsOut)
async def get_positions(authed: CurrentDep, ctx: CtxDep) -> PositionsOut:
    await _gate(ctx, authed)
    try:
        rows = await ctx.trading.positions(authed.user.id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.positions_out(rows)


@trade_router.get("/orders", response_model=OrdersOut)
async def get_orders(
    authed: CurrentDep,
    ctx: CtxDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> OrdersOut:
    await _gate(ctx, authed)
    try:
        rows = await ctx.trading.orders(authed.user.id, limit)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return OrdersOut(orders=[trade.order_out(r) for r in rows])


# --- STOP (S26, K5) ---------------------------------------------------------
#
# None of these five calls `_gate`, and that is deliberate. The gate asks
# whether onboarding is finished, which is the right question before opening a
# position and the wrong one before halting or closing. A safety control that
# can be refused is not a safety control, and rule 11 says nothing blocks a
# cancel, a stop or a reduce-only close.
#
# ``POST /v1/stop`` is the one path ``PushOriginGuard`` lets through from a
# push channel (``pushguard.STOP_PATHS``), because K5 puts STOP on every push
# alert. Resume and close-all are not exempt: turning things back on, or
# closing out, is a decision to take in the app with the figure in front of
# him, not from a notification.


@trade_router.get("/stop", response_model=StopStateOut)
async def get_stop(authed: CurrentDep, ctx: CtxDep) -> StopStateOut:
    try:
        state = await ctx.trading.stop_state(authed.user.id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.stop_state_out(state)


@trade_router.post("/stop", response_model=StopReceiptOut)
async def post_stop(authed: CurrentDep, ctx: CtxDep) -> StopReceiptOut:
    """One tap, no confirmation dialog. Takes no body: there is nothing to ask."""
    try:
        receipt = await ctx.trading.stop_everything(authed.user.id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.stop_receipt_out(receipt)


@trade_router.post("/stop/resume", response_model=ResumedOut)
async def post_resume(body: ResumeRequest, authed: CurrentDep, ctx: CtxDep) -> ResumedOut:
    try:
        resumed = await ctx.trading.resume(authed.user.id, trade.parse_owner_id(body.owner_id))
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.resumed_out(resumed)


@trade_router.post("/stop/close-all/preview", response_model=ClosePreviewOut)
async def post_close_all_preview(authed: CurrentDep, ctx: CtxDep) -> ClosePreviewOut:
    """Prices the close and closes nothing. A POST because it issues the token."""
    try:
        preview = await ctx.trading.close_all_preview(authed.user.id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.close_preview_out(preview)


@trade_router.post("/stop/close-all", response_model=CloseAllOut)
async def post_close_all(body: CloseAllRequest, authed: CurrentDep, ctx: CtxDep) -> CloseAllOut:
    try:
        outcome = await ctx.trading.close_all_execute(authed.user.id, trade.parse_token(body.token))
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.close_all_out(outcome)


# --- one position's exits (S25, O6) -----------------------------------------
#
# Like STOP, none of these calls `_gate`: each is an exit or a cancel, and rule
# 11 says nothing blocks one - not an unfinished onboarding, not the kill
# switch, not an old price. All three POSTs still need the CSRF header and are
# refused from a push channel: closing a trade or moving its stop is a choice
# made in the app with the rupee figure in front of him.

Symbol = Annotated[str, Path(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_.-]+$")]
OrderId = Annotated[str, Path(min_length=1, max_length=40, pattern=r"^[A-Z0-9-]+$")]


@trade_router.get("/positions/{symbol}/close-preview", response_model=ClosePositionPreviewOut)
async def get_close_preview(
    symbol: Symbol, authed: CurrentDep, ctx: CtxDep
) -> ClosePositionPreviewOut:
    """What closing this trade now would give, in rupees. Closes nothing."""
    try:
        preview = await ctx.trading.close_position_preview(authed.user.id, symbol)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.close_one_preview_out(preview)


@trade_router.post("/positions/{symbol}/close", response_model=PositionClosedOut)
async def post_close_position(symbol: Symbol, authed: CurrentDep, ctx: CtxDep) -> PositionClosedOut:
    """A reduce-only market close through the order engine; its stop and target go with it."""
    try:
        closed = await ctx.trading.close_position(authed.user.id, symbol)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.position_closed_out(closed)


@trade_router.post("/positions/{symbol}/stop", response_model=StopMovedOut)
async def post_move_stop(
    symbol: Symbol, body: StopMoveRequest, authed: CurrentDep, ctx: CtxDep
) -> StopMovedOut:
    """Move the stop, in place. There is no route that removes one (rule 2)."""
    stop = trade.parse_stop(body.stop)
    try:
        moved = await ctx.trading.move_stop(authed.user.id, symbol, stop)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    if moved.direction == "widened":
        # T12: the position now shows the widening habit, for his cost lines.
        await nudge_service.tag_widened_stop(ctx, authed.user.id, moved.symbol)
    return trade.stop_moved_out(moved)


@trade_router.get("/positions/{symbol}/stop-preview", response_model=StopPreviewOut)
async def get_stop_preview(
    symbol: Symbol,
    authed: CurrentDep,
    ctx: CtxDep,
    stop: Annotated[str, Query(min_length=1, max_length=40, pattern=r"^\d+(\.\d+)?$")],
) -> StopPreviewOut:
    """What moving the stop to ``stop`` would cost, and whether it would be allowed.

    Moves nothing and writes nothing: the same figures and the same risk check
    as the move, so the refusal can be shown before he confirms.
    """
    price = trade.parse_stop(stop)
    try:
        preview = await ctx.trading.stop_preview(authed.user.id, symbol, price)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.stop_preview_out(preview)


@trade_router.post("/orders/{order_id}/cancel", response_model=EntryCancelledOut)
async def post_cancel_entry(
    order_id: OrderId, authed: CurrentDep, ctx: CtxDep
) -> EntryCancelledOut:
    """Cancel an entry that has not filled. Only an entry: a stop is never cancelled here."""
    try:
        done = await ctx.trading.cancel_entry(authed.user.id, order_id)
    except TradeRefusal as refusal:
        raise trade.refusal_to_error(refusal) from refusal
    return trade.entry_cancelled_out(done)
