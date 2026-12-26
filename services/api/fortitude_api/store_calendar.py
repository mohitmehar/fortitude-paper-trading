"""The calendar's half of the persistence seam (T6).

``CalendarRead`` is on the user and the admin transactions; ``CalendarWrite``
on the admin transaction only, which is the same line the database draws
(0034: ``fortitude_admin`` may insert and update ``calendar_events``,
``fortitude_app`` may only read live rows). Removal is ``removed_at``, never a
DELETE, because ``event_cards`` cascades on delete.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Protocol
from uuid import UUID

__all__ = ["CalendarEventRow", "CalendarRead", "CalendarWrite", "EventFields"]


@dataclass(frozen=True, slots=True)
class CalendarEventRow:
    id: UUID
    kind: str
    title: str
    instruments: tuple[str, ...]
    starts_at: datetime  # UTC; the column is `ts`
    importance: str
    source_url: str | None
    source_note: str | None
    created_by: UUID | None
    updated_at: datetime
    removed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class EventFields:
    """What the curator writes. Validated by ``fortitude_api.calendar`` first."""

    kind: str
    title: str
    instruments: tuple[str, ...]
    starts_at: datetime
    importance: str
    source_url: str | None
    source_note: str


class CalendarRead(Protocol):
    async def list_calendar(
        self,
        start: datetime,
        end: datetime,
        instrument: str | None,
        *,
        include_removed: bool = False,
    ) -> list[CalendarEventRow]:
        """Rows with ``start <= ts < end``, soonest first. ``include_removed``
        only means something to the admin: RLS hides removed rows from the rest."""
        ...

    async def nyse_holidays(self) -> Sequence[tuple[date, str, time | None]]: ...


class CalendarWrite(Protocol):
    async def get_calendar_event(self, event_id: UUID) -> CalendarEventRow | None: ...

    async def find_calendar_event(
        self, kind: str, starts_at: datetime, title: str
    ) -> CalendarEventRow | None:
        """A live row with this kind, time and title, for an idempotent seed."""
        ...

    async def insert_calendar_event(
        self, fields: EventFields, *, created_by: UUID, now: datetime
    ) -> CalendarEventRow: ...

    async def update_calendar_event(
        self, event_id: UUID, fields: EventFields, *, now: datetime
    ) -> CalendarEventRow | None:
        """None when there is no live row with this id."""
        ...

    async def remove_calendar_event(
        self, event_id: UUID, *, now: datetime
    ) -> CalendarEventRow | None:
        """Stamp ``removed_at``. None when there is no live row with this id."""
        ...
