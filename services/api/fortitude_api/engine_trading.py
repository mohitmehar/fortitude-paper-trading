"""The api's ``TradingPort`` when the engine owns the paper venue.

The venue and the order engine have one owner, the engine process
(``fortitude_engine.trading.bridge`` explains why). This port is what the api's
routes hold in production:

* **Calls that need a trader's live session** - a card, the leverage ladder, an
  order, the balance, the positions, STOP and resume, every close, a stop move,
  a cancel, the practice reset - go to the engine over loopback and run on the
  session its stop watcher advances.
* **Reads that need no session** - instruments, candles, stop odds, the order
  list, the STOP state - stay here, on the api's own database role, so
  row-level security keeps scoping them to the signed-in trader.

**When the engine cannot be reached** (the connection is refused: it is
restarting, or down), entries fail closed with the usual plain sentence (rule
11), and exits do not: STOP, a close, a cancel, a stop move and their previews
run on the api's in-process service instead, so a trader can always get out.
That service builds the trader's session under the same advisory lock the
engine takes, and drops it again when the call ends, so the api never keeps a
second copy of anyone's venue. Positions and the balance fall back the same
way, so a screen still loads.

A request that may have reached the engine (a timeout after sending, a 5xx) is
never run a second time here: the engine may already have done it.

The standby watcher (:meth:`EngineTrading.standby_pass`) covers the last case:
if the engine stays unreachable, the api advances exposed traders itself so a
stop still fires, and lets go the moment the engine answers again.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, Final, Literal, NoReturn, TypeVar
from uuid import UUID

import structlog

from fortitude_api import trade_copy
from fortitude_core.net.engine_bridge import EngineBridgeClient, EngineFailed, EngineUnreachable
from fortitude_engine.trading import wire
from fortitude_engine.trading.bridge import result_type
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
    ResetBlocked,
    ResetOutcome,
    ResetPreviewView,
    ResumedView,
    SizedCard,
    StopMoved,
    StopPreview,
    StopReceiptView,
    StopStateView,
    TradeRefusal,
)
from fortitude_engine.trading.service import TradeService
from fortitude_engine.trading.stopodds import StopOdds

__all__ = ["EXIT_FALLBACK", "READ_FALLBACK", "EngineTrading"]

log = structlog.get_logger(__name__)

T = TypeVar("T")

#: Run here when the engine cannot be reached: nothing blocks getting out.
EXIT_FALLBACK: Final = frozenset(
    {
        "stop_everything",
        "close_all_preview",
        "close_all_execute",
        "close_position_preview",
        "close_position",
        "move_stop",
        "stop_preview",
        "cancel_entry",
    }
)
#: Also run here when the engine cannot be reached, so a screen still loads.
READ_FALLBACK: Final = frozenset({"account", "positions"})

#: Assumption: three missed health checks at the api's 5 s beat (about 15 s)
#: before the api starts advancing stops itself.
STANDBY_AFTER_MISSES: Final = 3


def _unavailable() -> NoReturn:
    # Imported here: context imports trade_port, which this module sits beside.
    from fortitude_api.context import ServiceError

    raise ServiceError(503, trade_copy.TRADING_UNAVAILABLE, code="trading_unavailable")


class EngineTrading:
    """``TradingPort``: the engine for sessions, the api's own service for plain reads."""

    def __init__(self, local: TradeService, client: EngineBridgeClient) -> None:
        self.local = local
        self.client = client
        self._misses = 0
        self.standby = False

    # ------------------------------------------------------------------
    # the bridge
    # ------------------------------------------------------------------
    async def _call(
        self,
        method: str,
        user_id: UUID,
        local: Callable[[], Awaitable[T]] | None = None,
        **args: Any,
    ) -> T:
        payload = {"user_id": str(user_id), "args": {k: wire.encode(v) for k, v in args.items()}}
        try:
            body = await self.client.call(method, payload)
        except EngineUnreachable:
            if local is None:
                log.warning("trade_bridge.unreachable", method=method, fallback="refused")
                _unavailable()
            log.warning("trade_bridge.unreachable", method=method, fallback="local")
            try:
                return await local()
            finally:
                if not self.standby:
                    # Never keep a second copy of his venue in this process.
                    self.local.host.sessions.pop(user_id, None)
        except EngineFailed as error:
            # It may have reached the engine, so it is not run again here.
            log.error("trade_bridge.failed", method=method, error=str(error))
            _unavailable()
        if "refusal" in body:
            r = body["refusal"]
            raise TradeRefusal(int(r["status"]), str(r["code"]), str(r["message"]))
        if "reset_blocked" in body:
            b = body["reset_blocked"]
            raise ResetBlocked(b["reason"], b.get("price_age_seconds"))
        value: T = wire.decode(result_type(TradeService, method), body["value"])
        return value

    # ------------------------------------------------------------------
    # the standby watcher
    # ------------------------------------------------------------------
    async def standby_pass(self) -> None:
        """One beat of the api's 5 s loop: is the engine there, and if not, cover for it."""
        if await self.client.healthy():
            if self.standby:
                log.info("trade_bridge.standby_off")
                # The engine is back and owns every session again.
                self.local.host.sessions.clear()
            self._misses = 0
            self.standby = False
            return
        self._misses += 1
        if self._misses < STANDBY_AFTER_MISSES:
            return
        if not self.standby:
            log.error("trade_bridge.standby_on", misses=self._misses)
        self.standby = True
        await self.local.poll_sessions()

    async def aclose(self) -> None:
        await self.local.aclose()

    # ------------------------------------------------------------------
    # plain reads: the api's own role, no session
    # ------------------------------------------------------------------
    async def instruments(self, user_id: UUID) -> list[InstrumentView]:
        return await self.local.instruments(user_id)

    async def candles(
        self, user_id: UUID, symbol: str, interval: str, range_: str
    ) -> CandlesResult:
        return await self.local.candles(user_id, symbol, interval, range_)

    async def stop_odds(self, user_id: UUID, symbol: str, stop_pct: Decimal, days: int) -> StopOdds:
        return await self.local.stop_odds(user_id, symbol, stop_pct, days)

    async def orders(self, user_id: UUID, limit: int) -> list[OrderView]:
        return await self.local.orders(user_id, limit)

    async def stop_state(self, user_id: UUID) -> StopStateView:
        return await self.local.stop_state(user_id)

    # ------------------------------------------------------------------
    # entries: the engine, or nothing (rule 11)
    # ------------------------------------------------------------------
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
        return await self._call(
            "build_card",
            user_id,
            symbol=symbol,
            side=side,
            stop=stop,
            risk_paise=risk_paise,
            leverage=leverage,
            target=target,
            hold_days=hold_days,
            margin_mode=margin_mode,
            entry=entry,
        )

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
        return await self._call(
            "sized_card",
            user_id,
            symbol=symbol,
            side=side,
            capital_paise=capital_paise,
            leverage=leverage,
            target_multiple=target_multiple,
            hold_days=hold_days,
            margin_mode=margin_mode,
            entry=entry,
            odds_days=odds_days,
        )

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
        return await self._call(
            "leverage_context",
            user_id,
            symbol=symbol,
            side=side,
            stop=stop,
            risk_paise=risk_paise,
            margin_mode=margin_mode,
            entry=entry,
            hold_days=hold_days,
        )

    async def review_signal(self, user_id: UUID, signal_id: UUID) -> CardResult:
        return await self._call("review_signal", user_id, signal_id=signal_id)

    async def place_order(self, user_id: UUID, card_id: UUID) -> PlaceResult:
        return await self._call("place_order", user_id, card_id=card_id)

    async def resume(self, user_id: UUID, owner_id: UUID | None = None) -> ResumedView:
        return await self._call("resume", user_id, owner_id=owner_id)

    async def preview_reset(self, user_id: UUID) -> ResetPreviewView:
        return await self._call("preview_reset", user_id)

    async def reset_account(self, user_id: UUID, starting_paise: int) -> ResetOutcome:
        return await self._call("reset_account", user_id, starting_paise=starting_paise)

    # ------------------------------------------------------------------
    # reads that need his session: the engine, or here if it is down
    # ------------------------------------------------------------------
    async def account(self, user_id: UUID) -> AccountView:
        return await self._call("account", user_id, lambda: self.local.account(user_id))

    async def positions(self, user_id: UUID) -> list[PositionView]:
        return await self._call("positions", user_id, lambda: self.local.positions(user_id))

    # ------------------------------------------------------------------
    # exits: the engine, or here if it is down (rule 11)
    # ------------------------------------------------------------------
    async def stop_everything(
        self, user_id: UUID, *, reason: str = "user_pressed_stop"
    ) -> StopReceiptView:
        return await self._call(
            "stop_everything",
            user_id,
            lambda: self.local.stop_everything(user_id, reason=reason),
            reason=reason,
        )

    async def close_all_preview(self, user_id: UUID) -> ClosePreviewView:
        return await self._call(
            "close_all_preview", user_id, lambda: self.local.close_all_preview(user_id)
        )

    async def close_all_execute(self, user_id: UUID, token: UUID) -> CloseAllOutcome:
        return await self._call(
            "close_all_execute",
            user_id,
            lambda: self.local.close_all_execute(user_id, token),
            token=token,
        )

    async def close_position_preview(self, user_id: UUID, symbol: str) -> ClosePositionPreview:
        return await self._call(
            "close_position_preview",
            user_id,
            lambda: self.local.close_position_preview(user_id, symbol),
            symbol=symbol,
        )

    async def close_position(self, user_id: UUID, symbol: str) -> PositionClosed:
        return await self._call(
            "close_position",
            user_id,
            lambda: self.local.close_position(user_id, symbol),
            symbol=symbol,
        )

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved:
        return await self._call(
            "move_stop",
            user_id,
            lambda: self.local.move_stop(user_id, symbol, stop),
            symbol=symbol,
            stop=stop,
        )

    async def stop_preview(self, user_id: UUID, symbol: str, stop: Decimal) -> StopPreview:
        return await self._call(
            "stop_preview",
            user_id,
            lambda: self.local.stop_preview(user_id, symbol, stop),
            symbol=symbol,
            stop=stop,
        )

    async def cancel_entry(self, user_id: UUID, client_order_id: str) -> EntryCancelled:
        return await self._call(
            "cancel_entry",
            user_id,
            lambda: self.local.cancel_entry(user_id, client_order_id),
            client_order_id=client_order_id,
        )
