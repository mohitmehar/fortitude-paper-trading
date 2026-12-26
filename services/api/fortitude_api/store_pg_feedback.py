"""``feedback`` over Postgres (Z4).

``PgUserFeedback`` is mixed into ``store_pg._PgUser`` and runs as
``fortitude_app`` under forced RLS; every query names ``user_id`` as well.
``PgAdminFeedback`` is mixed into ``_PgAdmin`` and runs as ``fortitude_admin``,
which may only read (0036). Nothing here deletes or edits a note.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_api.store_feedback import FeedbackRow

__all__ = ["PgAdminFeedback", "PgUserFeedback"]


def _row(r: Any, *, with_contact: bool = False) -> FeedbackRow:
    contact = with_contact and bool(r.contact_ok)
    return FeedbackRow(
        id=r.id,
        user_id=r.user_id,
        message=r.message,
        screen=r.screen_id,
        path=r.path,
        contact_ok=bool(r.contact_ok),
        created_at=r.created_at,
        display_name=r.display_name if contact else None,
        email=r.email if contact else None,
    )


class PgUserFeedback:
    conn: AsyncConnection
    user_id: UUID

    async def insert_feedback(
        self,
        *,
        message: str,
        screen: str | None,
        path: str | None,
        contact_ok: bool,
        now: datetime,
    ) -> FeedbackRow:
        r = (
            await self.conn.execute(
                text(
                    'insert into feedback (user_id, screen_id, "text", path, contact_ok,'
                    " created_at)"
                    " values (:u, :s, :m, :p, :c, :now)"
                    ' returning id, user_id, screen_id, "text" as message, path, contact_ok,'
                    " created_at"
                ),
                {
                    "u": self.user_id,
                    "s": screen,
                    "m": message,
                    "p": path,
                    "c": contact_ok,
                    "now": now,
                },
            )
        ).one()
        return _row(r)

    async def feedback_since(self, since: datetime) -> int:
        n = (
            await self.conn.execute(
                text("select count(*) from feedback where user_id = :u and created_at >= :t"),
                {"u": self.user_id, "t": since},
            )
        ).scalar_one()
        return int(n)


class PgAdminFeedback:
    conn: AsyncConnection

    async def list_feedback(self, *, limit: int, offset: int) -> list[FeedbackRow]:
        rows = (
            await self.conn.execute(
                text(
                    'select f.id, f.user_id, f.screen_id, f."text" as message, f.path,'
                    " f.contact_ok, f.created_at, u.display_name, u.email"
                    " from feedback f left join users u on u.id = f.user_id"
                    " order by f.created_at desc, f.id limit :l offset :o"
                ),
                {"l": limit, "o": offset},
            )
        ).all()
        return [_row(r, with_contact=True) for r in rows]

    async def count_feedback(self) -> int:
        return int((await self.conn.execute(text("select count(*) from feedback"))).scalar_one())
