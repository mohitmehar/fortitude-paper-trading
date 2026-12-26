"""The api's persistence seam.

Services never touch SQL. They open one of three transactions and call methods
on it:

- ``anon()``: no identity yet (a visitor, an invite link, a sign-in form). The
  only things it can do are the narrow SECURITY DEFINER functions, because
  ``fortitude_app`` with no scope sees nothing (rule 7).
- ``user(id)``: one transaction scoped to a user through ``app.current_user_id()``.
- ``admin(id, purpose)``: one transaction as ``fortitude_admin``; the purpose
  is required and goes to ``access_log``.

Every change and the audit row that describes it are made on the same
transaction object, so they commit or roll back together (rule 6).
``store_pg`` is the real one; the tests use an in-memory twin.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any, Literal, Protocol, cast, get_args
from uuid import UUID

from fortitude_api.store_ai import UserAi
from fortitude_api.store_calendar import CalendarRead, CalendarWrite
from fortitude_api.store_feedback import AdminFeedback, UserFeedback
from fortitude_api.store_limits import UserLimitsWrite
from fortitude_api.store_nudges import UserNudges
from fortitude_api.store_reporting import AdminReporting, SystemTx, UserReporting
from fortitude_api.store_trader import UserTrader
from fortitude_core.audit import (
    Accessor,
    Actor,
    AuditAction,
    Mode,
    Resource,
    StartingPoint,
    Subject,
)

__all__ = [
    "PUSH_DEAD_AFTER_FAILS",
    "AccessLogRow",
    "AccessRequestRow",
    "AdminTx",
    "Admitted",
    "AnonTx",
    "CodeRow",
    "DeviceTaken",
    "FillExportRow",
    "InviteState",
    "InviteView",
    "IssuedInvite",
    "PaperAccount",
    "Prefs",
    "PushSub",
    "SessionRow",
    "Store",
    "UserRow",
    "UserTx",
    "audit_action",
]

# Audit actions this module needs that fortitude_core.audit.AuditAction does
# not list yet. AuditAction is a closed set extended in code review, and that
# file belongs to Module 1; the request is in docs/schema-requests/module-3.md.
# Runtime accepts them because audit_events.action has no CHECK (see 0012).
MODULE3_EXTRA_ACTIONS: tuple[str, ...] = (
    "admin.decline",
    "consent.accepted",
    "invite.redeemed",
    "paper_account.created",
    "paper_account.reset",
    "preferences.changed",
    "push.subscribed",
    "push.removed",
    "settings.changed",
)

# Module 6's. Same arrangement; the request is in docs/schema-requests/module-6.md.
MODULE6_EXTRA_ACTIONS: tuple[str, ...] = (
    "alert.raised",
    "alert.read",
    "alert.released",
    "summary.built",
    "export.downloaded",
    "admin.viewed",
    "admin.fix_hours",
    "habit_profile.cleared",
    "strategy.switched_on",
    "agent.mandate_signed",
)

# Module 8's, same arrangement: spec 08 names the events, these are the audit
# rows beside them. The request is in docs/schema-requests/module-8.md.
# `rule.version_created` is the one that matters most: it is the row that says
# which rules he agreed to, and when.
MODULE8_EXTRA_ACTIONS: tuple[str, ...] = (
    "rule.version_created",
    "rule.backtest_requested",
    "rule.switched_on",
    "rule.paused",
    "rule.resumed",
    "rule.switched_off",
    "strategy.paused",
    "strategy.resumed",
    "strategy.switched_off",
)

# T12's: his choice on a nudge (the "Wait 30 minutes" one holds a card, so it is
# audited like any other change to what can be sent), and a per-pattern
# "Fewer tips like this".
NUDGE_EXTRA_ACTIONS: tuple[str, ...] = (
    "nudge.chosen",
    "nudge.preference_changed",
)


# The curated calendar's (T6, migration 0034). Same arrangement as above.
CALENDAR_EXTRA_ACTIONS: tuple[str, ...] = (
    "calendar_event.added",
    "calendar_event.changed",
    "calendar_event.removed",
)


# Feedback (Z4, migration 0036) and a refused tighten (K1: "refused 422 and
# logged"). A successful tighten is `limits.signed`, which 6.6 already lists.
FEEDBACK_LIMITS_EXTRA_ACTIONS: tuple[str, ...] = (
    "feedback.sent",
    "limits.refused",
)


# Security review 26 Nov (R2): wrong shared-passcode tries across everyone
# reached the alert line, or the ceiling that pauses the passcode. One row per
# crossing, never one per guess.
AUTH_GUARD_EXTRA_ACTIONS: tuple[str, ...] = ("auth.passcode_alert", "auth.passcode_paused")


def audit_action(name: str) -> AuditAction:
    """Narrow a string to ``AuditAction``, accepting this module's extra names."""
    known = (
        *get_args(AuditAction),
        *MODULE3_EXTRA_ACTIONS,
        *MODULE6_EXTRA_ACTIONS,
        *MODULE8_EXTRA_ACTIONS,
        *NUDGE_EXTRA_ACTIONS,
        *CALENDAR_EXTRA_ACTIONS,
        *FEEDBACK_LIMITS_EXTRA_ACTIONS,
        *AUTH_GUARD_EXTRA_ACTIONS,
    )
    if name not in known:
        raise ValueError(f"unknown audit action {name!r}")
    return cast(AuditAction, name)


# Assumption (spec 03, N1): a device is dead after 5 failed sends in a row. No
# role may DELETE a push_subscriptions row, so "removed" means fail_count has
# reached this and the device is no longer listed.
PUSH_DEAD_AFTER_FAILS = 5

InviteState = Literal["ok", "used", "expired", "unknown"]


class DeviceTaken(Exception):
    """A push endpoint is already registered to a different user."""


class ContactInUse(Exception):
    """An access request's mobile number belongs to another account or request.

    The email is who a trader is; ``users.phone_e164`` is unique, so a number
    that is someone else's can never become his. Carries nothing about whose.
    """


@dataclass(frozen=True, slots=True)
class UserRow:
    id: UUID
    email: str | None
    phone_e164: str | None
    display_name: str
    role: str
    status: str


@dataclass(frozen=True, slots=True)
class SessionRow:
    id: UUID
    user_id: UUID
    created_at: datetime
    expires_at: datetime
    user_agent: str | None


@dataclass(frozen=True, slots=True)
class CodeRow:
    id: UUID
    channel: str
    code_hash: bytes
    created_at: datetime
    expires_at: datetime
    attempts: int


@dataclass(frozen=True, slots=True)
class InviteView:
    state: InviteState
    email: str | None = None
    phone_e164: str | None = None
    opened_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AccessRequestRow:
    id: UUID
    display_name: str
    email: str | None
    phone_e164: str | None
    note: str | None
    status: str
    created_at: datetime
    decided_at: datetime | None


@dataclass(frozen=True, slots=True)
class Admitted:
    """An open-beta request let in: its invite and the trader it made or found."""

    invite_id: UUID
    user_id: UUID


@dataclass(frozen=True, slots=True)
class IssuedInvite:
    invite_id: UUID
    display_name: str
    email: str | None
    phone_e164: str | None


@dataclass(frozen=True, slots=True)
class Prefs:
    decide_modes: tuple[str, ...]
    home_variant: str
    quiet_start: time
    quiet_end: time


@dataclass(frozen=True, slots=True)
class PaperAccount:
    starting_paise: int
    created_at: datetime
    last_reset_at: datetime | None
    reset_count: int


@dataclass(frozen=True, slots=True)
class PushSub:
    id: UUID
    endpoint: str
    p256dh: str
    auth: str
    user_agent: str | None
    created_at: datetime
    last_ok_at: datetime | None
    fail_count: int


@dataclass(frozen=True, slots=True)
class AccessLogRow:
    """One line of the access log he can read."""

    ts: datetime
    accessor_kind: str
    resource_kind: str
    purpose: str


@dataclass(frozen=True, slots=True)
class FillExportRow:
    ts: datetime
    order_id: UUID
    instrument: str
    side: str
    contracts: int
    price: str
    fee_paise: int
    liquidity: str


class BaseTx(Protocol):
    async def audit(
        self,
        *,
        actor: Actor,
        action: str,
        subject: Subject,
        inputs: Mapping[str, Any],
        payload: Mapping[str, Any],
        user_id: UUID | None = None,
    ) -> int: ...

    async def log_access(
        self,
        *,
        user_id: UUID,
        accessor: Accessor,
        resource: Resource,
        purpose: str,
    ) -> int: ...


class AnonTx(BaseTx, Protocol):
    async def request_access(
        self, *, name: str, email: str | None, phone_e164: str | None, note: str | None
    ) -> UUID: ...

    async def open_invite(self, invite_id: UUID, code_hash: bytes) -> InviteView: ...

    async def redeem_invite(self, invite_id: UUID, code_hash: bytes) -> UUID | None:
        """Create or find his user from the approved request. None if not valid."""
        ...

    async def admit_open_beta(self, request_id: UUID, code_hash: bytes) -> Admitted | None:
        """The open beta's approval, on this same transaction (migration 0038).

        Approves the pending request with no admin, issues its invite and
        redeems it with the unchanged ``redeem_invite``. On success the
        transaction is scoped to the new trader (``app.user_id``), so the audit
        rows written next on it are his. None, and nothing changed, for a
        request a person should look at: see ``app.admit_open_beta``.
        """
        ...

    async def find_sign_in_target(
        self, *, email: str | None, phone_e164: str | None
    ) -> UUID | None:
        """The id of an *active* user with this contact, else None."""
        ...


class UserTx(
    BaseTx,
    UserReporting,
    UserTrader,
    UserNudges,
    CalendarRead,
    UserAi,
    UserFeedback,
    UserLimitsWrite,
    Protocol,
):
    user_id: UUID

    # --- identity and sessions
    async def get_user(self) -> UserRow | None: ...
    async def create_session(
        self,
        *,
        token_hash: bytes,
        expires_at: datetime,
        user_agent: str | None,
        ip: str | None,
        max_active: int,
        now: datetime,
    ) -> UUID: ...
    async def find_session(self, token_hash: bytes, now: datetime) -> SessionRow | None: ...
    async def list_sessions(self, now: datetime) -> list[SessionRow]: ...
    async def revoke_session(self, session_id: UUID, now: datetime) -> bool: ...
    async def revoke_all_sessions(self, now: datetime) -> int: ...

    # --- one-time codes
    async def kill_live_codes(self, now: datetime) -> None: ...
    async def count_codes_since(self, since: datetime) -> list[datetime]: ...
    async def insert_code(
        self,
        *,
        channel: str,
        code_hash: bytes,
        expires_at: datetime,
        delivered_to: str,
        now: datetime,
    ) -> UUID: ...
    async def live_code(self) -> CodeRow | None: ...
    async def bump_attempts(self, code_id: UUID) -> int: ...
    async def consume_code(self, code_id: UUID, now: datetime) -> None: ...
    async def mark_invite_used(self, now: datetime) -> None: ...

    # --- gate state
    async def has_consent(self, kind: str, version: str) -> bool: ...
    async def add_consent(self, kind: str, version: str, now: datetime) -> bool: ...
    async def get_prefs(self) -> Prefs | None: ...
    async def upsert_prefs(
        self,
        *,
        decide_modes: tuple[str, ...] | None,
        home_variant: str | None,
        quiet_start: time | None,
        quiet_end: time | None,
        now: datetime,
    ) -> None: ...
    async def emit(
        self,
        name: str,
        *,
        mode: Mode = "none",
        starting_point: StartingPoint | None = None,
        screen_id: str | None = None,
        props: Mapping[str, Any] | None = None,
    ) -> int: ...
    async def event_count(self, name: str) -> int: ...
    async def first_event_props(self, name: str) -> Mapping[str, Any] | None: ...
    async def last_event_at(self, name: str) -> datetime | None: ...

    # --- paper account
    async def get_paper_account(self) -> PaperAccount | None: ...
    async def create_paper_account(self, starting_paise: int, now: datetime) -> None: ...
    async def reset_paper_account(
        self, *, new_paise: int, positions_closed: int, now: datetime
    ) -> PaperAccount: ...

    # --- push devices
    async def upsert_push(
        self,
        *,
        endpoint: str,
        p256dh: str,
        auth: str,
        user_agent: str | None,
        now: datetime,
    ) -> UUID: ...
    async def list_push(self) -> list[PushSub]: ...
    async def delete_push(self, sub_id: UUID) -> bool: ...
    async def record_push_result(self, sub_id: UUID, *, ok: bool, now: datetime) -> None: ...

    # --- reads for S32
    async def list_access_log(self, limit: int) -> list[AccessLogRow]: ...
    async def fills_for_export(self, limit: int) -> list[FillExportRow]: ...


class AdminTx(BaseTx, AdminReporting, CalendarRead, CalendarWrite, AdminFeedback, Protocol):
    admin_id: UUID

    async def list_requests(self, status: str | None) -> list[AccessRequestRow]: ...
    async def get_request(self, request_id: UUID) -> AccessRequestRow | None: ...
    async def issue_invite(
        self, *, request_id: UUID, code_hash: bytes, now: datetime
    ) -> IssuedInvite | None:
        """Approve (or re-issue for) a request that is not declined."""
        ...

    async def decline_request(self, request_id: UUID, now: datetime) -> bool: ...
    async def get_user(self, user_id: UUID) -> UserRow | None: ...
    async def revoke_user(self, user_id: UUID) -> bool: ...
    async def count_active_traders(self) -> int: ...
    async def list_users(self) -> list[UserRow]: ...


class Store(Protocol):
    def anon(self) -> AbstractAsyncContextManager[AnonTx]: ...
    def user(self, user_id: UUID) -> AbstractAsyncContextManager[UserTx]: ...
    def admin(self, admin_id: UUID, purpose: str) -> AbstractAsyncContextManager[AdminTx]: ...
    def system(self) -> AbstractAsyncContextManager[SystemTx]: ...
