"""Typed request and response models for the trade routes.

Every route returns one of these, never a bare dict, so the generated client
types the whole surface. Money is integer paise (``*_paise``); USD prices, fees
and rates are decimal strings (``fortitude_core.money.decimal_str``), exactly as
they are stored. Times are ISO 8601 UTC.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "AccountOut",
    "CandleOut",
    "CandlesOut",
    "CardOut",
    "CardRequest",
    "CheckOut",
    "CloseAllOut",
    "CloseAllRequest",
    "ClosePreviewOut",
    "DetailRow",
    "HaltedOwnerOut",
    "IndicatorsOut",
    "InstrumentOut",
    "InstrumentsOut",
    "LeverageContextOut",
    "LeverageLevelOut",
    "MarginModeOut",
    "OrderOut",
    "OrderPlacedOut",
    "OrderRequest",
    "OrdersOut",
    "PositionOut",
    "PositionsOut",
    "ResumeRequest",
    "ResumedOut",
    "StopOddsOut",
    "StopReceiptOut",
    "StopStateOut",
]

DecStr = Annotated[str, Field(pattern=r"^-?\d+(\.\d+)?$", description="Exact decimal string.")]
Side = Literal["long", "short"]
MarginMode = Literal["isolated", "cross"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- instruments -----------------------------------------------------------------------


class InstrumentOut(Out):
    symbol: str
    display_name: str
    contract_value: DecStr
    tick_size: DecStr
    min_size_contracts: int
    taker_fee_rate: DecStr
    maker_fee_rate: DecStr
    max_leverage: int
    funding_interval_hours: int
    market_hours_profile: Literal["us_equity", "gold_24x5", "always"]
    market_open: bool
    next_open_at: datetime | None
    next_close_at: datetime | None
    shut_note: str | None
    mark: DecStr | None
    mark_age_seconds: int | None
    funding_rate: DecStr | None
    mark_paise: int | None = Field(
        default=None,
        description=(
            "The mark in rupees per unit, at the latest rate. Null without a mark or a fresh rate."
        ),
    )
    note: str | None = Field(
        default=None,
        description=(
            'What it tracks, shown beside the short name: "Tracks the SLV silver fund". '
            "Never part of a sentence."
        ),
    )
    unit: str = Field(
        default="unit",
        description='What one unit of the price is, in plain words: "ounce", "fund share".',
    )
    contract_unit: str = Field(
        default="", description="The market's own code for that unit; a details line only."
    )


class InstrumentsOut(Out):
    instruments: list[InstrumentOut]


class CandleOut(Out):
    time: datetime
    open: DecStr
    high: DecStr
    low: DecStr
    close: DecStr
    volume: DecStr


class CandlesOut(Out):
    symbol: str
    interval: Literal["1m", "5m", "15m", "1h", "4h", "1d"]
    range: Literal["1d", "5d", "1mo", "3mo", "1y"]
    status: Literal["ok", "no_data"]
    note: str | None
    candles: list[CandleOut]


class IndicatorsOut(Out):
    """Indicator series aligned to the candles route's bars for the same interval and range.

    ``times[i]`` is the open time of candle ``i``; every list in ``series`` has
    the same length as ``times``, with ``null`` where there is not enough
    history. Values are decimal strings at ten places.
    """

    symbol: str
    interval: Literal["1m", "5m", "15m", "1h", "4h", "1d"]
    range: Literal["1d", "5d", "1mo", "3mo", "1y"]
    status: Literal["ok", "no_data"]
    indicator_version: str
    times: list[datetime]
    series: dict[str, list[DecStr | None]]
    unavailable: list[str]


class StopOddsOut(Out):
    symbol: str
    status: Literal["ok", "not_enough_history"]
    stop_pct: DecStr
    days_requested: int
    days_found: int
    hit_long: int | None = Field(description="Days that moved at least stop_pct against a buy.")
    hit_short: int | None = Field(description="Days that moved at least stop_pct against a sell.")
    message: str | None
    source: Literal["venue", "backup"] = Field(
        default="venue",
        description=(
            "Whose daily bars this count came from. 'venue' is the instrument's own "
            "stored history and is what every instrument returns today. 'backup' means "
            "its own history is shorter than the window asked for and a stand-in daily "
            "series was counted instead, so a screen showing this must say the figure "
            "is indicative rather than the instrument's own record. Only ever 'backup' "
            "when STOP_ODDS_ALLOW_BACKUP_SOURCE is on, which it is not by default."
        ),
    )


# --- cards -----------------------------------------------------------------------------


class CardRequest(Strict):
    symbol: str = Field(min_length=1, max_length=20)
    side: Side
    stop: Annotated[str, Field(pattern=r"^\d+(\.\d+)?$", max_length=24)]
    risk_paise: int | None = Field(default=None, ge=1, le=100_000_000)
    leverage: int | None = Field(default=None, ge=1, le=5)
    target: Annotated[str, Field(pattern=r"^\d+(\.\d+)?$", max_length=24)] | None = None
    entry: Annotated[str, Field(pattern=r"^\d+(\.\d+)?$", max_length=24)] | None = Field(
        default=None,
        description=(
            "A price the trader set, from the ticket or by dragging on the chart. Absent: "
            "the card is built at the live price. Present: it is a limit at exactly this "
            "price, snapped to the tick without ever paying more (buy) or selling for less."
        ),
    )
    expected_days: int = Field(default=1, ge=1, le=30)
    margin_mode: MarginMode = Field(
        default="isolated",
        description="isolated: this trade's own money backs it. cross: your free balance does.",
    )


class CheckOut(Out):
    id: int
    name: str
    passed: bool
    reason: str | None
    hard: bool


class DetailRow(Out):
    key: str
    value: str | None = None
    paise: int | None = None


class MarginModeOut(Out):
    """One option on the trade card's toggle, worded and measured by code."""

    mode: MarginMode
    title: str
    summary: str
    forced_close_pct: DecStr = Field(description="How far from entry the forced close sits, in %.")
    forced_close_can_cost_paise: int = Field(
        description="The most a forced close could take, rounded up to the rupee."
    )


class CardOut(Out):
    card_id: str | None = Field(
        description="Null when nothing could be sized, so nothing is saved."
    )
    symbol: str
    side: Side
    title: str
    contracts: int
    leverage: int
    leverage_chosen_by_code: bool
    margin_mode: MarginMode
    order_type: Literal["market", "limit"] = Field(
        description="limit when the trader set the entry price."
    )
    rests: bool = Field(
        description="True when a limit waits for the price to come to it instead of filling now."
    )
    entry_note: str | None
    margin_modes: list[MarginModeOut]
    same_in_both: str
    max_loss_paise: int
    requested_max_loss_paise: int
    nearest_size: bool
    target_gain_paise: int
    funding_per_day_paise: int
    margin_paise: int
    entry: DecStr
    stop: DecStr
    target: DecStr | None
    entry_paise: int = Field(
        description="The entry in rupees per unit, at this card's rate (rule 1)."
    )
    stop_paise: int = Field(description="The stop in rupees per unit, at this card's rate.")
    target_paise: int | None = Field(description="The target in rupees per unit, if there is one.")
    liquidation_price: DecStr
    safety_line: str
    gap_warning: str | None
    why: str
    checks: list[CheckOut]
    allowed: bool
    approvable: bool
    block_reason: str | None
    details: list[DetailRow]
    expires_at: datetime
    expires_in_seconds: int


# --- orders ----------------------------------------------------------------------------


class OrderRequest(Strict):
    card_id: str = Field(min_length=36, max_length=36)


class OrderPlacedOut(Out):
    card_id: str
    margin_mode: MarginMode
    placed: bool
    stop_status: Literal["in_place", "after_fill", "not_confirmed"] | None = Field(
        default=None,
        description=(
            "in_place: the entry filled and its stop is confirmed. after_fill: the "
            "entry rests unfilled, and its stop goes on the moment it fills. "
            "not_confirmed: it filled, but the stop is not confirmed yet. Null when "
            "nothing was placed."
        ),
    )
    message: str
    reason_code: str | None
    block_reason: str | None
    entry_order_id: str | None
    stop_order_id: str | None
    target_order_id: str | None
    protected: bool
    filled_contracts: int
    average_entry: DecStr | None
    checks: list[CheckOut]


class PositionOut(Out):
    symbol: str
    display_name: str
    side: Side
    contracts: int
    average_entry: DecStr
    mark: DecStr | None
    mark_age_seconds: int | None
    unrealised_paise: int | None
    realised_paise: int
    leverage: int | None
    margin_paise: int | None
    liquidation_price: DecStr | None
    margin_mode: MarginMode
    stop_price: DecStr | None
    target_price: DecStr | None
    protected: bool
    opened_at: datetime
    loss_at_stop_paise: int | None = Field(
        description=(
            "Rupees lost if the stop fills at its price, on the contracts held: both "
            "fees with GST and the card's expected funding in, rounded up to the rupee. "
            "The card's own formula, so a trade filled as its card said shows the "
            "card's figure. Positive is a loss; negative means the stop locks in a "
            "gain. Same in either margin mode. Null without a stop price or FX figure."
        )
    )
    distance_to_stop_paise: int | None = Field(
        description=(
            "How many rupees the price can still move against the trade before the "
            "stop fills: mark to stop on the contracts held, costs left out, rounded "
            "down. Negative when the mark is already through the stop. Null without "
            "a mark, a stop or FX."
        )
    )
    gain_at_target_paise: int | None = Field(
        default=None,
        description=(
            "Rupees made if the target fills at its price, on the contracts held: the "
            "same formula as loss_at_stop_paise at the target (both fees with GST and "
            "the card's funding off), rounded down to the rupee. Positive is a gain. "
            "Null without a target or FX figure."
        ),
    )


class PositionsOut(Out):
    positions: list[PositionOut]
    at_risk_if_all_stops_hit_paise: int | None = Field(
        description=(
            "The account's loss if every open stop filled: the sum of the open "
            "positions' loss_at_stop_paise, a locked-in gain adding nothing and "
            "offsetting nothing (as the risk engine's loss check counts). Working "
            "entries that have not filled are not counted, as the risk engine does "
            "not count them. Null when any open position's loss is unknown."
        )
    )


class OrderOut(Out):
    order_id: str
    symbol: str
    display_name: str
    role: Literal["entry", "stop", "target", "close", "protective_stop"]
    side: Side
    order_type: str
    size_contracts: int
    filled_contracts: int
    limit_price: DecStr | None
    stop_price: DecStr | None
    state: str
    state_reason: str | None
    created_at: datetime


class OrdersOut(Out):
    orders: list[OrderOut]


# --- leverage and account ---------------------------------------------------------------


class LeverageLevelOut(Out):
    level: int
    margin_paise: int
    forced_close_pct: DecStr = Field(description="How far from entry the forced close sits, in %.")
    allowed: bool
    reason: str | None
    is_default: bool = Field(description="The lowest level the risk engine allows.")


class LeverageContextOut(Out):
    """The ladder: which of the five levels the risk engine allows. Nothing is saved."""

    symbol: str
    side: Side
    margin_mode: MarginMode
    contracts: int
    levels: list[LeverageLevelOut]
    blocked: str | None = Field(description="Set when no level is allowed, with the reason.")


class SizedCardRequest(Strict):
    """Option A: build a card from capital and leverage, the stop from his limits.

    He never sends a stop or a rupee loss. The rupees at the stop are his
    per-trade limit; the stop goes where losing them on capital x leverage
    puts it. Either amount left out takes the configured default.
    """

    symbol: str = Field(min_length=1, max_length=20)
    side: Side
    capital_paise: int | None = Field(default=None, ge=1, le=100_000_000)
    leverage: int | None = Field(default=None, ge=1, le=5)
    target_multiple: Literal["1.5", "2", "3"] = "2"
    entry: Annotated[str, Field(pattern=r"^\d+(\.\d+)?$", max_length=24)] | None = None
    expected_days: int = Field(default=1, ge=1, le=30)
    margin_mode: MarginMode = "isolated"


class PastDaysOut(Out):
    """How many of the last ``days_requested`` days moved ``pct`` or more one way."""

    status: Literal["ok", "not_enough_history"]
    pct: DecStr
    days_requested: int
    days_found: int
    count: int | None = Field(
        description="Days that reached it, for this trade's question. None without history."
    )
    message: str | None
    source: Literal["venue", "backup"] = "venue"


class SizingChoicesOut(Out):
    capital_min_paise: int
    capital_max_paise: int
    capital_step_paise: int
    default_capital_paise: int
    default_leverage: int
    target_multiples: list[str]


class SizedCardOut(Out):
    card: CardOut
    capital_paise: int
    leverage: int
    position_paise: int = Field(description="Capital x leverage, before sizing rounds it down.")
    target_multiple: str
    stop_pct: DecStr
    target_pct: DecStr | None
    stop_hit: PastDaysOut = Field(description="Days that moved stop_pct against him.")
    target_reached: PastDaysOut | None = Field(
        description="Days that moved target_pct his way, so the target was reached."
    )
    choices: SizingChoicesOut


class AccountOut(Out):
    """The practice account's money in paise, as the paper wallet states it."""

    starting_paise: int
    balance_paise: int = Field(description="Cash: deposits, realised results, fees, GST, funding.")
    unrealised_paise: int
    equity_paise: int = Field(description="Balance plus what open positions are worth now.")
    locked_margin_paise: int
    free_paise: int = Field(description="Equity less locked margin: what a new trade can use.")
    open_positions: int


# --- STOP (S26, K5) ---------------------------------------------------------


class HaltedOwnerOut(Out):
    """One strategy or agent this STOP paused, and the button that turns it back on."""

    kind: Literal["strategy_run", "agent"]
    owner_id: str
    was: str = Field(description="What it was before, which is what resuming restores.")


class StopReceiptOut(Out):
    """What the tap did (K5 step 3). The same receipt comes back on a second tap."""

    engaged_at: datetime
    halted: list[HaltedOwnerOut]
    cancelled_entries: list[str] = Field(
        description="Orders that were waiting to open a position, now cancelled."
    )
    cancelled_cards: list[str]
    kept_stops: list[str] = Field(
        description="Stops and targets left exactly where they were. STOP never sells."
    )
    positions_kept: int
    elapsed_ms: int
    repeat: bool = Field(description="True when this halt was already in force.")
    message: str
    kept_message: str | None = Field(
        description="What is still protected, in his words. Null when nothing is open."
    )


class StopStateOut(Out):
    """Whether trading is paused for this trader, and by whom."""

    stopped: bool
    by_platform: bool = Field(description="True when Fortitude paused it, not him.")
    message: str | None
    receipt: StopReceiptOut | None


class ResumeRequest(Out):
    owner_id: str | None = Field(
        default=None,
        description="One strategy or agent to turn back on. Omitted lifts his own pause.",
    )


class ResumedOut(Out):
    resumed: Literal["user", "strategy_run", "agent"]
    owner_id: str | None
    still_halted: int
    message: str


class ClosePreviewOut(Out):
    """The rupee result of closing everything, before anything is closed (K5 step 5)."""

    token: str | None = Field(
        description="Confirm with this. Null when there is nothing to confirm."
    )
    issued_at: datetime
    expires_at: datetime
    result_paise: int
    per_position: list[DetailRow]
    blocked: Literal["stale_price", "no_book"] | None
    message: str


class CloseAllRequest(Out):
    token: str


class CloseAllOut(Out):
    positions_closed: int
    result_paise: int
    message: str


# --- one position's exits (S25, O6) -----------------------------------------


class ClosePositionPreviewOut(Out):
    """What closing this one trade now would give, before anything closes (rule 1)."""

    symbol: str
    display_name: str
    result_paise: int | None = Field(
        description="Walked off the book on his exit side, fees included. Null when "
        "the book cannot take the whole close."
    )
    price_age_seconds: int | None
    stale: bool = Field(
        description="The price is too old to open a trade on. Closing is still allowed."
    )
    message: str
    details: list[DetailRow] = Field(description="Contracts and the dollar price, behind a tap.")


class PositionClosedOut(Out):
    symbol: str
    display_name: str
    order_id: str
    result_paise: int
    still_open: int = Field(description="Contracts left open when the book ran out. Usually 0.")
    message: str


class StopMoveRequest(Strict):
    """The new stop. Required: there is no way to remove a stop (rule 2)."""

    stop: str = Field(min_length=1, max_length=24, pattern=r"^\d+(\.\d+)?$")


class StopMovedOut(Out):
    symbol: str
    display_name: str
    order_id: str = Field(description="The same stop order, moved in place.")
    stop_price: str
    previous_stop_price: str | None
    direction: Literal["tightened", "widened", "unchanged"]
    loss_at_stop_paise: int | None = Field(
        description="What the trade ends at if the stop fills at its price, fees included."
    )
    previous_loss_at_stop_paise: int | None
    at_risk_paise: int | None = Field(
        default=None,
        description=(
            "Rupees at risk at the new stop, as Positions shows them (both fees, GST "
            "and the card's funding in). Positive is a loss. The figure the risk "
            "engine judged a widened stop by."
        ),
    )
    previous_at_risk_paise: int | None = Field(
        default=None, description="Rupees at risk at the old stop, the same way."
    )
    message: str


class StopPreviewOut(Out):
    """A stop he is thinking of, priced and judged. Nothing is moved or written."""

    symbol: str
    display_name: str
    stop_price: str = Field(description="The price, rounded to the tick as a move would round it.")
    previous_stop_price: str | None
    direction: Literal["tightened", "widened", "unchanged"]
    loss_at_stop_paise: int | None = Field(
        description="What the trade ends at if that stop fills, as the move reply says it."
    )
    at_risk_paise: int | None = Field(
        description=(
            "Rupees at risk at that stop, as Positions shows them. Positive is a loss. "
            "The figure the risk engine judges a widened stop by."
        )
    )
    previous_at_risk_paise: int | None
    allowed: bool = Field(description="Would the move be accepted right now.")
    refusal_code: str | None
    message: str | None = Field(description="Why it would be refused, in one sentence; else null.")


class EntryCancelledOut(Out):
    order_id: str
    display_name: str
    filled_contracts: int
    size_contracts: int
    message: str
