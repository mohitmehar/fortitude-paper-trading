"""``calendar_events`` over Postgres: the read and the curator's writes (T6).

Mixed into ``store_pg._PgUser`` (read) and ``_PgAdmin`` (read and write). The
role on the connection does the rest: ``fortitude_app`` sees live rows only,
``fortitude_admin`` sees and writes all of them (0034).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_api.store_calendar import CalendarEventRow, EventFields

__all__ = ["PgCalendarRead", "PgCalendarWrite"]

_COLUMNS = (
    "id, kind, title, instruments, ts, importance, source_url, source_note, "
    "created_by, updated_at, removed_at"
)


def _row(r: Any) -> CalendarEventRow:
    return CalendarEventRow(
        id=r.id,
        kind=r.kind,
        title=r.title,
        instruments=tuple(r.instruments),
        starts_at=r.ts,
        importance=r.importance,
        source_url=r.source_url,
        source_note=r.source_note,
        created_by=r.created_by,
        updated_at=r.updated_at,
        removed_at=r.removed_at,
    )


def _params(fields: EventFields) -> dict[str, Any]:
    return {
        "kind": fields.kind,
        "title": fields.title,
        "inst": list(fields.instruments),
        "ts": fields.starts_at,
        "imp": fields.importance,
        "url": fields.source_url,
        "note": fields.source_note,
    }


class PgCalendarRead:
    conn: AsyncConnection

    async def list_calendar(
        self,
        start: datetime,
        end: datetime,
        instrument: str | None,
        *,
        include_removed: bool = False,
    ) -> list[CalendarEventRow]:
        rows = (
            await self.conn.execute(
                text(
                    f"select {_COLUMNS} from calendar_events "  # noqa: S608 - constant columns
                    "where ts >= :start and ts < :end "
                    "and (cast(:inst as text) is null or :inst = any(instruments)) "
                    "and (:all or removed_at is null) "
                    "order by ts, title limit 500"
                ),
                {"start": start, "end": end, "inst": instrument, "all": include_removed},
            )
        ).all()
        return [_row(r) for r in rows]

    async def nyse_holidays(self) -> Sequence[tuple[date, str, time | None]]:
        rows = (
            await self.conn.execute(
                text(
                    "select date, kind, close_time_local from market_holidays "
                    "where market = 'NYSE' order by date"
                )
            )
        ).all()
        return [(r.date, r.kind, r.close_time_local) for r in rows]


class PgCalendarWrite:
    conn: AsyncConnection

    async def get_calendar_event(self, event_id: UUID) -> CalendarEventRow | None:
        row = (
            await self.conn.execute(
                text(f"select {_COLUMNS} from calendar_events where id = :id"),  # noqa: S608
                {"id": event_id},
            )
        ).one_or_none()
        return None if row is None else _row(row)

    async def find_calendar_event(
        self, kind: str, starts_at: datetime, title: str
    ) -> CalendarEventRow | None:
        row = (
            await self.conn.execute(
                text(
                    f"select {_COLUMNS} from calendar_events "  # noqa: S608
                    "where kind = :k and ts = :ts and title = :t and removed_at is null "
                    "limit 1"
                ),
                {"k": kind, "ts": starts_at, "t": title},
            )
        ).one_or_none()
        return None if row is None else _row(row)

    async def insert_calendar_event(
        self, fields: EventFields, *, created_by: UUID, now: datetime
    ) -> CalendarEventRow:
        row = (
            await self.conn.execute(
                text(
                    "insert into calendar_events "  # noqa: S608 - constant columns
                    "(kind, title, instruments, ts, importance, source_url, source_note, "
                    " created_by, created_at, updated_at) "
                    "values (:kind, :title, :inst, :ts, :imp, :url, :note, :by, :now, :now) "
                    f"returning {_COLUMNS}"
                ),
                {**_params(fields), "by": created_by, "now": now},
            )
        ).one()
        return _row(row)

    async def update_calendar_event(
        self, event_id: UUID, fields: EventFields, *, now: datetime
    ) -> CalendarEventRow | None:
        row = (
            await self.conn.execute(
                text(
                    "update calendar_events set kind = :kind, title = :title, "  # noqa: S608
                    "instruments = :inst, ts = :ts, importance = :imp, source_url = :url, "
                    "source_note = :note, updated_at = :now "
                    "where id = :id and removed_at is null "
                    f"returning {_COLUMNS}"
                ),
                {**_params(fields), "id": event_id, "now": now},
            )
        ).one_or_none()
        return None if row is None else _row(row)

    async def remove_calendar_event(
        self, event_id: UUID, *, now: datetime
    ) -> CalendarEventRow | None:
        row = (
            await self.conn.execute(
                text(
                    "update calendar_events set removed_at = :now, updated_at = :now "  # noqa: S608
                    "where id = :id and removed_at is null "
                    f"returning {_COLUMNS}"
                ),
                {"id": event_id, "now": now},
            )
        ).one_or_none()
        return None if row is None else _row(row)
