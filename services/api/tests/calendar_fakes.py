"""In-memory halves of the calendar's store methods (``store_calendar``).

``CalendarReadMixin`` goes on the fake user and admin transactions,
``CalendarWriteMixin`` on the admin one only, matching the grants in 0034. The
user read hides removed rows the way the ``calendar_events_read`` policy does;
the real policy is tested against Postgres in ``tests/pg``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from typing import Any
from uuid import UUID, uuid4

from fortitude_api.store_calendar import CalendarEventRow, EventFields


@dataclass
class CalendarState:
    rows: dict[UUID, CalendarEventRow] = field(default_factory=dict)
    holidays: list[tuple[date, str, time | None]] = field(default_factory=list)


class CalendarReadMixin:
    state: Any
    _sees_removed: bool = False

    async def list_calendar(
        self,
        start: datetime,
        end: datetime,
        instrument: str | None,
        *,
        include_removed: bool = False,
    ) -> list[CalendarEventRow]:
        rows = [
            r
            for r in self.state.cal.rows.values()
            if start <= r.starts_at < end
            and (instrument is None or instrument in r.instruments)
            and (r.removed_at is None or (self._sees_removed and include_removed))
        ]
        return sorted(rows, key=lambda r: (r.starts_at, r.title))

    async def nyse_holidays(self) -> Sequence[tuple[date, str, time | None]]:
        return list(self.state.cal.holidays)


class CalendarWriteMixin:
    state: Any
    _sees_removed: bool = True

    async def get_calendar_event(self, event_id: UUID) -> CalendarEventRow | None:
        return self.state.cal.rows.get(event_id)  # type: ignore[no-any-return]

    async def find_calendar_event(
        self, kind: str, starts_at: datetime, title: str
    ) -> CalendarEventRow | None:
        for r in self.state.cal.rows.values():
            if (r.kind, r.starts_at, r.title) == (kind, starts_at, title) and r.removed_at is None:
                return r  # type: ignore[no-any-return]
        return None

    async def insert_calendar_event(
        self, fields: EventFields, *, created_by: UUID, now: datetime
    ) -> CalendarEventRow:
        row = CalendarEventRow(
            id=uuid4(),
            kind=fields.kind,
            title=fields.title,
            instruments=fields.instruments,
            starts_at=fields.starts_at,
            importance=fields.importance,
            source_url=fields.source_url,
            source_note=fields.source_note,
            created_by=created_by,
            updated_at=now,
        )
        self.state.cal.rows[row.id] = row
        return row

    async def update_calendar_event(
        self, event_id: UUID, fields: EventFields, *, now: datetime
    ) -> CalendarEventRow | None:
        old = self.state.cal.rows.get(event_id)
        if old is None or old.removed_at is not None:
            return None
        row = replace(
            old,
            kind=fields.kind,
            title=fields.title,
            instruments=fields.instruments,
            starts_at=fields.starts_at,
            importance=fields.importance,
            source_url=fields.source_url,
            source_note=fields.source_note,
            updated_at=now,
        )
        self.state.cal.rows[event_id] = row
        return row

    async def remove_calendar_event(
        self, event_id: UUID, *, now: datetime
    ) -> CalendarEventRow | None:
        old = self.state.cal.rows.get(event_id)
        if old is None or old.removed_at is not None:
            return None
        row = replace(old, removed_at=now, updated_at=now)
        self.state.cal.rows[event_id] = row
        return row
