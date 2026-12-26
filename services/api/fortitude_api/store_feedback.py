"""Feedback's half of the persistence seam (Z4).

``UserFeedback`` is on the user transaction: he writes his own notes and counts
his own recent ones (for the rate limit). ``AdminFeedback`` is on the admin
transaction only, which is the line the database draws too (0036: the
``feedback_admin_read`` policy and a SELECT grant to ``fortitude_admin``; the
app role's policy keeps every other trader's rows out of sight).

A note is stored and read, never sent anywhere: no email, no model, no third
party (rule 8).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

__all__ = ["AdminFeedback", "FeedbackRow", "UserFeedback"]


@dataclass(frozen=True, slots=True)
class FeedbackRow:
    id: UUID
    user_id: UUID
    message: str
    screen: str | None
    path: str | None
    contact_ok: bool
    created_at: datetime
    #: Admin reads only, and only when he said we may contact him.
    display_name: str | None = None
    email: str | None = None


class UserFeedback(Protocol):
    async def insert_feedback(
        self,
        *,
        message: str,
        screen: str | None,
        path: str | None,
        contact_ok: bool,
        now: datetime,
    ) -> FeedbackRow: ...

    async def feedback_since(self, since: datetime) -> int:
        """How many notes he has sent since ``since``."""
        ...


class AdminFeedback(Protocol):
    async def list_feedback(self, *, limit: int, offset: int) -> list[FeedbackRow]:
        """Newest first. Name and email only for a note that allows contact."""
        ...

    async def count_feedback(self) -> int: ...
