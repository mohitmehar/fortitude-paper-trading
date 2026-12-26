"""In-memory halves of the feedback store (``store_feedback``) and the limits write
(``store_limits``).

``UserFeedbackMixin`` and ``UserLimitsWriteMixin`` go on the fake user
transaction, ``AdminFeedbackMixin`` on the admin one. The real policies and
grants are tested against Postgres in ``tests/pg``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from fortitude_api.store_feedback import FeedbackRow
from fortitude_api.store_trader import RiskLimitRow


class UserFeedbackMixin:
    state: Any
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
        row = FeedbackRow(uuid4(), self.user_id, message, screen, path, contact_ok, now)
        self.state.feedback.append(row)
        return row

    async def feedback_since(self, since: datetime) -> int:
        return sum(
            1 for r in self.state.feedback if r.user_id == self.user_id and r.created_at >= since
        )


class AdminFeedbackMixin:
    state: Any

    async def list_feedback(self, *, limit: int, offset: int) -> list[FeedbackRow]:
        rows = sorted(self.state.feedback, key=lambda r: r.created_at, reverse=True)
        out = []
        for r in rows[offset : offset + limit]:
            user = self.state.users.get(r.user_id)
            if r.contact_ok and user is not None:
                r = replace(r, display_name=user.display_name, email=user.email)
            out.append(r)
        return out

    async def count_feedback(self) -> int:
        return len(self.state.feedback)


class UserLimitsWriteMixin:
    state: Any
    user_id: UUID

    async def lock_account_limits(self) -> None:
        self.state.limit_locks += 1

    async def insert_account_limits(self, row: RiskLimitRow, *, now: datetime) -> int:
        versions = self.state.limit_versions.setdefault(self.user_id, [])
        signed = replace(row, signed_at=now)
        versions.append(signed)
        self.state.t.account[self.user_id] = signed
        return len(versions)
