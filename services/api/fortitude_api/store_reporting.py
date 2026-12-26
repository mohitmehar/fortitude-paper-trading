"""What Module 6 adds to the persistence seam.

Rows and the extra methods on the user, admin and system transactions. They
live here, not in ``store.py``, so Module 3's file keeps its shape and this
module can be read in one piece. ``store.py`` pulls the Protocols in.

Every method is one statement where the spec says "one query" (the trace and
the bake-off readout). The services around them never join, sum or filter rows
in Python; they only choose words and apply a bar.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from fortitude_engine.orders.result import net_result_paise

__all__ = [
    "AdminReporting",
    "AiCostRow",
    "AlertRow",
    "BakeoffRow",
    "ClosedTrade",
    "DayActivity",
    "HealthInputs",
    "KillState",
    "OpenPosition",
    "SummaryRow",
    "SystemTx",
    "TraderHealth",
    "UserReporting",
]


@dataclass(frozen=True, slots=True)
class AlertRow:
    id: UUID
    kind: str
    severity: str
    ignores_quiet_hours: bool
    title: str
    body: str
    deep_link: str | None
    payload: Mapping[str, Any]
    created_at: datetime
    push_sent_at: datetime | None
    read_at: datetime | None
    # Quiet hours kept it back and it has not been pushed yet.
    held: bool = False


@dataclass(frozen=True, slots=True)
class ClosedTrade:
    """One closed position, with everything the CSV and the summary need."""

    trade_id: UUID
    order_id: str  # the entry order's Fortitude id, FT-1124-0047
    instrument: str
    direction: Literal["long", "short"]
    opened_at: datetime
    closed_at: datetime
    entry_price: str
    exit_price: str | None
    contracts: int
    leverage: str
    fees_paise: int
    gst_paise: int
    funding_paise: int
    gross_paise: int
    exit_reason: str | None
    mode: str
    strategy_name: str | None
    symbol: str = ""
    close_order_id: str | None = None
    """The order whose fill closed it (a close, a stop or a target), when known."""

    @property
    def net_paise(self) -> int:
        """The one formula for "the result" (``net_result_paise``), so this agrees
        with the close reply, the close preview and the why page."""
        return net_result_paise(
            realised=self.gross_paise,
            fees=self.fees_paise,
            gst=self.gst_paise,
            funding=self.funding_paise,
        )


@dataclass(frozen=True, slots=True)
class OpenPosition:
    instrument: str
    side: Literal["long", "short"]
    contracts: int
    protected: bool
    unrealised_paise: int


@dataclass(frozen=True, slots=True)
class DayActivity:
    closed: Sequence[ClosedTrade]
    open_positions: Sequence[OpenPosition]
    stopouts: int
    alerts: int


@dataclass(frozen=True, slots=True)
class SummaryRow:
    trading_day: date
    body: Mapping[str, Any]
    built_at: datetime


class UserReporting(Protocol):
    user_id: UUID

    # --- C1: the one-query readout
    async def order_trace(self, order_ref: str) -> Mapping[str, Any] | None:
        """One statement. None when the order is not his or does not exist."""
        ...

    # --- N1, N2
    async def insert_alert(
        self,
        *,
        kind: str,
        severity: str,
        ignores_quiet_hours: bool,
        title: str,
        body: str,
        deep_link: str | None,
        payload: Mapping[str, Any],
        held: bool,
        now: datetime,
    ) -> UUID: ...
    async def find_alert_by_dedupe(self, dedupe_key: str) -> UUID | None: ...
    async def list_alerts(self, limit: int) -> list[AlertRow]: ...
    async def get_alert(self, alert_id: UUID) -> AlertRow | None: ...
    async def mark_alert_read(self, alert_id: UUID, now: datetime) -> bool: ...
    async def held_alerts(self) -> list[AlertRow]: ...
    async def release_alert(self, alert_id: UUID, *, pushed_at: datetime | None) -> None: ...
    async def unread_alert_count(self) -> int: ...
    async def global_kill_engaged(self) -> bool: ...

    # --- C3, C4
    async def day_activity(self, start: datetime, end: datetime, day: date) -> DayActivity: ...
    async def get_summary(self, day: date) -> SummaryRow | None: ...
    async def insert_summary(self, day: date, body: Mapping[str, Any], now: datetime) -> bool:
        """False when that day already has one (the dedupe)."""
        ...

    async def closed_trades(
        self, start: datetime | None, end: datetime | None, limit: int
    ) -> list[ClosedTrade]: ...
    async def open_position_count(self) -> int: ...
    async def fills_for_export_between(
        self, start: datetime | None, end: datetime | None, limit: int
    ) -> list[Any]: ...


@dataclass(frozen=True, slots=True)
class KillState:
    engaged: bool
    reason: str | None = None
    engaged_by: str | None = None
    engaged_at: datetime | None = None
    released_at: datetime | None = None
    released_by: str | None = None


@dataclass(frozen=True, slots=True)
class TraderHealth:
    user_id: UUID
    name: str
    last_active: datetime | None
    open_positions: int
    unprotected: int
    missed_cards: int | None


@dataclass(frozen=True, slots=True)
class HealthInputs:
    """Raw facts. None means the source does not exist yet, which is shown as
    "no data" and never as a green tick."""

    unprotected_positions: int
    heartbeats: Mapping[str, datetime] | None
    fidelity_alerts: Sequence[Mapping[str, Any]] | None
    oldest_waiting_alert_at: datetime | None
    devices_failing: int
    causes_missing: int | None
    traders: Sequence[TraderHealth] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class AiCostRow:
    user_id: UUID
    name: str
    task: str
    today_paise: int
    week_paise: int
    total_paise: int
    calls: int


@dataclass(frozen=True, slots=True)
class BakeoffRow:
    """One cell of the readout, as the single query returns it."""

    mode: str
    starting_point: str  # a starting point, or 'all'
    traders: int
    started: int
    completed: int
    repeat_traders: int
    clarity_n: int
    clarity_avg: str | None
    cards_shown: int
    cards_expired: int
    safety_incidents: int
    untagged_events: int
    ai_cost_paise: int
    active_traders: int
    fix_hours: str | None


class AdminReporting(Protocol):
    admin_id: UUID

    async def kill_state(self) -> KillState: ...
    async def engage_kill(self, *, reason: str | None, now: datetime) -> bool:
        """False when it is already engaged."""
        ...

    async def release_kill(self, *, reason: str, now: datetime) -> bool:
        """False when it was not engaged."""
        ...

    async def alert_every_trader(
        self,
        *,
        kind: str,
        title: str,
        body: str,
        deep_link: str | None,
        payload: Mapping[str, Any],
        now: datetime,
    ) -> list[UUID]:
        """One alert per active trader, ignoring quiet hours. The ids of the traders."""
        ...

    async def health_inputs(self, now: datetime) -> HealthInputs: ...
    async def log_access_for(
        self, user_ids: Sequence[UUID], purpose: str, resource: str
    ) -> None: ...

    async def ai_cost_rows(self, today: date, week_start: date) -> list[AiCostRow]: ...
    async def active_trader_count(self, since: datetime, until: datetime) -> int: ...
    async def bakeoff_rows(self, start: datetime, end: datetime) -> list[BakeoffRow]: ...
    async def set_fix_hours(self, mode: str, hours: str, now: datetime) -> None: ...


class SystemTx(Protocol):
    """``fortitude_system``: only the list of traders the scheduled jobs walk."""

    async def active_user_ids(self) -> list[UUID]: ...
    async def users_with_unsent_alerts(
        self, kinds: Sequence[str], since: datetime
    ) -> list[UUID]: ...
