"""In-memory halves of Module 6's store methods.

Mixed into ``api_fakes._User`` and ``_Admin``. The two one-query readouts (the
order trace and the bake-off) cannot be computed here without re-implementing
the SQL in Python, so these hand back what a test seeded, in exactly the shape
the SQL returns. The SQL itself is run against real Postgres in ``tests/pg``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from fortitude_api.store import FillExportRow
from fortitude_api.store_reporting import (
    AiCostRow,
    AlertRow,
    BakeoffRow,
    ClosedTrade,
    DayActivity,
    HealthInputs,
    KillState,
    SummaryRow,
)
from fortitude_core.audit import Accessor, Resource


@dataclass
class ReportingState:
    traces: dict[tuple[UUID, str], dict[str, Any]] = field(default_factory=dict)
    alerts: dict[UUID, list[dict[str, Any]]] = field(default_factory=dict)
    summaries: dict[tuple[UUID, date], SummaryRow] = field(default_factory=dict)
    trades: dict[UUID, list[ClosedTrade]] = field(default_factory=dict)
    activity: dict[UUID, DayActivity] = field(default_factory=dict)
    open_count: dict[UUID, int] = field(default_factory=dict)
    kill: KillState = field(default_factory=lambda: KillState(engaged=False))
    health: HealthInputs | None = None
    ai_rows: list[AiCostRow] = field(default_factory=list)
    active_traders: int = 0
    bakeoff: list[BakeoffRow] = field(default_factory=list)
    fix_hours: dict[str, str] = field(default_factory=dict)
    queries: list[str] = field(default_factory=list)  # one entry per readout call
    notifies: list[str] = field(default_factory=list)


def _alert(a: dict[str, Any]) -> AlertRow:
    return AlertRow(**a)


class UserReportingMixin:
    user_id: UUID
    state: Any
    s: Any

    async def order_trace(self, order_ref: str) -> Mapping[str, Any] | None:
        self.state.r.queries.append("order_trace")
        return self.state.r.traces.get((self.user_id, order_ref))  # type: ignore[no-any-return]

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
    ) -> UUID:
        aid = uuid4()
        self.state.r.alerts.setdefault(self.user_id, []).append(
            {
                "id": aid,
                "kind": kind,
                "severity": severity,
                "ignores_quiet_hours": ignores_quiet_hours,
                "title": title,
                "body": body,
                "deep_link": deep_link,
                "payload": dict(payload),
                "created_at": now,
                "push_sent_at": None,
                "read_at": None,
                "held": held,
            }
        )
        return aid

    def _mine_alerts(self) -> list[dict[str, Any]]:
        return self.state.r.alerts.setdefault(self.user_id, [])  # type: ignore[no-any-return]

    async def find_alert_by_dedupe(self, dedupe_key: str) -> UUID | None:
        for a in self._mine_alerts():
            if a["payload"].get("dedupe_key") == dedupe_key:
                return a["id"]  # type: ignore[no-any-return]
        return None

    async def list_alerts(self, limit: int) -> list[AlertRow]:
        rows = sorted(self._mine_alerts(), key=lambda a: a["created_at"], reverse=True)
        return [_alert(a) for a in rows[:limit]]

    async def get_alert(self, alert_id: UUID) -> AlertRow | None:
        return next((_alert(a) for a in self._mine_alerts() if a["id"] == alert_id), None)

    async def mark_alert_read(self, alert_id: UUID, now: datetime) -> bool:
        for a in self._mine_alerts():
            if a["id"] == alert_id and a["read_at"] is None:
                a["read_at"] = now
                return True
        return False

    async def held_alerts(self) -> list[AlertRow]:
        return [_alert(a) for a in self._mine_alerts() if a["held"]]

    async def release_alert(self, alert_id: UUID, *, pushed_at: datetime | None) -> None:
        for a in self._mine_alerts():
            if a["id"] == alert_id:
                a["held"] = False
                a["push_sent_at"] = pushed_at or a["push_sent_at"]

    async def unread_alert_count(self) -> int:
        return sum(1 for a in self._mine_alerts() if a["read_at"] is None)

    async def global_kill_engaged(self) -> bool:
        return bool(self.state.r.kill.engaged)

    async def day_activity(self, start: datetime, end: datetime, day: date) -> DayActivity:
        return self.state.r.activity.get(self.user_id) or DayActivity((), (), 0, 0)  # type: ignore[no-any-return]

    async def get_summary(self, day: date) -> SummaryRow | None:
        return self.state.r.summaries.get((self.user_id, day))  # type: ignore[no-any-return]

    async def insert_summary(self, day: date, body: Mapping[str, Any], now: datetime) -> bool:
        key = (self.user_id, day)
        if key in self.state.r.summaries:
            return False
        self.state.r.summaries[key] = SummaryRow(day, dict(body), now)
        return True

    async def closed_trades(
        self, start: datetime | None, end: datetime | None, limit: int
    ) -> list[ClosedTrade]:
        rows = [
            t
            for t in self.state.r.trades.get(self.user_id, [])
            if (start is None or t.closed_at >= start) and (end is None or t.closed_at <= end)
        ]
        return sorted(rows, key=lambda t: t.closed_at, reverse=True)[:limit]

    async def open_position_count(self) -> int:
        return int(self.state.r.open_count.get(self.user_id, 0))

    async def fills_for_export_between(
        self, start: datetime | None, end: datetime | None, limit: int
    ) -> list[Any]:
        rows: list[FillExportRow] = self.state.fills.get(self.user_id, [])
        return [
            f for f in rows if (start is None or f.ts >= start) and (end is None or f.ts <= end)
        ][:limit]


class AdminReportingMixin:
    admin_id: UUID
    state: Any
    s: Any

    async def kill_state(self) -> KillState:
        return self.state.r.kill  # type: ignore[no-any-return]

    async def engage_kill(self, *, reason: str | None, now: datetime) -> bool:
        if self.state.r.kill.engaged:
            return False
        self.state.r.kill = KillState(
            engaged=True, reason=reason, engaged_by=str(self.admin_id), engaged_at=now
        )
        self.state.r.notifies.append("fortitude_stop")
        return True

    async def release_kill(self, *, reason: str, now: datetime) -> bool:
        if not self.state.r.kill.engaged:
            return False
        self.state.r.kill = KillState(
            engaged=False, released_at=now, released_by=str(self.admin_id)
        )
        return True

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
        ids = [u.id for u in self.state.users.values() if u.role == "user" and u.status == "active"]
        for uid in ids:
            self.state.r.alerts.setdefault(uid, []).append(
                {
                    "id": uuid4(),
                    "kind": kind,
                    "severity": "critical",
                    "ignores_quiet_hours": True,
                    "title": title,
                    "body": body,
                    "deep_link": deep_link,
                    "payload": dict(payload),
                    "created_at": now,
                    "push_sent_at": None,
                    "read_at": None,
                    "held": False,
                }
            )
        return ids

    async def log_access_for(self, user_ids: Sequence[UUID], purpose: str, resource: str) -> None:
        if not purpose.strip():
            raise ValueError("access_log needs a purpose")
        for uid in user_ids:
            self.state.access_log.append(
                {
                    "user_id": uid,
                    "ts": self.s.clock(),
                    "accessor": Accessor("admin", str(self.admin_id)),
                    "resource": Resource(resource, str(uid)),
                    "purpose": purpose,
                }
            )

    async def health_inputs(self, now: datetime) -> HealthInputs:
        return self.state.r.health or HealthInputs(0, None, None, None, 0, None)  # type: ignore[no-any-return]

    async def ai_cost_rows(self, today: date, week_start: date) -> list[AiCostRow]:
        return list(self.state.r.ai_rows)

    async def active_trader_count(self, since: datetime, until: datetime) -> int:
        return int(self.state.r.active_traders)

    async def bakeoff_rows(self, start: datetime, end: datetime) -> list[BakeoffRow]:
        self.state.r.queries.append("bakeoff")
        return list(self.state.r.bakeoff)

    async def set_fix_hours(self, mode: str, hours: str, now: datetime) -> None:
        self.state.r.fix_hours[mode] = hours


class SystemMixin:
    def __init__(self, state: Any) -> None:
        self.state = state

    async def users_with_unsent_alerts(self, kinds: Sequence[str], since: datetime) -> list[UUID]:
        return list(
            {
                a["user_id"]
                for a in self.state.r.alerts
                if a["kind"] in kinds and not a["held"] and a["push_sent_at"] is None
            }
        )

    async def active_user_ids(self) -> list[UUID]:
        return [
            u.id for u in self.state.users.values() if u.role == "user" and u.status == "active"
        ]
