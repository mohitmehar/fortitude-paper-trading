"""Plain records the agent works with. Code-computed values only; no model text.

Nothing here knows about a database or a model. Ports (``ports.py``) hand these
in and take these out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal

EventType = Literal["FOMC", "CPI", "JOBS", "EIA", "OPEC", "RBI", "EARNINGS"]
EVENT_TYPES: Final[tuple[EventType, ...]] = (
    "FOMC",
    "CPI",
    "JOBS",
    "EIA",
    "OPEC",
    "RBI",
    "EARNINGS",
)

# The 8 beta instruments (PRD).
BETA_INSTRUMENTS: Final[tuple[str, ...]] = (
    "XAUTUSD",
    "SLVONUSD",
    "OILUSD",
    "QQQX",
    "SPYX",
    "NVDAX",
    "TSLAX",
    "AAPLX",
)

# Assumption (spec A1): defaults per event type.
DEFAULT_INSTRUMENTS: Final[dict[str, tuple[str, ...]]] = {
    "FOMC": ("XAUTUSD", "SLVONUSD", "QQQX", "SPYX"),
    "CPI": ("XAUTUSD", "SLVONUSD", "QQQX", "SPYX"),
    "JOBS": ("XAUTUSD", "SLVONUSD", "QQQX", "SPYX"),
    "EIA": ("OILUSD",),
    "OPEC": ("OILUSD",),
    "RBI": ("XAUTUSD", "SLVONUSD"),
    "EARNINGS": ("NVDAX", "TSLAX", "AAPLX", "QQQX", "SPYX"),
}

Side = Literal["long", "short"]
OwnerKind = Literal["manual", "strategy_run", "agent"]
Slot = Literal["event_24h", "event_2h", "recheck", "move"]
Outcome = Literal["proposed", "noop", "abstained", "error"]


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    id: str
    kind: str
    ts: datetime
    instruments: tuple[str, ...]
    title: str  # untrusted text: never reaches a prompt unscreened
    result: str | None = None  # entered by hand after the event


@dataclass(frozen=True, slots=True)
class InstrumentSpec:
    symbol: str
    # Rupees one whole price unit is worth per contract (contract value x USDINR).
    rupees_per_unit: Decimal
    min_size: int = 1
    typical_daily_move_pct: Decimal = Decimal("0.01")
    funding_rate_per_interval: Decimal | None = None
    funding_interval_hours: int = 8


@dataclass(frozen=True, slots=True)
class PriceTick:
    symbol: str
    price: Decimal
    ts: datetime


@dataclass(frozen=True, slots=True)
class Position:
    instrument: str
    side: Side
    size: int
    entry_price: Decimal
    mark_price: Decimal
    stop_price: Decimal
    owner_kind: OwnerKind
    rupees_per_unit: Decimal
    margin_paise: int = 0

    @property
    def notional_paise(self) -> int:
        """Whole paise, rounded down: this feeds a display figure, not a limit."""
        return int(self.mark_price * self.rupees_per_unit * self.size * 100)

    @property
    def stop_distance(self) -> Decimal:
        return abs(self.entry_price - self.stop_price)


@dataclass(frozen=True, slots=True)
class PastMove:
    """How far an instrument moved in the window after one past event (signed fraction)."""

    event_id: str
    event_ts: datetime
    move: Decimal


@dataclass(frozen=True, slots=True)
class EventTrade:
    """One of his own fills within the window around a past event."""

    instrument: str
    event_ts: datetime
    fill_ts: datetime
    pnl_paise: int


@dataclass(frozen=True, slots=True)
class WalletFigure:
    """A summary figure. No addresses and no labels exist on this type, on purpose."""

    kind: str
    line: str  # facts, no direction: "12 transfers over US$5m; 2x the 7-day average"
    source: str
    observed_at: datetime
    threshold_crossed: bool = False


@dataclass(frozen=True, slots=True)
class UntrustedItem:
    """Text we did not write: headline, calendar title, event text, a note."""

    kind: str
    text: str
    source: str = ""


@dataclass(frozen=True, slots=True)
class OpenCard:
    """An open agent card, as code knows it. No model prose."""

    card_id: str
    instrument: str
    side: Side
    status: str
    created_at: datetime
    expires_at: datetime
    entry_price: Decimal
    stop_distance: Decimal
    invalidation: dict[str, str] = field(default_factory=dict)
    reduce_only: bool = False
