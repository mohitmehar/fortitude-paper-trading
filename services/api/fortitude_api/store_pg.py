"""The Postgres store.

Connects as ``fortitude_app`` (user and anonymous transactions) and
``fortitude_admin`` (admin transactions), never as the owner (rule 7). Every
user transaction is opened with ``fortitude_core.db.as_user`` so
``app.current_user_id()`` is set and RLS does the scoping.

The SECURITY DEFINER functions called by ``_PgAnon`` and ``_PgAdmin`` are in
``docs/schema-requests/module-3.md``: they cover the three things the existing
grants cannot, which are looking someone up before there is a session, creating
the user an invite admits, and writing an invite as the admin.
"""

from __future__ import annotations

import ipaddress
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, time
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from fortitude_api.store import (
    PUSH_DEAD_AFTER_FAILS,
    AccessLogRow,
    AccessRequestRow,
    AdminTx,
    Admitted,
    AnonTx,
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
    UserTx,
    audit_action,
)
from fortitude_api.store_ai import PgUserAi
from fortitude_api.store_pg_calendar import PgCalendarRead, PgCalendarWrite
from fortitude_api.store_pg_feedback import PgAdminFeedback, PgUserFeedback
from fortitude_api.store_pg_limits import PgUserLimitsWrite
from fortitude_api.store_pg_nudges import PgUserNudges
from fortitude_api.store_pg_reporting import PgAdminReporting, PgUserReporting
from fortitude_api.store_pg_trader import PgUserTrader
from fortitude_core.audit import (
    Accessor,
    Actor,
    Mode,
    Resource,
    StartingPoint,
    Subject,
    emit_event,
    log_access,
    write_audit,
)
from fortitude_core.db import as_admin, as_system, as_user

__all__ = ["PgStore"]


class _PgBase:
    def __init__(self, conn: AsyncConnection) -> None:
        self.conn = conn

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
        return await write_audit(
            self.conn,
            user_id=user_id,
            actor=actor,
            action=audit_action(action),
            subject=subject,
            inputs=inputs,
            payload=payload,
        )

    async def log_access(
        self, *, user_id: UUID, accessor: Accessor, resource: Resource, purpose: str
    ) -> int:
        return await log_access(
            self.conn, user_id=user_id, accessor=accessor, resource=resource, purpose=purpose
        )


def _user(row: Any) -> UserRow:
    return UserRow(
        id=row.id,
        email=row.email,
        phone_e164=row.phone_e164,
        display_name=row.display_name,
        role=row.role,
        status=row.status,
    )


def _request(row: Any) -> AccessRequestRow:
    return AccessRequestRow(
        id=row.id,
        display_name=row.display_name,
        email=row.email,
        phone_e164=row.phone_e164,
        note=row.note,
        status=row.status,
        created_at=row.created_at,
        decided_at=row.decided_at,
    )


def _inet(ip: str | None) -> str | None:
    if not ip:
        return None
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return None


class _PgAnon(_PgBase):
    async def request_access(
        self, *, name: str, email: str | None, phone_e164: str | None, note: str | None
    ) -> UUID:
        try:
            result = await self.conn.execute(
                text("select app.request_access(:n, cast(:e as citext), :p, :note)"),
                {"n": name, "e": email, "p": phone_e164, "note": note},
            )
        except DBAPIError as error:
            # 0037: a number that is someone else's is `unique_violation`.
            if getattr(error.orig, "sqlstate", None) == "23505":
                raise ContactInUse from None
            raise
        return UUID(str(result.scalar_one()))

    async def open_invite(self, invite_id: UUID, code_hash: bytes) -> InviteView:
        row = (
            await self.conn.execute(
                text("select state, email, phone_e164, opened_at from app.open_invite(:i, :h)"),
                {"i": invite_id, "h": code_hash},
            )
        ).first()
        if row is None:
            return InviteView(state="unknown")
        return InviteView(
            state=row.state, email=row.email, phone_e164=row.phone_e164, opened_at=row.opened_at
        )

    async def redeem_invite(self, invite_id: UUID, code_hash: bytes) -> UUID | None:
        value = (
            await self.conn.execute(
                text("select app.redeem_invite(:i, :h)"), {"i": invite_id, "h": code_hash}
            )
        ).scalar_one()
        return None if value is None else UUID(str(value))

    async def admit_open_beta(self, request_id: UUID, code_hash: bytes) -> Admitted | None:
        # A savepoint, so a redemption that finds nobody to let in takes the
        # approval back with it and the request stays pending for the admin.
        # 0038 refuses those cases before approving; this is the backstop.
        savepoint = await self.conn.begin_nested()
        invite = (
            await self.conn.execute(
                text("select app.admit_open_beta(:r, :h)"), {"r": request_id, "h": code_hash}
            )
        ).scalar_one()
        user_id = None if invite is None else await self.redeem_invite(UUID(str(invite)), code_hash)
        if invite is None or user_id is None:
            await savepoint.rollback()
            return None
        await savepoint.commit()
        # His audit rows go on this transaction; forced RLS lets the app role
        # write (and read back) only rows whose user is the scoped one.
        await self.conn.execute(
            text("select set_config('app.user_id', :u, true)"), {"u": str(user_id)}
        )
        return Admitted(invite_id=UUID(str(invite)), user_id=user_id)

    async def find_sign_in_target(
        self, *, email: str | None, phone_e164: str | None
    ) -> UUID | None:
        value = (
            await self.conn.execute(
                text("select app.find_sign_in_target(cast(:e as citext), :p)"),
                {"e": email, "p": phone_e164},
            )
        ).scalar_one()
        return None if value is None else UUID(str(value))


class _PgUser(
    _PgBase,
    PgUserReporting,
    PgUserTrader,
    PgUserNudges,
    PgCalendarRead,
    PgUserAi,
    PgUserFeedback,
    PgUserLimitsWrite,
):
    def __init__(self, conn: AsyncConnection, user_id: UUID) -> None:
        super().__init__(conn)
        self.user_id = user_id

    async def _all(self, sql: str, params: Mapping[str, Any] | None = None) -> list[Any]:
        return list((await self.conn.execute(text(sql), dict(params or {}))).all())

    async def _one(self, sql: str, params: Mapping[str, Any] | None = None) -> Any:
        return (await self.conn.execute(text(sql), dict(params or {}))).first()

    # --- identity and sessions
    async def get_user(self) -> UserRow | None:
        row = await self._one(
            "select id, email, phone_e164, display_name, role, status from users where id = :u",
            {"u": self.user_id},
        )
        return None if row is None else _user(row)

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
        row = await self._one(
            """
            insert into sessions (user_id, token_hash, expires_at, user_agent, ip, created_at)
            values (:u, :h, :exp, :ua, cast(:ip as inet), :now)
            returning id
            """,
            {
                "u": self.user_id,
                "h": token_hash,
                "exp": expires_at,
                "ua": user_agent,
                "ip": _inet(ip),
                "now": now,
            },
        )
        # A fourth sign-in ends the oldest of the others (3 devices, Discuss 2).
        await self.conn.execute(
            text(
                """
                update sessions set revoked_at = :now
                 where user_id = :u and revoked_at is null
                   and id in (select id from sessions
                               where user_id = :u and revoked_at is null and expires_at > :now
                               order by created_at desc offset :keep)
                """
            ),
            {"u": self.user_id, "now": now, "keep": max_active},
        )
        return UUID(str(row.id))

    @staticmethod
    def _session(row: Any) -> SessionRow:
        return SessionRow(
            id=row.id,
            user_id=row.user_id,
            created_at=row.created_at,
            expires_at=row.expires_at,
            user_agent=row.user_agent,
        )

    async def find_session(self, token_hash: bytes, now: datetime) -> SessionRow | None:
        row = await self._one(
            """
            select id, user_id, created_at, expires_at, user_agent from sessions
             where token_hash = :h and revoked_at is null and expires_at > :now
            """,
            {"h": token_hash, "now": now},
        )
        return None if row is None else self._session(row)

    async def list_sessions(self, now: datetime) -> list[SessionRow]:
        rows = await self._all(
            """
            select id, user_id, created_at, expires_at, user_agent from sessions
             where revoked_at is null and expires_at > :now order by created_at desc
            """,
            {"now": now},
        )
        return [self._session(r) for r in rows]

    async def revoke_session(self, session_id: UUID, now: datetime) -> bool:
        row = await self._one(
            "update sessions set revoked_at = :now where id = :i and revoked_at is null "
            "returning id",
            {"i": session_id, "now": now},
        )
        return row is not None

    async def revoke_all_sessions(self, now: datetime) -> int:
        rows = await self._all(
            "update sessions set revoked_at = :now where revoked_at is null returning id",
            {"now": now},
        )
        return len(rows)

    # --- codes
    async def kill_live_codes(self, now: datetime) -> None:
        await self.conn.execute(
            text("update sign_in_codes set consumed_at = :now where consumed_at is null"),
            {"now": now},
        )

    async def count_codes_since(self, since: datetime) -> list[datetime]:
        rows = await self._all(
            "select created_at from sign_in_codes where created_at > :s", {"s": since}
        )
        return [r.created_at for r in rows]

    async def insert_code(
        self,
        *,
        channel: str,
        code_hash: bytes,
        expires_at: datetime,
        delivered_to: str,
        now: datetime,
    ) -> UUID:
        row = await self._one(
            """
            insert into sign_in_codes
              (user_id, channel, code_hash, expires_at, delivered_to, created_at)
            values (:u, :c, :h, :exp, :to, :now) returning id
            """,
            {
                "u": self.user_id,
                "c": channel,
                "h": code_hash,
                "exp": expires_at,
                "to": delivered_to,
                "now": now,
            },
        )
        return UUID(str(row.id))

    async def live_code(self) -> CodeRow | None:
        row = await self._one(
            """
            select id, channel, code_hash, created_at, expires_at, attempts from sign_in_codes
             where consumed_at is null order by created_at desc limit 1
            """
        )
        if row is None:
            return None
        return CodeRow(
            id=row.id,
            channel=row.channel,
            code_hash=bytes(row.code_hash),
            created_at=row.created_at,
            expires_at=row.expires_at,
            attempts=row.attempts,
        )

    async def bump_attempts(self, code_id: UUID) -> int:
        row = await self._one(
            "update sign_in_codes set attempts = attempts + 1 where id = :i returning attempts",
            {"i": code_id},
        )
        return int(row.attempts)

    async def consume_code(self, code_id: UUID, now: datetime) -> None:
        await self.conn.execute(
            text("update sign_in_codes set consumed_at = :now where id = :i"),
            {"i": code_id, "now": now},
        )

    async def mark_invite_used(self, now: datetime) -> None:
        await self.conn.execute(
            text("update invites set used_at = :now where user_id = :u and used_at is null"),
            {"u": self.user_id, "now": now},
        )

    # --- gate
    async def has_consent(self, kind: str, version: str) -> bool:
        row = await self._one(
            "select 1 as x from consents where kind = :k and version = :v",
            {"k": kind, "v": version},
        )
        return row is not None

    async def add_consent(self, kind: str, version: str, now: datetime) -> bool:
        row = await self._one(
            """
            insert into consents (user_id, kind, version, accepted_at)
            values (:u, :k, :v, :now)
            on conflict (user_id, kind, version) do nothing returning id
            """,
            {"u": self.user_id, "k": kind, "v": version, "now": now},
        )
        return row is not None

    async def get_prefs(self) -> Prefs | None:
        row = await self._one(
            "select decide_modes, home_variant, quiet_start, quiet_end from user_preferences"
        )
        if row is None:
            return None
        return Prefs(
            decide_modes=tuple(row.decide_modes),
            home_variant=row.home_variant,
            quiet_start=row.quiet_start,
            quiet_end=row.quiet_end,
        )

    async def upsert_prefs(
        self,
        *,
        decide_modes: tuple[str, ...] | None,
        home_variant: str | None,
        quiet_start: time | None,
        quiet_end: time | None,
        now: datetime,
    ) -> None:
        await self.conn.execute(
            text(
                """
                insert into user_preferences
                  (user_id, decide_modes, home_variant, quiet_start, quiet_end, updated_at)
                values (:u,
                        coalesce(cast(:m as text[]), '{}'),
                        coalesce(:hv, 'default'),
                        coalesce(cast(:qs as time), time '23:00'),
                        coalesce(cast(:qe as time), time '07:00'),
                        :now)
                on conflict (user_id) do update set
                  decide_modes = coalesce(cast(:m as text[]), user_preferences.decide_modes),
                  home_variant = coalesce(:hv, user_preferences.home_variant),
                  quiet_start  = coalesce(cast(:qs as time), user_preferences.quiet_start),
                  quiet_end    = coalesce(cast(:qe as time), user_preferences.quiet_end),
                  updated_at   = :now
                """
            ),
            {
                "u": self.user_id,
                "m": None if decide_modes is None else list(decide_modes),
                "hv": home_variant,
                "qs": quiet_start,
                "qe": quiet_end,
                "now": now,
            },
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
        return await emit_event(
            self.conn,
            user_id=self.user_id,
            name=name,
            mode=mode,
            starting_point=starting_point,
            screen_id=screen_id,
            props=props,
        )

    async def event_count(self, name: str) -> int:
        row = await self._one("select count(*) as n from events where name = :n", {"n": name})
        return int(row.n)

    async def first_event_props(self, name: str) -> Mapping[str, Any] | None:
        row = await self._one(
            "select props from events where name = :n order by id limit 1", {"n": name}
        )
        if row is None:
            return None
        props = row.props
        return props if isinstance(props, dict) else json.loads(props)

    async def last_event_at(self, name: str) -> datetime | None:
        row = await self._one("select max(ts) as latest from events where name = :n", {"n": name})
        return None if row is None else row.latest

    # --- paper account
    @staticmethod
    def _account(row: Any) -> PaperAccount:
        return PaperAccount(
            starting_paise=int(row.starting_paise),
            created_at=row.created_at,
            last_reset_at=row.last_reset_at,
            reset_count=int(row.reset_count),
        )

    async def get_paper_account(self) -> PaperAccount | None:
        row = await self._one(
            "select starting_paise, created_at, last_reset_at, reset_count from paper_accounts"
        )
        return None if row is None else self._account(row)

    async def create_paper_account(self, starting_paise: int, now: datetime) -> None:
        await self.conn.execute(
            text(
                "insert into paper_accounts (user_id, starting_paise, created_at) "
                "values (:u, :p, :now)"
            ),
            {"u": self.user_id, "p": starting_paise, "now": now},
        )

    async def reset_paper_account(
        self, *, new_paise: int, positions_closed: int, now: datetime
    ) -> PaperAccount:
        old = await self._one("select starting_paise from paper_accounts")
        row = await self._one(
            """
            update paper_accounts
               set starting_paise = :p, last_reset_at = :now, reset_count = reset_count + 1
             returning starting_paise, created_at, last_reset_at, reset_count
            """,
            {"p": new_paise, "now": now},
        )
        await self.conn.execute(
            text(
                """
                insert into paper_account_resets
                  (user_id, at, old_paise, new_paise, positions_closed)
                values (:u, :now, :old, :new, :n)
                """
            ),
            {
                "u": self.user_id,
                "now": now,
                "old": int(old.starting_paise),
                "new": new_paise,
                "n": positions_closed,
            },
        )
        return self._account(row)

    # --- push (a device is "removed" by marking it dead: no role may DELETE)
    @staticmethod
    def _sub(row: Any) -> PushSub:
        return PushSub(
            id=row.id,
            endpoint=row.endpoint,
            p256dh=row.p256dh,
            auth=row.auth,
            user_agent=row.user_agent,
            created_at=row.created_at,
            last_ok_at=row.last_ok_at,
            fail_count=row.fail_count,
        )

    async def upsert_push(
        self, *, endpoint: str, p256dh: str, auth: str, user_agent: str | None, now: datetime
    ) -> UUID:
        try:
            async with self.conn.begin_nested():
                row = await self._one(
                    """
                    insert into push_subscriptions
                      (user_id, endpoint, p256dh, auth, user_agent, created_at)
                    values (:u, :e, :p, :a, :ua, :now)
                    on conflict (endpoint) do update
                      set p256dh = excluded.p256dh, auth = excluded.auth,
                          user_agent = excluded.user_agent, fail_count = 0
                      where push_subscriptions.user_id = :u
                    returning id
                    """,
                    {
                        "u": self.user_id,
                        "e": endpoint,
                        "p": p256dh,
                        "a": auth,
                        "ua": user_agent,
                        "now": now,
                    },
                )
        except DBAPIError:
            raise DeviceTaken from None
        if row is None:
            raise DeviceTaken
        return UUID(str(row.id))

    async def list_push(self) -> list[PushSub]:
        rows = await self._all(
            """
            select id, endpoint, p256dh, auth, user_agent, created_at, last_ok_at, fail_count
              from push_subscriptions where fail_count < :dead order by created_at
            """,
            {"dead": PUSH_DEAD_AFTER_FAILS},
        )
        return [self._sub(r) for r in rows]

    async def delete_push(self, sub_id: UUID) -> bool:
        row = await self._one(
            "update push_subscriptions set fail_count = :dead "
            "where id = :i and fail_count < :dead returning id",
            {"i": sub_id, "dead": PUSH_DEAD_AFTER_FAILS},
        )
        return row is not None

    async def record_push_result(self, sub_id: UUID, *, ok: bool, now: datetime) -> None:
        if ok:
            sql = "update push_subscriptions set fail_count = 0, last_ok_at = :now where id = :i"
        else:
            sql = "update push_subscriptions set fail_count = fail_count + 1 where id = :i"
        await self.conn.execute(text(sql), {"i": sub_id, "now": now})

    # --- reads
    async def list_access_log(self, limit: int) -> list[AccessLogRow]:
        rows = await self._all(
            """
            select ts, accessor_kind, resource_kind, purpose from access_log
             where visible_to_user order by ts desc limit :n
            """,
            {"n": limit},
        )
        return [
            AccessLogRow(
                ts=r.ts,
                accessor_kind=r.accessor_kind,
                resource_kind=r.resource_kind,
                purpose=r.purpose,
            )
            for r in rows
        ]

    async def fills_for_export(self, limit: int) -> list[FillExportRow]:
        rows = await self._all(
            """
            select f.ts, f.order_id, i.display_name as instrument, o.side,
                   f.size_contracts, cast(f.price as text) as price, f.fee_paise, f.liquidity
              from fills f
              join orders o on o.id = f.order_id
              join instruments i on i.id = o.instrument_id
             order by f.ts desc limit :n
            """,
            {"n": limit},
        )
        return [
            FillExportRow(
                ts=r.ts,
                order_id=r.order_id,
                instrument=r.instrument,
                side=r.side,
                contracts=r.size_contracts,
                price=r.price,
                fee_paise=int(r.fee_paise),
                liquidity=r.liquidity,
            )
            for r in rows
        ]


class _PgAdmin(_PgBase, PgAdminReporting, PgCalendarRead, PgCalendarWrite, PgAdminFeedback):
    def __init__(self, conn: AsyncConnection, admin_id: UUID) -> None:
        super().__init__(conn)
        self.admin_id = admin_id

    async def list_requests(self, status: str | None) -> list[AccessRequestRow]:
        rows = (
            await self.conn.execute(
                text(
                    """
                    select id, display_name, email, phone_e164, note, status, created_at, decided_at
                      from access_requests
                     where (cast(:s as text) is null or status = :s)
                     order by created_at desc limit 200
                    """
                ),
                {"s": status},
            )
        ).all()
        return [_request(r) for r in rows]

    async def get_request(self, request_id: UUID) -> AccessRequestRow | None:
        row = (
            await self.conn.execute(
                text(
                    """
                    select id, display_name, email, phone_e164, note, status, created_at, decided_at
                      from access_requests where id = :i
                    """
                ),
                {"i": request_id},
            )
        ).first()
        return None if row is None else _request(row)

    async def issue_invite(
        self, *, request_id: UUID, code_hash: bytes, now: datetime
    ) -> IssuedInvite | None:
        row = (
            await self.conn.execute(
                text(
                    "select invite_id, display_name, email, phone_e164 "
                    "from app.issue_invite(:r, :a, :h)"
                ),
                {"r": request_id, "a": self.admin_id, "h": code_hash},
            )
        ).first()
        if row is None:
            return None
        return IssuedInvite(
            invite_id=row.invite_id,
            display_name=row.display_name,
            email=row.email,
            phone_e164=row.phone_e164,
        )

    async def decline_request(self, request_id: UUID, now: datetime) -> bool:
        row = (
            await self.conn.execute(
                text(
                    """
                    update access_requests
                       set status = 'declined', decided_by = :a, decided_at = :now
                     where id = :i and status = 'pending' returning id
                    """
                ),
                {"i": request_id, "a": self.admin_id, "now": now},
            )
        ).first()
        return row is not None

    async def get_user(self, user_id: UUID) -> UserRow | None:
        row = (
            await self.conn.execute(
                text(
                    "select id, email, phone_e164, display_name, role, status "
                    "from users where id = :i"
                ),
                {"i": user_id},
            )
        ).first()
        return None if row is None else _user(row)

    async def revoke_user(self, user_id: UUID) -> bool:
        row = (
            await self.conn.execute(
                text("update users set status = 'revoked' where id = :i returning id"),
                {"i": user_id},
            )
        ).first()
        return row is not None

    async def count_active_traders(self) -> int:
        row = (
            await self.conn.execute(
                text("select count(*) as n from users where status = 'active' and role = 'user'")
            )
        ).one()
        return int(row.n)

    async def list_users(self) -> list[UserRow]:
        rows = (
            await self.conn.execute(
                text(
                    "select id, email, phone_e164, display_name, role, status "
                    "from users order by created_at"
                )
            )
        ).all()
        return [_user(r) for r in rows]


class _PgSystem:
    def __init__(self, conn: AsyncConnection) -> None:
        self.conn = conn

    async def active_user_ids(self) -> list[UUID]:
        rows = (
            await self.conn.execute(
                text(
                    "select id from users where status = 'active' and role = 'user' "
                    "order by created_at"
                )
            )
        ).all()
        return [r.id for r in rows]

    async def users_with_unsent_alerts(self, kinds: Sequence[str], since: datetime) -> list[UUID]:
        rows = await self.conn.execute(
            text(
                "select distinct user_id from alerts where kind = any(:kinds) and not held "
                "and push_sent_at is null and read_at is null and created_at >= :since"
            ),
            {"kinds": list(kinds), "since": since},
        )
        return [r.user_id for r in rows]


class PgStore:
    """The ``Store`` over two engines: ``fortitude_app`` and ``fortitude_admin``."""

    def __init__(
        self,
        app_engine: AsyncEngine,
        admin_engine: AsyncEngine | None,
        system_engine: AsyncEngine | None = None,
    ) -> None:
        self._app = app_engine
        self._admin = admin_engine
        self._system = system_engine

    @asynccontextmanager
    async def system(self) -> AsyncIterator[_PgSystem]:
        """``fortitude_system``, for the scheduled jobs that walk every trader."""
        if self._system is None:
            raise RuntimeError("DATABASE_URL_SYSTEM is not set; scheduled jobs cannot run")
        async with as_system(self._system) as conn:
            yield _PgSystem(conn)

    @asynccontextmanager
    async def anon(self) -> AsyncIterator[AnonTx]:
        async with self._app.begin() as conn:
            yield _PgAnon(conn)

    @asynccontextmanager
    async def user(self, user_id: UUID) -> AsyncIterator[UserTx]:
        async with as_user(self._app, user_id) as conn:
            yield _PgUser(conn, user_id)

    @asynccontextmanager
    async def admin(self, admin_id: UUID, purpose: str) -> AsyncIterator[AdminTx]:
        if self._admin is None:
            raise RuntimeError("DATABASE_URL_ADMIN is not set; this process has no admin access")
        async with as_admin(self._admin, admin_id=admin_id, purpose=purpose) as conn:
            yield _PgAdmin(conn, admin_id)
