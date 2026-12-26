"""The engine's half of the venue seam.

``fortitude_core.venues.base`` has landed, so everything it defines is taken
from there and defined nowhere else: the market-data protocol, the order book,
the price snapshot, the product spec, the feed state, the hours profile. This
module re-exports them, so a call site in the engine still has one name to
import, and adds the part core does not define — **the order-side request and
reply types the engine actually drives.**

It replaces ``venues_shim.py``, which existed because ``base.py`` had not
landed when Module 2 branched. Two of the shim's names turned out not to be
re-exportable, and both are worth stating rather than quietly papering over:

- **The shim's ``Venue`` is not core's ``Venue``.** Core's is the narrow
  outward contract: ``place_bracket(*, client_order_id, symbol, side, ...)``,
  prices as keyword arguments, and ``close_position``, ``fills`` and
  ``balance``. The engine drives a bracket as one :class:`BracketRequest` and
  reads back :class:`VenueOrder`, :class:`VenueFill`, :class:`VenuePosition`
  and :class:`WalletSnapshot`, none of which core declares. That richer
  protocol is :class:`OrderVenue` here, and it is deliberately **not** called
  ``Venue``: two protocols of that name with different shapes is what made the
  shim confusing in the first place.
- **The shim's ``VenueMarketData`` is not core's either.** Core's is the async
  adapter over the venue's public endpoints, keyed on symbol. The paper venue
  needs the narrow synchronous view of what has already been ingested, keyed on
  ``instrument_id``. That is :class:`EngineFeed`; core's ``VenueMarketData`` is
  re-exported beside it, under its own name.

Neither mismatch is the engine's to settle — ``packages/core-py`` has another
owner, and the note is in ``docs/schema-requests/module-2.md``.

The protocol is the spec's (Module 2, "Interfaces"), with the signer removed:
in the beta the only implementation is :class:`fortitude_engine.paper.PaperVenue`,
which never reaches the network.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import ClassVar, Literal, Protocol, runtime_checkable
from uuid import UUID

from fortitude_core.money import Paise
from fortitude_core.venues.base import (
    Candle,
    CandleSeries,
    FeedState,
    FundingRate,
    MarketHoursProfile,
    OrderBook,
    OrderBookLevel,
    PriceSnapshot,
    ProductSpec,
    Resolution,
    VenueMarketData,
    VenueName,
)
from fortitude_engine.contracts import DEFAULT_MARGIN_MODE, MarginMode

__all__ = [
    "AccountEvent",
    "BracketRequest",
    "CancelAck",
    "Candle",
    "CandleSeries",
    "EditBracketRequest",
    "EngineFeed",
    "FeedState",
    "FundingRate",
    "Liquidity",
    "MarketHoursProfile",
    "OrderBook",
    "OrderBookLevel",
    "OrderRequest",
    "OrderRole",
    "OrderType",
    "OrderVenue",
    "PriceSnapshot",
    "ProductSpec",
    "RejectCode",
    "Resolution",
    "Side",
    "TimeInForce",
    "VenueFill",
    "VenueMarketData",
    "VenueName",
    "VenueOrder",
    "VenueOrderAck",
    "VenueOrderState",
    "VenuePosition",
    "WalletSnapshot",
]

Side = Literal["long", "short"]
OrderRole = Literal["entry", "stop", "target", "close", "protective_stop"]
Liquidity = Literal["maker", "taker", "forced"]

OrderType = Literal["market", "limit", "stop_market", "stop_limit"]
"""D3: market, limit and stop-limit entries, and a stop-market exit. No trailing."""

TimeInForce = Literal["gtc", "ioc", "fok"]

VenueOrderState = Literal[
    "accepted",
    "resting",
    "triggered",
    "partly_filled",
    "filled",
    "cancelled",
    "rejected",
]

RejectCode = Literal[
    "BELOW_MIN_SIZE",
    "BAD_TICK",
    "BAD_SIZE",
    "LEVERAGE_ABOVE_CAP",
    "INSUFFICIENT_MARGIN",
    "STALE_BOOK",
    "NO_STOP_ON_ENTRY",
    "POST_ONLY_WOULD_CROSS",
    "REDUCE_ONLY_NO_POSITION",
    "FOK_NOT_FILLABLE",
    "STOP_ON_WRONG_SIDE",
    "NO_LIQUIDITY",
    "NO_FX",
    "NO_MARK",
    "UNKNOWN_INSTRUMENT",
    "DUPLICATE_CLIENT_ORDER_ID",
    "DEPTH_EXHAUSTED",
    "NOT_FOUND",
    "ALREADY_TERMINAL",
]


@dataclass(frozen=True, slots=True)
class OrderRequest:
    """One order, with its Fortitude id already on it.

    ``client_order_id`` is minted before the request is built, never by the
    venue, which is what makes a retry safe and a restart recoverable (R12).
    """

    client_order_id: str
    user_id: UUID
    instrument_id: UUID
    side: Side
    role: OrderRole
    order_type: OrderType
    size_contracts: int
    leverage: Decimal
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    time_in_force: TimeInForce = "gtc"
    post_only: bool = False
    reduce_only: bool = False
    trigger_method: Literal["mark_price"] = "mark_price"
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE

    @property
    def is_exit(self) -> bool:
        """R13: an exit is never blocked by anything."""
        return self.role in ("stop", "target", "close", "protective_stop")


@dataclass(frozen=True, slots=True)
class BracketRequest:
    """Entry, stop and target as one request (spec: Paper venue 1, step 5)."""

    entry: OrderRequest
    stop: OrderRequest
    target: OrderRequest | None = None


@dataclass(frozen=True, slots=True)
class EditBracketRequest:
    """Resize a bracket's children, or move its stop, in place.

    Resizing follows a partial fill. ``stop_price`` moves the resting stop to a
    new trigger **in place**: the same order and the same Fortitude id, never a
    cancel followed by a new one, so there is no instant at which the position
    has no stop (rule 2). A move the venue refuses leaves the old stop exactly
    where it was.

    ``stop_client_order_id`` names the stop when it is no longer the bracket's
    original one (the reconciler put a protective stop back).
    """

    entry_client_order_id: str
    stop_size_contracts: int
    target_size_contracts: int | None = None
    stop_price: Decimal | None = None
    stop_client_order_id: str | None = None


@dataclass(frozen=True, slots=True)
class VenueOrderAck:
    """Accepted or rejected, with a reason code when rejected."""

    client_order_id: str
    accepted: bool
    venue_order_id: str | None = None
    reason: RejectCode | None = None


@dataclass(frozen=True, slots=True)
class CancelAck:
    client_order_id: str
    cancelled: bool
    reason: RejectCode | None = None


@dataclass(frozen=True, slots=True)
class VenueFill:
    """One fill. ``fx_rate`` is frozen on the row so a figure recomputes exactly."""

    venue_fill_id: str
    client_order_id: str
    instrument_id: UUID
    price: Decimal
    size_contracts: int
    fee_usd: Decimal
    fee_paise: Paise
    gst_paise: Paise
    liquidity: Liquidity
    fx_rate: Decimal
    ts: datetime


@dataclass(frozen=True, slots=True)
class VenueOrder:
    """The venue's own view of an order, as a reconcile reads it."""

    client_order_id: str
    venue_order_id: str
    instrument_id: UUID
    side: Side
    role: OrderRole
    order_type: OrderType
    size_contracts: int
    filled_contracts: int
    state: VenueOrderState
    limit_price: Decimal | None
    stop_price: Decimal | None
    reduce_only: bool
    leverage: Decimal
    reason: RejectCode | None = None
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE

    @property
    def is_open(self) -> bool:
        return self.state in ("accepted", "resting", "triggered", "partly_filled")


@dataclass(frozen=True, slots=True)
class VenuePosition:
    """Signed size: negative is short. Zero means closed."""

    instrument_id: UUID
    size_contracts: int
    avg_entry: Decimal
    leverage: Decimal
    margin_paise: Paise
    unrealised_paise: Paise
    liquidation_price: Decimal | None
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE


@dataclass(frozen=True, slots=True)
class WalletSnapshot:
    """Balance is the ledger sum; equity adds unrealised P&L at mark."""

    balance_paise: Paise
    equity_paise: Paise
    locked_margin_paise: Paise
    free_paise: Paise


@dataclass(frozen=True, slots=True)
class AccountEvent:
    """One row on the account event stream. ``name`` is ``noun.verb_past``."""

    name: str
    user_id: UUID
    at: datetime
    props: dict[str, object] = field(default_factory=dict)


@runtime_checkable
class EngineFeed(Protocol):
    """What has already been ingested, as the paper venue reads it.

    Narrow and synchronous on purpose: by the time a fill is being priced the
    book is already in memory, and a protocol that could await here would be a
    protocol that could fetch — which is exactly what core's
    :class:`~fortitude_core.venues.base.VenueMarketData` exists to keep on the
    other side of the seam. Keyed on ``instrument_id`` rather than symbol,
    because that is what an :class:`OrderRequest` carries.
    """

    def order_book(self, instrument_id: UUID) -> object | None: ...
    def mark(self, instrument_id: UUID) -> tuple[Decimal, datetime] | None: ...
    def funding_rate(self, instrument_id: UUID) -> Decimal | None: ...
    def usd_inr(self) -> Decimal | None: ...


@runtime_checkable
class OrderVenue(Protocol):
    """The only way an order reaches a venue (CLAUDE.md, Venue adapter seam)."""

    #: ``VenueName`` rather than ``str`` since RECONCILE item 2's last line was
    #: closed: core's enum now has ``PAPER``, so the order side names its venue
    #: in the seam's own type instead of a bare string nobody could check.
    venue: ClassVar[VenueName]

    async def set_leverage(self, instrument_id: UUID, leverage: Decimal) -> None: ...
    async def place_bracket(self, req: BracketRequest) -> VenueOrderAck: ...
    async def place_order(self, req: OrderRequest) -> VenueOrderAck: ...
    async def edit_bracket(self, req: EditBracketRequest) -> VenueOrderAck: ...
    async def cancel_order(self, client_order_id: str) -> CancelAck: ...
    async def get_order_by_client_id(self, client_order_id: str) -> VenueOrder | None: ...
    async def open_orders(self) -> list[VenueOrder]: ...
    async def positions(self) -> list[VenuePosition]: ...
    async def wallet(self) -> WalletSnapshot: ...
    async def fills_since(self, since: datetime) -> list[VenueFill]: ...
    def events(self) -> AsyncIterator[AccountEvent]: ...
