"""In-memory twins of the store and the transports.

``MemStore`` mirrors ``PgStore`` closely enough to test the flows: each
transaction snapshots the state on entry and restores it if the block raises,
so "the audit row and the change commit or roll back together" is a thing the
tests can actually check.
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

from calendar_fakes import CalendarReadMixin, CalendarState, CalendarWriteMixin
from feedback_fakes import AdminFeedbackMixin, UserFeedbackMixin, UserLimitsWriteMixin
from reporting_fakes import AdminReportingMixin, ReportingState, SystemMixin, UserReportingMixin
from trader_fakes import TraderMixin, TraderState

from fortitude_api.store import (
    PUSH_DEAD_AFTER_FAILS,
    AccessLogRow,
    AccessRequestRow,
    Admitted,
    CodeRow,
    ContactInUse,
    DeviceTaken,
    FillExportRow,
    InviteView,
    IssuedInvite,
    PaperAccount,
    Prefs,
    PushSub,
    SessionRow,
    UserRow,
    audit_action,
)
from fortitude_api.store_ai import AiLedgerState, MemUserAi
from fortitude_api.transports import DeliveryError, PushResult
from fortitude_core.audit import Accessor, Actor, Mode, Resource, StartingPoint, Subject


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 9, 4, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


@dataclass
class State:
    users: dict[UUID, UserRow] = field(default_factory=dict)
    requests: dict[UUID, dict[str, Any]] = field(default_factory=dict)
    invites: dict[UUID, dict[str, Any]] = field(default_factory=dict)
    codes: list[dict[str, Any]] = field(default_factory=list)
    sessions: list[dict[str, Any]] = field(default_factory=list)
    consents: set[tuple[UUID, str, str]] = field(default_factory=set)
    prefs: dict[UUID, Prefs] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    accounts: dict[UUID, PaperAccount] = field(default_factory=dict)
    resets: list[dict[str, Any]] = field(default_factory=list)
    push: dict[str, dict[str, Any]] = field(default_factory=dict)
    audit: list[dict[str, Any]] = field(default_factory=list)
    access_log: list[dict[str, Any]] = field(default_factory=list)
    fills: dict[UUID, list[FillExportRow]] = field(default_factory=dict)
    r: ReportingState = field(default_factory=ReportingState)
    t: TraderState = field(default_factory=TraderState)
    ai: AiLedgerState = field(default_factory=AiLedgerState)
    cal: CalendarState = field(default_factory=CalendarState)
    feedback: list[Any] = field(default_factory=list)
    limit_versions: dict[UUID, list[Any]] = field(default_factory=dict)
    limit_locks: int = 0


class _Base:
    def __init__(self, store: MemStore) -> None:
        self.s = store
        self.state = store.state

    async def audit(
        self,
        *,
        actor: Actor,
        action: str,
        subject: Subject,
        inputs: Mapping[str, Any],
        payload: Mapping[str, Any],
        user_id: UUID | None = None,
    ) -> int:
        from fortitude_core.audit import _refuse_secrets

        audit_action(action)
        _refuse_secrets("inputs", inputs)
        _refuse_secrets("payload", payload)
        self.state.audit.append(
            {
                "user_id": user_id,
                "actor": actor,
                "action": action,
                "subject": subject,
                "inputs": dict(inputs),
            }
        )
        return len(self.state.audit)

    async def log_access(
        self, *, user_id: UUID, accessor: Accessor, resource: Resource, purpose: str
    ) -> int:
        if not purpose.strip():
            raise ValueError("access_log needs a purpose")
        self.state.access_log.append(
            {
                "user_id": user_id,
                "ts": self.s.clock(),
                "accessor": accessor,
                "resource": resource,
                "purpose": purpose,
            }
        )
        return len(self.state.access_log)


class _Anon(_Base):
    async def request_access(
        self, *, name: str, email: str | None, phone_e164: str | None, note: str | None
    ) -> UUID:
        # As app.request_access (0037): the email is the identity, and a number
        # that is someone else's is refused.
        if (
            phone_e164 is not None
            and email is not None
            and (
                any(
                    u.phone_e164 == phone_e164 and u.email != email
                    for u in self.state.users.values()
                )
                or any(
                    r["status"] == "pending" and r["phone"] == phone_e164 and r["email"] != email
                    for r in self.state.requests.values()
                )
            )
        ):
            raise ContactInUse
        for rid, r in self.state.requests.items():
            if r["status"] == "pending" and r["email"] == email:
                return rid
        rid = uuid4()
        self.state.requests[rid] = {
            "name": name,
            "email": email,
            "phone": phone_e164,
            "note": note,
            "status": "pending",
            "created_at": self.s.clock(),
            "decided_at": None,
            "user_id": None,
        }
        return rid

    def _invite_state(self, invite_id: UUID, code_hash: bytes) -> tuple[str, dict[str, Any] | None]:
        inv = self.state.invites.get(invite_id)
        if inv is None or inv["code_hash"] != code_hash:
            return "unknown", None
        if inv["used_at"] is not None:
            return "used", inv
        if inv["expires_at"] <= self.s.clock():
            return "expired", inv
        return "ok", inv

    async def open_invite(self, invite_id: UUID, code_hash: bytes) -> InviteView:
        state, inv = self._invite_state(invite_id, code_hash)
        if inv is None or state != "ok":
            return InviteView(state=state)  # type: ignore[arg-type]
        if inv["opened_at"] is None:
            inv["opened_at"] = self.s.clock()
        req = self.state.requests[inv["request_id"]]
        return InviteView("ok", req["email"], req["phone"], inv["opened_at"])

    async def redeem_invite(self, invite_id: UUID, code_hash: bytes) -> UUID | None:
        state, inv = self._invite_state(invite_id, code_hash)
        if inv is None or state != "ok":
            return None
        if inv["user_id"] is not None:
            return inv["user_id"]  # type: ignore[no-any-return]
        req = self.state.requests[inv["request_id"]]
        for u in self.state.users.values():
            if u.email == req["email"]:
                if u.status != "active":
                    return None
                inv["user_id"] = u.id
                return u.id
        if req["phone"] is not None and any(
            u.phone_e164 == req["phone"] for u in self.state.users.values()
        ):
            return None  # his number is someone else's: nobody is let in
        uid = uuid4()
        self.state.users[uid] = UserRow(
            uid, req["email"], req["phone"], req["name"], "user", "active"
        )
        inv["user_id"] = uid
        req["user_id"] = uid
        return uid

    async def admit_open_beta(self, request_id: UUID, code_hash: bytes) -> Admitted | None:
        # As app.admit_open_beta (0038), then the unchanged redeem_invite.
        r = self.state.requests.get(request_id)
        if r is None or r["status"] != "pending" or r["email"] is None:
            return None
        users = list(self.state.users.values())
        if any(u.email == r["email"] for u in users):
            return None
        if r["phone"] is not None and any(u.phone_e164 == r["phone"] for u in users):
            return None
        now = self.s.clock()
        r["status"], r["decided_at"] = "approved", now
        for inv in self.state.invites.values():
            if inv["request_id"] == request_id and inv["used_at"] is None:
                inv["expires_at"] = min(inv["expires_at"], now)
        iid = uuid4()
        self.state.invites[iid] = {
            "request_id": request_id,
            "code_hash": code_hash,
            "expires_at": now + timedelta(hours=72),
            "opened_at": None,
            "used_at": None,
            "user_id": None,
            "created_by": None,
        }
        uid = await self.redeem_invite(iid, code_hash)
        assert uid is not None, "0038 refuses every case redeem_invite would"
        return Admitted(invite_id=iid, user_id=uid)

    async def find_sign_in_target(
        self, *, email: str | None, phone_e164: str | None
    ) -> UUID | None:
        for u in self.state.users.values():
            if u.status != "active":
                continue
            if (email and u.email == email) or (phone_e164 and u.phone_e164 == phone_e164):
                return u.id
        return None


class _User(
    _Base,
    UserReportingMixin,
    TraderMixin,
    CalendarReadMixin,
    MemUserAi,
    UserFeedbackMixin,
    UserLimitsWriteMixin,
):
    def __init__(self, store: MemStore, user_id: UUID) -> None:
        super().__init__(store)
        self.user_id = user_id
        self.ai_state = store.state.ai

    async def get_user(self) -> UserRow | None:
        return self.state.users.get(self.user_id)

    async def create_session(
        self,
        *,
        token_hash: bytes,
        expires_at: datetime,
        user_agent: str | None,
        ip: str | None,
        max_active: int,
        now: datetime,
    ) -> UUID:
        sid = uuid4()
        self.state.sessions.append(
            {
                "id": sid,
                "user_id": self.user_id,
                "hash": token_hash,
                "created_at": now,
                "expires_at": expires_at,
                "revoked_at": None,
                "ua": user_agent,
            }
        )
        live = [
            s
            for s in self.state.sessions
            if s["user_id"] == self.user_id and s["revoked_at"] is None and s["expires_at"] > now
        ]
        live.sort(key=lambda s: s["created_at"], reverse=True)
        for old in live[max_active:]:
            old["revoked_at"] = now
        return sid

    def _live_sessions(self, now: datetime) -> list[dict[str, Any]]:
        return [
            s
            for s in self.state.sessions
            if s["user_id"] == self.user_id and s["revoked_at"] is None and s["expires_at"] > now
        ]

    @staticmethod
    def _row(s: dict[str, Any]) -> SessionRow:
        return SessionRow(s["id"], s["user_id"], s["created_at"], s["expires_at"], s["ua"])

    async def find_session(self, token_hash: bytes, now: datetime) -> SessionRow | None:
        for s in self._live_sessions(now):
            if s["hash"] == token_hash:
                return self._row(s)
        return None

    async def list_sessions(self, now: datetime) -> list[SessionRow]:
        return [
            self._row(s) for s in sorted(self._live_sessions(now), key=lambda s: s["created_at"])
        ]

    async def revoke_session(self, session_id: UUID, now: datetime) -> bool:
        for s in self.state.sessions:
            if s["id"] == session_id and s["user_id"] == self.user_id and s["revoked_at"] is None:
                s["revoked_at"] = now
                return True
        return False

    async def revoke_all_sessions(self, now: datetime) -> int:
        n = 0
        for s in self.state.sessions:
            if s["user_id"] == self.user_id and s["revoked_at"] is None:
                s["revoked_at"] = now
                n += 1
        return n

    # codes
    def _mine(self) -> list[dict[str, Any]]:
        return [c for c in self.state.codes if c["user_id"] == self.user_id]

    async def kill_live_codes(self, now: datetime) -> None:
        for c in self._mine():
            if c["consumed_at"] is None:
                c["consumed_at"] = now

    async def count_codes_since(self, since: datetime) -> list[datetime]:
        return [c["created_at"] for c in self._mine() if c["created_at"] > since]

    async def insert_code(
        self,
        *,
        channel: str,
        code_hash: bytes,
        expires_at: datetime,
        delivered_to: str,
        now: datetime,
    ) -> UUID:
        if any(c["consumed_at"] is None for c in self._mine()):
            raise AssertionError("sign_in_codes_one_live_per_user would be violated")
        cid = uuid4()
        self.state.codes.append(
            {
                "id": cid,
                "user_id": self.user_id,
                "channel": channel,
                "hash": code_hash,
                "created_at": now,
                "expires_at": expires_at,
                "attempts": 0,
                "consumed_at": None,
                "delivered_to": delivered_to,
            }
        )
        return cid

    async def live_code(self) -> CodeRow | None:
        live = [c for c in self._mine() if c["consumed_at"] is None]
        if not live:
            return None
        c = max(live, key=lambda c: c["created_at"])
        return CodeRow(
            c["id"], c["channel"], c["hash"], c["created_at"], c["expires_at"], c["attempts"]
        )

    async def bump_attempts(self, code_id: UUID) -> int:
        for c in self.state.codes:
            if c["id"] == code_id:
                c["attempts"] += 1
                assert c["attempts"] <= 5
                return int(c["attempts"])
        raise KeyError(code_id)

    async def consume_code(self, code_id: UUID, now: datetime) -> None:
        for c in self.state.codes:
            if c["id"] == code_id:
                c["consumed_at"] = now

    async def mark_invite_used(self, now: datetime) -> None:
        for inv in self.state.invites.values():
            if inv["user_id"] == self.user_id and inv["used_at"] is None:
                inv["used_at"] = now

    # gate
    async def has_consent(self, kind: str, version: str) -> bool:
        return (self.user_id, kind, version) in self.state.consents

    async def add_consent(self, kind: str, version: str, now: datetime) -> bool:
        key = (self.user_id, kind, version)
        if key in self.state.consents:
            return False
        self.state.consents.add(key)
        return True

    async def get_prefs(self) -> Prefs | None:
        return self.state.prefs.get(self.user_id)

    async def upsert_prefs(
        self,
        *,
        decide_modes: tuple[str, ...] | None,
        home_variant: str | None,
        quiet_start: time | None,
        quiet_end: time | None,
        now: datetime,
    ) -> None:
        cur = self.state.prefs.get(self.user_id) or Prefs((), "default", time(23, 0), time(7, 0))
        self.state.prefs[self.user_id] = Prefs(
            decide_modes if decide_modes is not None else cur.decide_modes,
            home_variant or cur.home_variant,
            quiet_start or cur.quiet_start,
            quiet_end or cur.quiet_end,
        )

    async def emit(
        self,
        name: str,
        *,
        mode: Mode = "none",
        starting_point: StartingPoint | None = None,
        screen_id: str | None = None,
        props: Mapping[str, Any] | None = None,
    ) -> int:
        from fortitude_core.audit import _refuse_secrets

        body = dict(props or {})
        _refuse_secrets("props", body)
        prefs = self.state.prefs.get(self.user_id)
        self.state.events.append(
            {
                "user_id": self.user_id,
                "name": name,
                "ts": self.s.clock(),
                "mode": mode,
                "starting_point": starting_point,
                "stated_preference": list(prefs.decide_modes) if prefs else [],
                "screen_id": screen_id,
                "props": body,
            }
        )
        return len(self.state.events)

    def _events(self, name: str) -> list[dict[str, Any]]:
        return [e for e in self.state.events if e["user_id"] == self.user_id and e["name"] == name]

    async def event_count(self, name: str) -> int:
        return len(self._events(name))

    async def first_event_props(self, name: str) -> Mapping[str, Any] | None:
        evs = self._events(name)
        return evs[0]["props"] if evs else None

    async def last_event_at(self, name: str) -> datetime | None:
        evs = self._events(name)
        return evs[-1]["ts"] if evs else None

    # paper
    async def get_paper_account(self) -> PaperAccount | None:
        return self.state.accounts.get(self.user_id)

    async def create_paper_account(self, starting_paise: int, now: datetime) -> None:
        assert self.user_id not in self.state.accounts
        self.state.accounts[self.user_id] = PaperAccount(starting_paise, now, None, 0)

    async def reset_paper_account(
        self, *, new_paise: int, positions_closed: int, now: datetime
    ) -> PaperAccount:
        old = self.state.accounts[self.user_id]
        updated = PaperAccount(new_paise, old.created_at, now, old.reset_count + 1)
        self.state.accounts[self.user_id] = updated
        self.state.resets.append(
            {
                "user_id": self.user_id,
                "old": old.starting_paise,
                "new": new_paise,
                "closed": positions_closed,
            }
        )
        return updated

    # push
    @staticmethod
    def _sub(p: dict[str, Any]) -> PushSub:
        return PushSub(
            p["id"],
            p["endpoint"],
            p["p256dh"],
            p["auth"],
            p["ua"],
            p["created_at"],
            p["last_ok_at"],
            p["fail_count"],
        )

    async def upsert_push(
        self, *, endpoint: str, p256dh: str, auth: str, user_agent: str | None, now: datetime
    ) -> UUID:
        cur = self.state.push.get(endpoint)
        if cur is not None and cur["user_id"] != self.user_id:
            raise DeviceTaken
        if cur is None:
            cur = {
                "id": uuid4(),
                "user_id": self.user_id,
                "endpoint": endpoint,
                "created_at": now,
                "last_ok_at": None,
            }
            self.state.push[endpoint] = cur
        cur.update(p256dh=p256dh, auth=auth, ua=user_agent, fail_count=0)
        return cur["id"]  # type: ignore[no-any-return]

    def _mine_push(self) -> list[dict[str, Any]]:
        return [
            p
            for p in self.state.push.values()
            if p["user_id"] == self.user_id and p["fail_count"] < PUSH_DEAD_AFTER_FAILS
        ]

    async def list_push(self) -> list[PushSub]:
        return [self._sub(p) for p in self._mine_push()]

    async def delete_push(self, sub_id: UUID) -> bool:
        for p in self._mine_push():
            if p["id"] == sub_id:
                p["fail_count"] = PUSH_DEAD_AFTER_FAILS
                return True
        return False

    async def record_push_result(self, sub_id: UUID, *, ok: bool, now: datetime) -> None:
        for p in self.state.push.values():
            if p["id"] == sub_id:
                if ok:
                    p["fail_count"], p["last_ok_at"] = 0, now
                else:
                    p["fail_count"] += 1

    async def list_access_log(self, limit: int) -> list[AccessLogRow]:
        rows = [r for r in self.state.access_log if r["user_id"] == self.user_id]
        rows.sort(key=lambda r: r["ts"], reverse=True)
        return [
            AccessLogRow(r["ts"], r["accessor"].kind, r["resource"].kind, r["purpose"])
            for r in rows[:limit]
        ]

    async def fills_for_export(self, limit: int) -> list[FillExportRow]:
        return self.state.fills.get(self.user_id, [])[:limit]


class _Admin(_Base, AdminReportingMixin, CalendarWriteMixin, CalendarReadMixin, AdminFeedbackMixin):
    def __init__(self, store: MemStore, admin_id: UUID) -> None:
        super().__init__(store)
        self.admin_id = admin_id

    def _req(self, rid: UUID, r: dict[str, Any]) -> AccessRequestRow:
        return AccessRequestRow(
            rid,
            r["name"],
            r["email"],
            r["phone"],
            r["note"],
            r["status"],
            r["created_at"],
            r["decided_at"],
        )

    async def list_requests(self, status: str | None) -> list[AccessRequestRow]:
        return [
            self._req(i, r)
            for i, r in self.state.requests.items()
            if status is None or r["status"] == status
        ]

    async def get_request(self, request_id: UUID) -> AccessRequestRow | None:
        r = self.state.requests.get(request_id)
        return None if r is None else self._req(request_id, r)

    async def issue_invite(
        self, *, request_id: UUID, code_hash: bytes, now: datetime
    ) -> IssuedInvite | None:
        admin = self.state.users.get(self.admin_id)
        assert admin is not None and admin.role == "admin", "the definer function checks this"
        r = self.state.requests.get(request_id)
        if r is None or r["status"] == "declined":
            return None
        if r["status"] == "pending":
            r["status"], r["decided_at"] = "approved", now
        for inv in self.state.invites.values():
            if inv["request_id"] == request_id and inv["used_at"] is None:
                inv["expires_at"] = min(inv["expires_at"], now)
        iid = uuid4()
        self.state.invites[iid] = {
            "request_id": request_id,
            "code_hash": code_hash,
            "expires_at": now + timedelta(hours=72),
            "opened_at": None,
            "used_at": None,
            "user_id": None,
        }
        return IssuedInvite(iid, r["name"], r["email"], r["phone"])

    async def decline_request(self, request_id: UUID, now: datetime) -> bool:
        r = self.state.requests.get(request_id)
        if r is None or r["status"] != "pending":
            return False
        r["status"], r["decided_at"] = "declined", now
        return True

    async def get_user(self, user_id: UUID) -> UserRow | None:
        return self.state.users.get(user_id)

    async def revoke_user(self, user_id: UUID) -> bool:
        u = self.state.users.get(user_id)
        if u is None:
            return False
        self.state.users[user_id] = UserRow(
            u.id, u.email, u.phone_e164, u.display_name, u.role, "revoked"
        )
        return True

    async def count_active_traders(self) -> int:
        return sum(
            1 for u in self.state.users.values() if u.status == "active" and u.role == "user"
        )

    async def list_users(self) -> list[UserRow]:
        return list(self.state.users.values())


class MemStore:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.state = State()

    @asynccontextmanager
    async def _tx(self) -> AsyncIterator[None]:
        snapshot = copy.deepcopy(self.state)
        try:
            yield
        except BaseException:
            self.state = snapshot
            raise

    @asynccontextmanager
    async def anon(self) -> AsyncIterator[_Anon]:
        async with self._tx():
            yield _Anon(self)

    @asynccontextmanager
    async def user(self, user_id: UUID) -> AsyncIterator[_User]:
        async with self._tx():
            yield _User(self, user_id)

    @asynccontextmanager
    async def admin(self, admin_id: UUID, purpose: str) -> AsyncIterator[_Admin]:
        if not purpose.strip():
            raise ValueError("an admin connection needs a purpose")
        async with self._tx():
            yield _Admin(self, admin_id)

    @asynccontextmanager
    async def system(self) -> AsyncIterator[SystemMixin]:
        async with self._tx():
            yield SystemMixin(self.state)

    # test helpers --------------------------------------------------------
    def add_user(self, *, email: str, role: str = "user", phone: str | None = None) -> UUID:
        uid = uuid4()
        self.state.users[uid] = UserRow(uid, email, phone, "Test", role, "active")
        return uid


class FakeMailer:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []
        self.fail = False

    async def send(self, *, to: str, subject: str, body: str) -> None:
        if self.fail:
            raise DeliveryError("OSError")
        self.sent.append({"to": to, "subject": subject, "body": body})

    def last_code(self) -> str:
        import re

        match = re.search(r"code is (\d+)", self.sent[-1]["body"])
        assert match
        return match.group(1)

    def last_invite(self) -> str:
        import re

        for mail in reversed(self.sent):
            match = re.search(r"/invite/(\S+)", mail["body"])
            if match:
                return match.group(1)
        raise AssertionError("no invite was sent")


class FakePush:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.outcome = "sent"

    async def send(
        self, *, endpoint: str, p256dh: str, auth: str, payload: dict[str, str]
    ) -> PushResult:
        self.sent.append({"endpoint": endpoint, "payload": payload})
        return PushResult(ok=self.outcome == "sent", outcome=self.outcome)  # type: ignore[arg-type]


class FakeSms:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    async def send(self, *, to_e164: str, body: str) -> None:
        self.sent.append({"to": to_e164, "body": body})
