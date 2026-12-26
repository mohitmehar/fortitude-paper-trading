"""Fixtures for the tests that need a real Postgres 17.

Everything here is marked ``db`` (see ``pytestmark`` in each module) and runs
under ``make test-db``, which CI runs as its own job against a
``postgres:17`` service container.

**One connection, ``SET LOCAL ROLE`` for the rest.** The handover sketches an
engine per role. This harness instead opens one connection as the owner and
switches role inside the transaction. The two are equivalent for what is being
tested — after ``SET ROLE`` the current user is a non-superuser runtime role,
so grants and RLS policies are enforced exactly as they are for a connection
that logged in as that role — and it means the test harness needs none of the
six role passwords, which is one fewer place for a credential to live.

**Every test runs in a transaction that is rolled back.** So the tests leave
the database as they found it and can run in any order, and ``SET LOCAL`` of
both the role and ``app.user_id`` is undone for free at rollback.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from fortitude_core.config import read_dotenv
from fortitude_core.db import use_selector_event_loop

# At import time, before pytest-asyncio builds a loop, and for the same reason
# every service calls this in `main`: psycopg's async connection refuses to run
# on Windows' default ProactorEventLoop. Setting the policy here rather than
# overriding pytest-asyncio's `event_loop_policy` fixture, which is deprecated,
# and reusing the function the services use rather than repeating the rule.
# A no-op on Linux, which is what CI and the box run.
use_selector_event_loop()

REPO_ROOT = Path(__file__).resolve().parents[2]

# The runtime roles, in the order the handover lists them (5.1).
RUNTIME_ROLES = (
    "fortitude_app",
    "fortitude_admin",
    "fortitude_system",
    "fortitude_agent",
)

# Retired by the paper-trading pivot. 0013 names it in 51 policies, so a fresh
# database still has to create it to get as far as 0018 - which takes it out of
# all of them and revokes everything it holds. It is deliberately NOT in
# RUNTIME_ROLES: nothing connects as it, and
# test_the_retired_signer_role_reaches_nothing asserts it cannot.
RETIRED_ROLE = "fortitude_signer"
OWNER_ROLE = "fortitude_migrator"


#: The explicit "this database may be destroyed" opt-in. CI sets it; a laptop
#: should not, unless the database really is disposable.
THROWAWAY_FLAG = "TEST_DATABASE_IS_THROWAWAY"


def throwaway_database_was_named() -> bool:
    """Did someone deliberately point us at a database that may be destroyed?

    Two tests in ``test_migrations.py`` run ``alembic downgrade base``, which
    drops every table the migrations ever made. Falling back to
    ``DATABASE_URL_MIGRATOR`` is right for the read-only suites and catastrophic
    for those two: on a laptop that URL is the REAL database, so `make test-db`
    would silently destroy the price history, the instruments and anything else
    committed to it.

    That is not hypothetical. It went unnoticed here for a while, and it is the
    most likely explanation for 13,742 ingested candle rows that were gone by
    the time anybody looked.

    **This used to ask only whether ``TEST_DATABASE_URL`` was set, and that was
    not enough: it failed again on 14 Nov 2026 and took the local database's
    instruments, candles and users with it.** The sequence is the obvious one in
    hindsight. The engine's and the api's pg suites read ``TEST_DATABASE_URL``
    to choose a database, so anyone wanting to run those suites points it at the
    only migrated database they have - the real one - and by doing so told this
    function the database was disposable. Setting a URL says *where*; it does
    not say *destroyable*. These two tests are the only ones in the repo that
    need the second permission, so they now ask for it separately.

    ``TEST_DATABASE_URL`` therefore still selects the database for every suite,
    and ``TEST_DATABASE_IS_THROWAWAY=1`` is what licenses dropping it. CI sets
    both, because its Postgres is a service container that dies with the job.
    Anyone else gets a skip naming the flag, rather than an empty database and
    an afternoon working out why.
    """
    env = {**read_dotenv(REPO_ROOT / ".env"), **os.environ}
    return env.get(THROWAWAY_FLAG, "").strip().lower() in ("1", "true", "yes")


def _resolve_url() -> str | None:
    """The database to test against, or ``None`` to skip.

    ``TEST_DATABASE_URL`` first, because that is what CI sets and what a
    throwaway database should be given. Otherwise the migrator URL from
    ``.env``, which is how a laptop runs it.
    """
    env = {**read_dotenv(REPO_ROOT / ".env"), **os.environ}
    url = env.get("TEST_DATABASE_URL") or env.get("DATABASE_URL_MIGRATOR")
    if not url:
        return None
    # psycopg3 for both the sync tests and the async services, so there is one
    # driver to reason about.
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


@pytest.fixture(scope="session")
def database_url() -> str:
    url = _resolve_url()
    if url is None:
        pytest.skip(
            "no database: set TEST_DATABASE_URL, or copy .env.example to .env "
            "and run `make db-reset`"
        )
    return url


def _as_migrator(url: str) -> str:
    """Rewrite ``url`` to connect as ``fortitude_migrator``.

    CI hands over a superuser URL for a throwaway database. If the migrations
    ran as that superuser, it would own every table — and three tests here turn
    on ``fortitude_migrator`` being the owner:
    ``test_the_owner_is_also_subject_to_rls`` and
    ``test_the_trigger_is_what_stops_the_owner`` would both get "permission
    denied" instead of the thing they are checking, and they would pass on a
    laptop and fail in CI. So the schema is always built by the role that owns
    it in production.

    The password is the dev one from ``db/init/00_roles.sql``. These tests only
    ever run against a local or CI database that has exactly those passwords.
    """
    parsed = urlsplit(url)
    if parsed.username == OWNER_ROLE:
        return url
    host = parsed.hostname or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    return urlunsplit(
        (
            parsed.scheme,
            f"{OWNER_ROLE}:dev_migrator_pw@{host}{port}",
            parsed.path,
            parsed.query,
            parsed.fragment,
        )
    )


def _require_roles(engine: Engine) -> None:
    """Check that db/init/00_roles.sql has been applied to this database.

    The harness does not run it. It needs a superuser — it creates login roles
    and grants on the database — and a test suite that carries privileged SQL
    is a test suite that can change the thing it is measuring. Both
    environments already run it somewhere better:

    * **a laptop**, through ``make dev`` or ``make db-reset``, which call
      ``scripts/dev.mjs`` and ``psql`` as the local superuser;
    * **CI**, in its own step before ``make test-db``.

    Two checks, because they fail for different reasons and roles are
    cluster-wide while grants are per-database — a role that exists proves
    nothing about a database it has never been granted anything in.
    """
    wanted = {OWNER_ROLE, *RUNTIME_ROLES}
    fix = "Run `make db-reset`, which applies db/init/00_roles.sql as a superuser."

    with engine.connect() as conn:
        present = set(
            conn.execute(
                text("select rolname from pg_roles where rolname = any(:names)"),
                {"names": sorted(wanted)},
            ).scalars()
        )
        if present != wanted:
            pytest.skip(f"missing login roles {sorted(wanted - present)}. {fix}")

        can_create = conn.execute(
            text("select has_schema_privilege(:role, 'public', 'CREATE')"),
            {"role": OWNER_ROLE},
        ).scalar()
        if not can_create:
            pytest.skip(
                f"{OWNER_ROLE} has no CREATE on schema public in this database, so the "
                f"migrations cannot run. {fix}"
            )


@pytest.fixture(scope="session")
def migrated(database_url: str) -> Iterator[Engine]:
    """A database at ``head``, built by the role that owns it in production.

    Idempotent: running the suite twice against the same database is the same
    as running it once.
    """
    # Checked on whatever URL we were given, which in CI is a superuser one and
    # on a laptop is the migrator itself.
    bootstrap = create_engine(database_url, future=True)
    try:
        _require_roles(bootstrap)
    finally:
        bootstrap.dispose()

    # Everything from here connects as the owner, so the schema is built by the
    # same role that builds it in production. See _as_migrator.
    owner_url = _as_migrator(database_url)

    # Alembic reads the URL from the environment (db/migrations/env.py).
    os.environ["DATABASE_URL_MIGRATOR"] = owner_url

    from alembic import command
    from alembic.config import Config

    config = Config(str(REPO_ROOT / "db" / "alembic.ini"))
    command.upgrade(config, "head")

    engine = create_engine(owner_url, future=True)
    yield engine
    engine.dispose()


@pytest.fixture
def owner_conn(migrated: Engine) -> Iterator[Connection]:
    """A connection as the object owner, rolled back at the end of the test."""
    with migrated.connect() as conn:
        transaction = conn.begin()
        try:
            yield conn
        finally:
            transaction.rollback()


@contextmanager
def as_role(conn: Connection, role: str, user_id: UUID | None = None) -> Iterator[Connection]:
    """Run the block as ``role``, optionally scoped to ``user_id``.

    ``SET LOCAL`` on both, so the outer rollback undoes them and one test
    cannot leak a role into the next.

    The previous role and scope are restored rather than reset, so these nest.
    That matters because seeding happens as ``fortitude_system`` and some
    tests seed in the middle of a block that is already acting as another
    role; a bare ``RESET ROLE`` would quietly drop them back to the session
    user and the rest of the block would test the wrong thing.
    """
    before_role = conn.execute(text("select current_user")).scalar()
    before_scope = conn.execute(text("select current_setting('app.user_id', true)")).scalar() or ""

    conn.execute(text(f"set local role {role}"))
    if user_id is not None:
        conn.execute(
            text("select set_config('app.user_id', :u, true)"),
            {"u": str(user_id)},
        )
    try:
        yield conn
    finally:
        try:
            conn.execute(text(f"set local role {before_role}"))
            conn.execute(text("select set_config('app.user_id', :u, true)"), {"u": before_scope})
        except DBAPIError:
            # A statement in the block failed, so the transaction is aborted and
            # every command until the rollback is refused — including these. The
            # caller's savepoint or the fixture's rollback undoes the role and
            # the scope anyway, because both were SET LOCAL. Raising here would
            # replace the real failure with a confusing one.
            pass


# The role the harness seeds as. `fortitude_migrator` owns every table and —
# because of FORCE ROW LEVEL SECURITY and the fact that no policy names it —
# can create tables but not write rows. That is the design (R7), so the tests
# write their fixtures as the engine does: cross-user, through the
# `*_system` policies. db/init/00_roles.sql grants the membership that makes
# `SET ROLE` possible, and 0014_seed_reference.up.sql does the same thing for
# the same reason.
DEFINER_ROLE = "fortitude_definer"
SEED_ROLE = "fortitude_system"


def make_user(conn: Connection, *, role: str = "user") -> UUID:
    """Insert a user and return its id."""
    user_id = uuid4()
    with as_role(conn, SEED_ROLE):
        conn.execute(
            text(
                "insert into users (id, email, display_name, role, status) "
                "values (:id, :email, :name, :role, 'active')"
            ),
            {
                "id": user_id,
                "email": f"{user_id}@fortitude.test",
                "name": "Test Trader",
                "role": role,
            },
        )
    return user_id


@pytest.fixture
def two_users(owner_conn: Connection) -> tuple[UUID, UUID]:
    """Two unrelated users, for the cross-user isolation tests."""
    return make_user(owner_conn), make_user(owner_conn)


@pytest.fixture
def prod_grants(migrated: Engine, database_url: str) -> Iterator[Connection]:
    """A superuser connection whose transaction has the production memberships.

    ``migrated`` first, so the schema is at head (built by the migrator).
    """
    engine = create_engine(database_url, future=True)
    try:
        with engine.connect() as conn:
            transaction = conn.begin()
            try:
                if not conn.execute(
                    text("select rolsuper from pg_roles where rolname = current_user")
                ).scalar():
                    pytest.skip(
                        "needs a superuser TEST_DATABASE_URL (as CI gives) to rebuild the "
                        "production role memberships inside a rolled-back transaction"
                    )
                # Exactly what production-roles.sql grants, and nothing else.
                for role in (
                    "fortitude_app",
                    "fortitude_admin",
                    "fortitude_agent",
                    "fortitude_signer",
                    "fortitude_system",
                    DEFINER_ROLE,
                ):
                    if conn.execute(
                        text("select 1 from pg_roles where rolname = :r"), {"r": role}
                    ).scalar():
                        conn.execute(text(f"revoke {role} from {OWNER_ROLE}"))
                conn.execute(
                    text(f"grant fortitude_system to {OWNER_ROLE} with inherit false, set true")
                )
                conn.execute(
                    text(
                        f"grant {'fortitude_definer'} to {OWNER_ROLE} with inherit false, set true"
                    )
                )
                conn.execute(
                    text(f"grant fortitude_system to {'fortitude_definer'} with inherit true")
                )
                yield conn
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def public_tables(conn: Connection) -> list[str]:
    """Every ordinary or partitioned table in ``public``, alphabetically."""
    rows = conn.execute(
        text(
            """
            select c.relname
              from pg_class c
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public'
               and c.relkind in ('r', 'p')
               and c.relname <> 'alembic_version'
             order by c.relname
            """
        )
    ).scalars()
    return list(rows)


def user_tables(conn: Connection) -> list[str]:
    """Public tables carrying a ``user_id`` column — the RLS-scoped ones."""
    rows = conn.execute(
        text(
            """
            select c.relname
              from pg_class c
              join pg_namespace n on n.oid = c.relnamespace
              join pg_attribute a on a.attrelid = c.oid
             where n.nspname = 'public'
               and c.relkind in ('r', 'p')
               and a.attname = 'user_id'
               and a.attnum > 0
               and not a.attisdropped
             order by c.relname
            """
        )
    ).scalars()
    return list(rows)
