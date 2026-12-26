"""The seam to Module 2's paper wallet.

``open_wallet`` and ``reset_wallet`` belong to the paper venue
(``services/engine/fortitude_engine/paper``), which is not built on this
branch. The api talks to this Protocol; until the venue lands the default
``NullWallet`` reports no open positions, so account creation and reset work
for the balance record alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

__all__ = ["NullWallet", "ResetBlocked", "ResetPreview", "ResetResult", "TradeWallet", "WalletPort"]


@dataclass(frozen=True, slots=True)
class OpenPosition:
    label: str
    result_paise: int


@dataclass(frozen=True, slots=True)
class ResetPreview:
    positions: tuple[OpenPosition, ...] = ()
    # Set when the reset cannot run now.
    blocked: str | None = None  # "kill_switch" or "stale_price"
    price_age_seconds: int | None = None

    @property
    def result_paise(self) -> int:
        return sum(p.result_paise for p in self.positions)


@dataclass(frozen=True, slots=True)
class ResetResult:
    positions_closed: int
    result_paise: int


class ResetBlocked(RuntimeError):
    def __init__(self, reason: str, price_age_seconds: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.price_age_seconds = price_age_seconds


class WalletPort(Protocol):
    async def open_wallet(self, user_id: UUID, starting_paise: int) -> None: ...
    async def preview_reset(self, user_id: UUID) -> ResetPreview: ...
    async def reset_wallet(self, user_id: UUID, starting_paise: int) -> ResetResult: ...


class NullWallet:
    async def open_wallet(self, user_id: UUID, starting_paise: int) -> None:
        return None

    async def preview_reset(self, user_id: UUID) -> ResetPreview:
        return ResetPreview()

    async def reset_wallet(self, user_id: UUID, starting_paise: int) -> ResetResult:
        return ResetResult(positions_closed=0, result_paise=0)


class _ResetOps(Protocol):
    """What the wallet needs of the trade service. Narrow on purpose."""

    async def preview_reset(self, user_id: UUID) -> Any: ...
    async def reset_account(self, user_id: UUID, starting_paise: int) -> Any: ...


class TradeWallet:
    """The real wallet: reset closes the trader's positions through the engine.

    ``NullWallet`` previewed no positions and closed none, so a trader with
    open trades was told "0 closed" and kept them. This asks the trade service,
    which closes each position with an engine order (fills, fees and result
    journalled like any other close), cancels what is resting and re-bases the
    ledger with one appended row.

    Opening needs nothing: a trader's wallet is opened by their first trade,
    from ``paper_accounts.starting_paise``.
    """

    def __init__(self, trading: _ResetOps) -> None:
        self._trading = trading

    async def open_wallet(self, user_id: UUID, starting_paise: int) -> None:
        return None

    async def preview_reset(self, user_id: UUID) -> ResetPreview:
        view = await self._trading.preview_reset(user_id)
        return ResetPreview(
            positions=tuple(OpenPosition(label, result) for label, result in view.positions),
            blocked=view.blocked,
            price_age_seconds=view.price_age_seconds,
        )

    async def reset_wallet(self, user_id: UUID, starting_paise: int) -> ResetResult:
        from fortitude_engine.trading.models import ResetBlocked as EngineBlocked

        try:
            outcome = await self._trading.reset_account(user_id, starting_paise)
        except EngineBlocked as blocked:
            raise ResetBlocked(blocked.reason, blocked.price_age_seconds) from blocked
        return ResetResult(
            positions_closed=outcome.positions_closed, result_paise=outcome.result_paise
        )
