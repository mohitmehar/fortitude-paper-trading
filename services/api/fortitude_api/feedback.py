"""Feedback from inside the app (Z4): stored, read by the team, sent nowhere.

A note is a row in ``feedback`` and an ``feedback.sent`` audit row, in one
transaction (rule 6). There is no model call on this path and nothing is
emailed or posted to a third party (rule 8): the team reads notes on the admin
screen. Only a note that says "you can contact me" shows the sender's name and
email there; every other note shows who sent it by id only.

The rate limit counts his own rows, so a restart cannot reset it.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from fortitude_api.context import Ctx, ServiceError
from fortitude_api.store import AdminTx, UserTx
from fortitude_api.store_feedback import FeedbackRow
from fortitude_core.audit import Accessor, Actor, Resource, Subject

__all__ = ["admin_list", "send"]

SENT = "Sent. Thank you, we read every note."
TOO_MANY = "That is a lot of notes in a short time. Try again a little later."


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


async def send(
    ctx: Ctx,
    tx: UserTx,
    *,
    message: str,
    screen: str | None,
    path: str | None,
    contact_ok: bool,
) -> dict[str, Any]:
    text = message.strip()
    if not text:
        raise ServiceError(422, "Write a line first.", code="empty")
    now = ctx.now()
    cfg = ctx.config
    if (
        await tx.feedback_since(now - timedelta(hours=1)) >= cfg.feedback_per_hour
        or await tx.feedback_since(now - timedelta(days=1)) >= cfg.feedback_per_day
    ):
        raise ServiceError(429, TOO_MANY, code="rate_limited", retry_after=3600)
    row = await tx.insert_feedback(
        message=text,
        screen=_clean(screen),
        path=_clean(path),
        contact_ok=contact_ok,
        now=now,
    )
    # The audit row records that a note was sent, not what it says: the words
    # live in `feedback` only, where the admin read is logged.
    detail = {"screen": row.screen, "path": row.path, "contact_ok": row.contact_ok}
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action="feedback.sent",
        subject=Subject("feedback", str(row.id)),
        inputs=detail,
        payload={**detail, "chars": len(text)},
        user_id=tx.user_id,
    )
    return {"id": str(row.id), "sent_at": row.created_at.isoformat(), "message": SENT}


def _view(row: FeedbackRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "user_id": str(row.user_id),
        "message": row.message,
        "screen": row.screen,
        "path": row.path,
        "contact_ok": row.contact_ok,
        "name": row.display_name,
        "email": row.email,
        "created_at": row.created_at.isoformat(),
    }


async def admin_list(tx: AdminTx, admin_id: UUID, *, limit: int, offset: int) -> dict[str, Any]:
    rows = await tx.list_feedback(limit=limit, offset=offset)
    total = await tx.count_feedback()
    for uid in dict.fromkeys(r.user_id for r in rows):
        await tx.log_access(
            user_id=uid,
            accessor=Accessor("admin", str(admin_id)),
            resource=Resource("feedback", str(uid)),
            purpose="Read the feedback you sent",
        )
    nxt = offset + len(rows)
    return {
        "items": [_view(r) for r in rows],
        "total": total,
        "next_offset": nxt if nxt < total else None,
    }
