"""One engine per database role, and the scoping that makes RLS work.

Handover 5.3. The whole of row-level security rests on one fact: every
statement that touches a user's data runs in a transaction where
``app.user_id`` has been set to that user. :func:`as_user` is the only way this
codebase does that, and it is a context manager rather than a function so the
transaction boundary and the scope boundary are the same thing.

**Why ``SET LOCAL`` and not ``SET``.** ``set_config(…, is_local => true)`` is
undone at commit or rollback. A connection returned to the pool therefore
carries no scope, so the next request cannot inherit the previous user's — the
failure mode being one trader seeing another's positions, which is the single
worst bug this system could have. A plain ``SET`` would survive in the pool.

**Why one engine per role and not one per service.** A service connects as
exactly one role (``Settings.database_url`` returns only its own), and that is
TB2: the api never holds a connection that can read as ``fortitude_system``. The
cache here is keyed on the URL so a process that legitimately needs two — the
api, which has ``fortitude_app`` and ``fortitude_admin`` — gets two pools and
not one shared one.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from fortitude_core.config import Settings

__all__ = [
    "AdminScopeError",
    "as_admin",
    "as_system",
    "as_trade_writer",
    "as_user",
    "dispose_engines",
    "engine_for",
    "get_engine",
    "pool_limits",
    "use_selector_event_loop",
]


def use_selector_event_loop() -> None:
    """On Windows, swap the default event loop for one psycopg can use.

    Python 3.12 on Windows defaults to ``ProactorEventLoop``, and psycopg's
    async connection refuses to run on it: *"Psycopg cannot use the
    'ProactorEventLoop' to run in async mode"*. Without this, every service
    starts, answers its health check, and fails on its first database query.

    The second Windows-only concession in this project, after the native
    supervisor — ``docs/adr/0002-local-toolchain.md`` keeps the list. The third,
    the signer's loopback transport, went with the signer. This one is not
    refused in prod: the box is Linux, where it is a no-op, so there is nothing
    to refuse.

    Must be called before ``asyncio.run``. Every service's ``__main__`` does.
    """
    import asyncio
    import sys

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


# Small pools on purpose. The box is one machine; a pool of 20 per service
# across six services is 120 connections against a Postgres configured for 100,
# and the failure is a refused connection during a trade.
#
# The budget (R4, review of 26 Nov 2026): the box runs seven pools - the api's
# app, admin and system, the worker's three, the engine's one - against
# max_connections = 50. At the old fixed 5 + 5 that was 70 at a burst. Both
# numbers are now config (DB_POOL_SIZE, DB_MAX_OVERFLOW); prod.defaults.env sets
# 2 + 3, so 14 held and 35 at most, leaving room for the agent's two, psql, the
# nightly backup and a migration. Local and CI keep the old 5 + 5.
_POOL_SIZE: Final = 5
_MAX_OVERFLOW: Final = 5
_POOL_RECYCLE_SECONDS: Final = 1_800


def pool_limits(env: Mapping[str, str] | None = None) -> tuple[int, int]:
    """``(pool_size, max_overflow)`` from DB_POOL_SIZE and DB_MAX_OVERFLOW.

    A value that is not a whole number, or a pool below 1 / overflow below 0, is
    a config error rather than a silent default: a typo here is how the box
    ends up with either no headroom or a refused connection during a trade.
    """
    source = os.environ if env is None else env

    def _read(name: str, default: int, floor: int) -> int:
        raw = source.get(name, "").strip()
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError:
            raise ValueError(f"{name} must be a whole number, got {raw!r}") from None
        if value < floor:
            raise ValueError(f"{name} must be at least {floor}, got {value}")
        return value

    size = _read("DB_POOL_SIZE", _POOL_SIZE, 1)
    overflow = _read("DB_MAX_OVERFLOW", _MAX_OVERFLOW, 0)
    # One service may be given more than the rest (DB_POOL_SIZE_ENGINE and
    # DB_MAX_OVERFLOW_ENGINE in prod): the engine, since it serves
    # the api's trade calls as well as its own loops (ADR 0012).
    service = source.get("SERVICE_NAME", "").strip().upper()
    if service:
        size = _read(f"DB_POOL_SIZE_{service}", size, 1)
        overflow = _read(f"DB_MAX_OVERFLOW_{service}", overflow, 0)
    return size, overflow


_engines: dict[str, AsyncEngine] = {}


class AdminScopeError(RuntimeError):
    """Raised when a cross-user connection is opened without a purpose.

    Handover 5.1: "every admin request writes ``access_log``". A reader with no
    stated purpose is the thing S32 exists to make impossible.
    """


def get_engine(url: str) -> AsyncEngine:
    """The engine for this role URL, created once per process."""
    engine = _engines.get(url)
    if engine is None:
        pool_size, max_overflow = pool_limits()
        engine = create_async_engine(
            url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_recycle=_POOL_RECYCLE_SECONDS,
            # A connection the database closed under us looks healthy until the
            # first statement, which would be an order.
            pool_pre_ping=True,
            future=True,
        )
        _engines[url] = engine
    return engine


def engine_for(settings: Settings) -> AsyncEngine:
    """The engine for the role this service connects as."""
    return get_engine(settings.database_url())


async def dispose_engines() -> None:
    """Close every pool. Called from each service's shutdown hook."""
    for engine in list(_engines.values()):
        await engine.dispose()
    _engines.clear()


@asynccontextmanager
async def as_user(engine: AsyncEngine, user_id: UUID) -> AsyncIterator[AsyncConnection]:
    """One transaction, scoped to ``user_id``.

    Everything inside sees only that user's rows, enforced by the database
    rather than by the query. A query that forgets its ``where user_id = …``
    returns the right rows anyway, and one that asks for someone else's returns
    none.
    """
    if not isinstance(user_id, UUID):  # pragma: no cover - a type error at runtime
        raise TypeError(f"as_user needs a UUID, got {type(user_id).__name__}")

    async with engine.begin() as conn:
        await conn.execute(
            text("select set_config('app.user_id', :user_id, true)"),
            {"user_id": str(user_id)},
        )
        yield conn


@asynccontextmanager
async def as_system(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """One transaction with no user scope, for ``fortitude_system``.

    The engine, the worker and the notifier are deterministic services that
    take no free-text user input, so their policies are ``using (true)`` and
    they work across users by design (5.1). This is a separate function from
    :func:`as_user` so that "this code reads everyone's rows" is a visible
    choice at the call site and not the absence of an argument.
    """
    async with engine.begin() as conn:
        yield conn


#: How long a trade transaction may wait for a lock, run one statement, or sit
#: idle before Postgres ends it. The lock wait is under the trade bridge's 15 s,
#: so a trader hears an answer; the idle limit is above the longest honest pause
#: (three live book reads at 3 s each). (Assumption)
_TRADE_LOCK_TIMEOUT: Final = "10s"
_TRADE_STATEMENT_TIMEOUT: Final = "20s"
_TRADE_IDLE_TIMEOUT: Final = "30s"


@asynccontextmanager
async def as_trade_writer(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """:func:`as_system`, with limits on waiting. For the trade service.

    A trade transaction holds its trader's lock, so one that hangs stops that
    trader's stops being watched. These limits end it: Postgres rolls it back
    and the lock goes with it.
    """
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "select set_config('lock_timeout', :lock, true), "
                "set_config('statement_timeout', :statement, true), "
                "set_config('idle_in_transaction_session_timeout', :idle, true)"
            ),
            {
                "lock": _TRADE_LOCK_TIMEOUT,
                "statement": _TRADE_STATEMENT_TIMEOUT,
                "idle": _TRADE_IDLE_TIMEOUT,
            },
        )
        yield conn


@asynccontextmanager
async def as_admin(
    engine: AsyncEngine, *, admin_id: UUID, purpose: str
) -> AsyncIterator[AsyncConnection]:
    """One transaction as ``fortitude_admin``, with the purpose recorded.

    ``purpose`` is not decoration. The admin policies read across users, and
    the only thing that makes that acceptable is that he can see it happened
    (S32), so the caller has to say why before it gets the connection. The
    ``access_log`` row itself is written by ``fortitude_core.audit.log_access``
    inside this transaction.
    """
    if not purpose.strip():
        raise AdminScopeError("an admin connection needs a purpose; it goes in access_log")

    async with engine.begin() as conn:
        # Scoped to the admin, not to the user being looked at: the admin
        # policies are `using (true)`, and this is what identifies the reader.
        await conn.execute(
            text("select set_config('app.user_id', :admin_id, true)"),
            {"admin_id": str(admin_id)},
        )
        yield conn
