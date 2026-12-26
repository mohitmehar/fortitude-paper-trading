"""Plain results the trade service returns. No HTTP, no Pydantic, no copy.

Money is integer paise or ``Decimal``; times are aware UTC. The api turns these
into its typed response models and words the sentences.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fortitude_engine.risk.cardbuild import CardFigures
from fortitude_engine.risk.types import CheckResult
from fortitude_engine.trading.stopodds import StopOdds

__all__ = [
    "AccountView",
    "CandleBar",
    "CandlesResult",
    "CardResult",
    "CloseAllOutcome",
    "ClosePositionPreview",
    "ClosePreviewView",
    "EntryCancelled",
    "HaltedOwner",
    "InstrumentView",
    "LeverageContext",
    "LeverageLevelView",
    "OrderView",
    "PlaceResult",
    "PositionClosed",
    "PositionView",
    "ResetBlocked",
    "ResetOutcome",
    "ResetPreviewView",
    "ResumedView",
    "StopMoved",
    "StopPreview",
    "StopReceiptView",
    "StopStateView",
    "TradeRefusal",
]

Side = Literal["long", "short"]


class TradeRefusal(Exception):
    """A request that cannot proceed; ``status`` is the HTTP status it maps to."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class ResetBlocked(Exception):
    """A reset that must wait: the kill switch is on, or a price is too old to close at."""

    def __init__(
        self, reason: Literal["kill_switch", "stale_price"], price_age_seconds: int | None = None
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.price_age_seconds = price_age_seconds


@dataclass(frozen=True, slots=True)
class InstrumentView:
    symbol: str
    display_name: str
    contract_value: Decimal
    tick_size: Decimal
    min_size_contracts: int
    taker_fee_rate: Decimal
    maker_fee_rate: Decimal
    max_leverage: Decimal
    funding_interval_hours: int
    market_hours_profile: str
    market_open: bool
    next_open_utc: datetime | None
    next_close_utc: datetime | None
    mark: Decimal | None
    mark_age_seconds: int | None
    funding_rate: Decimal | None
    #: The mark in rupees per unit, at the latest rate (rule 1). None without a
    #: mark or a fresh rate; never worked out anywhere but the engine.
    mark_paise: int | None = None
    #: What it tracks, shown beside the short name ("Tracks the SLV silver fund").
    note: str | None = None
    #: What one unit of the price is, in plain words ("ounce", "fund share").
    unit: str = "unit"
    #: The venue's own code for that unit, for a details line only.
    contract_unit: str = ""


@dataclass(frozen=True, slots=True)
class CandleBar:
    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True, slots=True)
class CandlesResult:
    symbol: str
    interval: str
    range: str
    status: Literal["ok", "no_data"]
    candles: tuple[CandleBar, ...]


@dataclass(frozen=True, slots=True)
class CardResult:
    card_id: UUID | None
    symbol: str
    display_name: str
    side: Side
    figures: CardFigures
    allowed: bool
    approvable: bool
    block_message: str | None
    block_codes: tuple[str, ...]
    checks: tuple[CheckResult, ...]
    nearest_size: bool
    asked_loss_paise: int
    leverage_chosen_by_code: bool
    expires_at: datetime
    mark: Decimal | None
    mark_age_seconds: int | None
    gap_close_at: datetime | None
    market_open: bool
    next_open_utc: datetime | None
    #: ``limit`` when the trader set the entry price, else ``market``.
    order_type: Literal["market", "limit"] = "market"
    #: A limit that does not cross the touch rests until the price comes to it.
    rests: bool = False


@dataclass(frozen=True, slots=True)
class SizedCard:
    """Option A: a card built from capital and leverage, with the past-days counts.

    ``stop_odds`` counts days that moved ``stop_pct`` against him; read the
    count for his side. ``target_odds`` counts days that moved ``target_pct``
    the other way, so the target was reached: read the opposite side's count.
    """

    card: CardResult
    capital_paise: int
    leverage: int
    position_paise: int
    target_multiple: Decimal
    stop_pct: Decimal
    target_pct: Decimal | None
    stop_odds: StopOdds
    target_odds: StopOdds | None


@dataclass(frozen=True, slots=True)
class PlaceResult:
    card_id: UUID
    placed: bool
    reason_code: str | None
    block_message: str | None
    entry_order_id: str | None
    stop_order_id: str | None
    target_order_id: str | None
    protected: bool
    filled_contracts: int
    average_entry: Decimal | None
    checks: tuple[CheckResult, ...] = field(default_factory=tuple)
    margin_mode: Literal["isolated", "cross"] = "isolated"


@dataclass(frozen=True, slots=True)
class PositionView:
    symbol: str
    display_name: str
    side: Side
    contracts: int
    average_entry: Decimal
    mark: Decimal | None
    mark_age_seconds: int | None
    unrealised_paise: int | None
    realised_paise: int
    leverage: Decimal | None
    margin_paise: int | None
    liquidation_price: Decimal | None
    stop_price: Decimal | None
    target_price: Decimal | None
    protected: bool
    opened_at: datetime
    margin_mode: Literal["isolated", "cross"] = "isolated"
    loss_at_stop_paise: int | None = None
    """What he loses if the stop fills, fees, GST and funding in (positive is a
    loss). :func:`fortitude_engine.risk.stoprisk.loss_at_stop_paise`."""
    distance_to_stop_paise: int | None = None
    """The rupee move from the mark to the stop on what is held."""
    gain_at_target_paise: int | None = None
    """What he makes if the target fills, net of both fees, GST and the card's
    funding (positive is a gain): the same function as ``loss_at_stop_paise``
    at the target's price, sign flipped. None without a target or FX."""


@dataclass(frozen=True, slots=True)
class OrderView:
    client_order_id: str
    symbol: str
    display_name: str
    role: str
    side: Side
    order_type: str
    size_contracts: int
    filled_contracts: int
    limit_price: Decimal | None
    stop_price: Decimal | None
    state: str
    state_reason: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class LeverageLevelView:
    level: int
    margin_paise: int
    forced_close_pct: Decimal
    allowed: bool
    reason: str | None
    is_default: bool


@dataclass(frozen=True, slots=True)
class LeverageContext:
    symbol: str
    side: Side
    margin_mode: Literal["isolated", "cross"]
    contracts: int
    levels: tuple[LeverageLevelView, ...]
    #: Set when the trade itself breaks the per-trade limit (check 2), whatever
    #: the leverage: the true reason no level fits, said as the card says it.
    blocked: str | None = None


@dataclass(frozen=True, slots=True)
class AccountView:
    """The practice account's money, in paise, as the venue's own wallet states it."""

    starting_paise: int
    balance_paise: int
    unrealised_paise: int
    equity_paise: int
    locked_margin_paise: int
    free_paise: int
    open_positions: int


@dataclass(frozen=True, slots=True)
class ResetPreviewView:
    positions: tuple[tuple[str, int], ...]
    blocked: Literal["kill_switch", "stale_price"] | None = None
    price_age_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class ResetOutcome:
    positions_closed: int
    result_paise: int


@dataclass(frozen=True, slots=True)
class HaltedOwner:
    """One strategy run or agent that STOP paused, and what it was before.

    ``was`` is kept because ``app.pause_agent`` overwrites the status and does
    not record it. Resume restores exactly this, rather than guessing a status
    and risking promoting a paper agent or demoting a live one.
    """

    kind: Literal["strategy_run", "agent"]
    owner_id: UUID
    was: str


@dataclass(frozen=True, slots=True)
class StopReceiptView:
    """What one STOP tap did (K5 step 3).

    ``repeat`` is true when this is the receipt of a halt already in force: a
    second tap returns the first receipt rather than halting again, because the
    one certain thing about a panic button is that it gets pressed twice.
    """

    engaged_at: datetime
    halted: tuple[HaltedOwner, ...]
    cancelled_entries: tuple[str, ...]
    cancelled_cards: tuple[str, ...]
    kept_stops: tuple[str, ...]
    positions_kept: int
    elapsed_ms: int
    repeat: bool = False

    @property
    def nothing_was_running(self) -> bool:
        return not (
            self.halted or self.cancelled_entries or self.cancelled_cards or self.positions_kept
        )


@dataclass(frozen=True, slots=True)
class StopStateView:
    """Whether this trader is halted, and by whom."""

    stopped: bool
    #: True when the halt is Fortitude's own (the global switch), not his tap.
    by_platform: bool = False
    receipt: StopReceiptView | None = None


@dataclass(frozen=True, slots=True)
class ResumedView:
    """One owner resumed, or the trader's own halt lifted."""

    resumed: Literal["user", "strategy_run", "agent"]
    owner_id: UUID | None
    still_halted: int


@dataclass(frozen=True, slots=True)
class ClosePreviewView:
    """The rupee result of closing everything at the current book (K5 step 5)."""

    token: UUID
    issued_at: datetime
    expires_at: datetime
    result_paise: int
    per_position: tuple[tuple[str, int], ...]
    blocked: Literal["stale_price", "no_book"] | None = None


@dataclass(frozen=True, slots=True)
class CloseAllOutcome:
    positions_closed: int
    result_paise: int


# --- one position's exits (S25, O6) ------------------------------------------


@dataclass(frozen=True, slots=True)
class ClosePositionPreview:
    """What closing one position at the current book would give. Closes nothing.

    ``result_paise`` is ``None`` when the book on his side cannot absorb the
    position, so there is no honest figure to show. A stale price is *not* a
    reason to withhold one (rule 11): the figure is shown with its age, and the
    close stays allowed.
    """

    symbol: str
    display_name: str
    side: Literal["long", "short"]
    contracts: int
    price: Decimal | None
    result_paise: int | None
    price_age_seconds: int | None
    stale: bool


@dataclass(frozen=True, slots=True)
class PositionClosed:
    """One position closed by his tap. ``result_paise`` is what the ledger moved by."""

    symbol: str
    display_name: str
    client_order_id: str
    result_paise: int
    #: Contracts still open, when the book could not take the whole close.
    still_open: int


@dataclass(frozen=True, slots=True)
class StopMoved:
    """His stop, moved in place. ``direction`` is relative to the price, not the number."""

    symbol: str
    display_name: str
    stop_client_order_id: str
    stop_price: Decimal
    previous_stop_price: Decimal | None
    direction: Literal["tightened", "widened", "unchanged"]
    #: What the trade *gives* if the stop fills at its price, less the exit fee
    #: and GST: signed, negative is a loss. (Named before ``at_risk_paise``.)
    loss_at_stop_paise: int | None
    previous_loss_at_stop_paise: int | None
    #: The rupees at risk at the new and the old stop, as the Positions screen
    #: shows them (:func:`fortitude_engine.risk.stoprisk.loss_at_stop_paise`:
    #: both fees, GST and the card's funding in). Positive is a loss. These are
    #: the figures the risk engine judged a widened stop by.
    at_risk_paise: int | None = None
    previous_at_risk_paise: int | None = None


@dataclass(frozen=True, slots=True)
class StopPreview:
    """A stop he is thinking of moving to, priced and judged; nothing moved or written.

    The same figures and the same verdict :meth:`TradeService.move_stop` would
    reach for that price at this moment: ``allowed`` is false with the refusal
    sentence when the move would be refused.
    """

    symbol: str
    display_name: str
    stop_price: Decimal
    previous_stop_price: Decimal | None
    direction: Literal["tightened", "widened", "unchanged"]
    loss_at_stop_paise: int | None
    at_risk_paise: int | None
    previous_at_risk_paise: int | None
    allowed: bool
    refusal_code: str | None = None
    refusal: str | None = None


@dataclass(frozen=True, slots=True)
class EntryCancelled:
    """An entry he cancelled. Any part that had filled stays open with its stop."""

    client_order_id: str
    display_name: str
    filled_contracts: int
    size_contracts: int
