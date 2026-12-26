"""The nudge reads and writes (T12): his trade history, his habit tags, his holds.

Mixed into ``UserTx`` beside ``UserTrader``. Everything runs as ``fortitude_app``
under forced RLS, and the Postgres side names ``user_id`` in every query too, so
a policy mistake would still find nothing. There is no method here that takes
another user's id, and no aggregate across users (spec 04: never pooled).

Money is integer paise. A margin is derived from the entry's price, size,
contract value, frozen fx rate and leverage, all ``Decimal``, and rounded once.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

__all__ = ["CardBrief", "PastTrade", "UserNudges"]

Side = Literal["long", "short"]


@dataclass(frozen=True, slots=True)
class PastTrade:
    """One of his manual positions, open or closed, as the detectors read it."""

    position_id: UUID
    symbol: str
    side: Side
    opened_at: datetime
    closed_at: datetime | None
    #: What the card said he could lose. None for a position with no card.
    risk_paise: int | None
    #: Net of fees, GST and funding. None while open.
    result_paise: int | None
    exit_reason: str | None
    #: The open loss or gain right now; 0 once closed.
    unrealised_paise: int
    #: Margin the entry held. None when the inputs are missing.
    margin_paise: int | None


@dataclass(frozen=True, slots=True)
class CardBrief:
    """The four things a nudge needs to know about a card he built."""

    card_id: UUID
    instrument_id: UUID
    symbol: str
    side: Side
    max_loss_paise: int
    source_kind: str


class UserNudges(Protocol):
    async def nudge_history(self, since: datetime) -> list[PastTrade]:
        """His manual positions still open, or closed since ``since``, oldest first."""
        ...

    async def nudge_tags(self) -> Mapping[str, frozenset[UUID]]:
        """Pattern -> the positions tagged with it, uncleared only."""
        ...

    async def tag_open_position(
        self, instrument_id: UUID, patterns: Sequence[str], now: datetime
    ) -> int:
        """Tag his open position on this instrument. Returns how many tags were new."""
        ...

    async def tag_open_position_by_symbol(
        self, symbol: str, patterns: Sequence[str], now: datetime
    ) -> int: ...

    async def nudge_fewer(self) -> frozenset[str]:
        """The patterns he asked to see fewer of."""
        ...

    async def set_nudge_fewer(self, pattern: str, fewer: bool, now: datetime) -> None: ...

    async def card_brief(self, card_id: UUID) -> CardBrief | None: ...

    async def record_nudge_choice(
        self,
        *,
        card_id: UUID,
        pattern: str,
        action: str,
        wording_source: str,
        cost: Sequence[Mapping[str, Any]],
        now: datetime,
    ) -> None: ...

    async def nudge_hold_since(self, card_id: UUID, since: datetime) -> datetime | None:
        """When he chose "Wait 30 minutes" on this card, if it was after ``since``."""
        ...
