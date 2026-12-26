"""The seam between the trade routes and the engine's trade service.

The routes hold no engine objects of their own: they are handed a
:class:`TradingPort`, the way they are handed a ``RulesPort`` or a
``WalletPort``. In production it is :class:`fortitude_api.engine_trading.
EngineTrading`, which sends every session call to the engine's one
:class:`fortitude_engine.trading.service.TradeService` (ADR 0012); locally it is
that service itself. Either way the service reaches an order only through
``OrderEngine``. Until a service is wired (tests, a build with no database) the
port refuses with a plain sentence rather than inventing an answer.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal, NoReturn, Protocol
from uuid import UUID

from fortitude_api import trade_copy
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
)
from fortitude_engine.trading.stopodds import StopOdds

__all__ = ["TradingPort", "UnavailableTrading"]


class TradingPort(Protocol):
    async def instruments(self, user_id: UUID) -> list[InstrumentView]: ...

    async def candles(
        self, user_id: UUID, symbol: str, interval: str, range_: str
    ) -> CandlesResult: ...

    async def stop_odds(
        self, user_id: UUID, symbol: str, stop_pct: Decimal, days: int
    ) -> StopOdds: ...

    async def build_card(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        stop: Decimal,
        risk_paise: int | None,
        leverage: int | None,
        target: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
    ) -> CardResult: ...

    async def sized_card(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        capital_paise: int,
        leverage: int,
        target_multiple: Decimal,
        hold_days: Decimal = Decimal(1),
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
        odds_days: int = 90,
    ) -> SizedCard: ...

    async def leverage_context(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        stop: Decimal,
        risk_paise: int,
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
    ) -> LeverageContext: ...

    async def review_signal(self, user_id: UUID, signal_id: UUID) -> CardResult: ...

    async def account(self, user_id: UUID) -> AccountView: ...

    async def place_order(self, user_id: UUID, card_id: UUID) -> PlaceResult: ...

    async def positions(self, user_id: UUID) -> list[PositionView]: ...

    async def orders(self, user_id: UUID, limit: int) -> list[OrderView]: ...
    async def stop_state(self, user_id: UUID) -> StopStateView: ...

    async def stop_everything(
        self, user_id: UUID, *, reason: str = "user_pressed_stop"
    ) -> StopReceiptView: ...

    async def resume(self, user_id: UUID, owner_id: UUID | None = None) -> ResumedView: ...

    async def close_all_preview(self, user_id: UUID) -> ClosePreviewView: ...

    async def close_all_execute(self, user_id: UUID, token: UUID) -> CloseAllOutcome: ...

    async def close_position_preview(self, user_id: UUID, symbol: str) -> ClosePositionPreview: ...

    async def close_position(self, user_id: UUID, symbol: str) -> PositionClosed: ...

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved: ...

    async def stop_preview(self, user_id: UUID, symbol: str, stop: Decimal) -> StopPreview: ...

    async def cancel_entry(self, user_id: UUID, client_order_id: str) -> EntryCancelled: ...


class UnavailableTrading:
    """Every call refuses. The default until a real service is wired."""

    def _no(self) -> NoReturn:
        # Imported here: context imports this module for its default.
        from fortitude_api.context import ServiceError

        raise ServiceError(503, trade_copy.TRADING_UNAVAILABLE, code="trading_unavailable")

    async def instruments(self, user_id: UUID) -> list[InstrumentView]:
        self._no()

    async def candles(
        self, user_id: UUID, symbol: str, interval: str, range_: str
    ) -> CandlesResult:
        self._no()

    async def stop_odds(self, user_id: UUID, symbol: str, stop_pct: Decimal, days: int) -> StopOdds:
        self._no()

    async def build_card(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        stop: Decimal,
        risk_paise: int | None,
        leverage: int | None,
        target: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
    ) -> CardResult:
        self._no()

    async def sized_card(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        capital_paise: int,
        leverage: int,
        target_multiple: Decimal,
        hold_days: Decimal = Decimal(1),
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
        odds_days: int = 90,
    ) -> SizedCard:
        self._no()

    async def leverage_context(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        stop: Decimal,
        risk_paise: int,
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
    ) -> LeverageContext:
        self._no()

    async def review_signal(self, user_id: UUID, signal_id: UUID) -> CardResult:
        self._no()

    async def account(self, user_id: UUID) -> AccountView:
        self._no()

    async def place_order(self, user_id: UUID, card_id: UUID) -> PlaceResult:
        self._no()

    async def positions(self, user_id: UUID) -> list[PositionView]:
        self._no()

    async def orders(self, user_id: UUID, limit: int) -> list[OrderView]:
        self._no()

    async def stop_state(self, user_id: UUID) -> StopStateView:
        self._no()

    async def stop_everything(
        self, user_id: UUID, *, reason: str = "user_pressed_stop"
    ) -> StopReceiptView:
        self._no()

    async def resume(self, user_id: UUID, owner_id: UUID | None = None) -> ResumedView:
        self._no()

    async def close_all_preview(self, user_id: UUID) -> ClosePreviewView:
        self._no()

    async def close_all_execute(self, user_id: UUID, token: UUID) -> CloseAllOutcome:
        self._no()

    async def close_position_preview(self, user_id: UUID, symbol: str) -> ClosePositionPreview:
        self._no()

    async def close_position(self, user_id: UUID, symbol: str) -> PositionClosed:
        self._no()

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved:
        self._no()

    async def stop_preview(self, user_id: UUID, symbol: str, stop: Decimal) -> StopPreview:
        self._no()

    async def cancel_entry(self, user_id: UUID, client_order_id: str) -> EntryCancelled:
        self._no()
