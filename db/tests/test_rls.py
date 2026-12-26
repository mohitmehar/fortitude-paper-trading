"""R7: every table has row-level security forced, with a policy, and no
runtime role can see another user's rows.

These tests are deliberately *structural* — they enumerate the catalogue
rather than listing table names. A table added in F7 or F13 without RLS fails
this suite on the day it is added, which a hand-written list would not do.

The loops are inside the tests rather than in ``parametrize`` because the table
list comes from the database, and a parametrised list would have to be built at
collection time, when no connection exists yet. The assertion messages name
every table that failed, so one run still tells you all of them.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from db.tests import conftest, factories
from db.tests.conftest import (
    OWNER_ROLE,
    RETIRED_ROLE,
    RUNTIME_ROLES,
    as_role,
    make_user,
    public_tables,
    user_tables,
)

pytestmark = pytest.mark.db


def test_the_schema_is_not_empty(owner_conn: Connection) -> None:
    """A guard on the guards: if the migrations did not run, every test below
    would pass by having nothing to check."""
    tables = public_tables(owner_conn)
    assert len(tables) > 40, f"expected the whole v1 schema, found {len(tables)}: {tables}"


def test_every_table_has_forced_rls(owner_conn: Connection) -> None:
    missing = owner_conn.execute(
        text(
            """
            select c.relname
              from pg_class c
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public'
               and c.relkind in ('r', 'p')
               and c.relname <> 'alembic_version'
               and not (c.relrowsecurity and c.relforcerowsecurity)
             order by c.relname
            """
        )
    ).scalars()
    assert list(missing) == [], f"tables without ENABLE + FORCE row level security: {list(missing)}"


def test_every_table_has_a_policy(owner_conn: Connection) -> None:
    """RLS with no policy denies everything, which looks safe and breaks the
    service instead. Both halves have to be there."""
    without = owner_conn.execute(
        text(
            """
            select c.relname
              from pg_class c
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public'
               and c.relkind in ('r', 'p')
               and c.relname <> 'alembic_version'
               and not exists (
                     select 1 from pg_policy p where p.polrelid = c.oid
                   )
             order by c.relname
            """
        )
    ).scalars()
    assert list(without) == [], f"tables with RLS but no policy: {list(without)}"


def test_the_retired_signer_role_reaches_nothing(owner_conn: Connection) -> None:
    """0018. Spec 01 asks for five roles; the sixth is retired.

    It cannot simply be absent: revision 0013 names it in 51 policies, so a
    fresh database has to create it to get as far as 0018. What 0018 guarantees
    instead is that by the time the migrations finish it is named in no policy
    and holds no privilege — which is the property that matters, and the one a
    later migration could accidentally undo by granting on a table in a loop
    over `pg_roles`.

    `scripts/drop_signer_role.sql` removes the role itself, as a superuser.
    That is optional, so this test tolerates the role existing or not.
    """
    policies = owner_conn.execute(
        text(
            """
            select tablename, policyname from pg_policies
             where schemaname = 'public' and :role = any(roles)
             order by tablename, policyname
            """
        ),
        {"role": RETIRED_ROLE},
    ).all()
    assert policies == [], f"{RETIRED_ROLE} is still named in policies: {policies}"

    for view in ("table_privileges", "column_privileges"):
        held = owner_conn.execute(
            text(
                f"""
                select table_name, privilege_type
                  from information_schema.{view}
                 where grantee = :role
                 order by table_name, privilege_type
                """  # noqa: S608 - `view` is one of two literals above
            ),
            {"role": RETIRED_ROLE},
        ).all()
        assert held == [], f"{RETIRED_ROLE} still holds {view}: {held}"

    assert RETIRED_ROLE not in RUNTIME_ROLES, (
        "the retired role is back in RUNTIME_ROLES; the isolation tests would "
        "then assert a trust boundary for a process that does not exist"
    )


def test_runtime_roles_cannot_bypass(owner_conn: Connection) -> None:
    """No BYPASSRLS, no superuser, and no runtime role owns a table — an owner
    without FORCE would see everything."""
    rows = owner_conn.execute(
        text(
            """
            select rolname, rolbypassrls, rolsuper, rolcreatedb, rolcreaterole
              from pg_roles
             where rolname = any(:roles)
             order by rolname
            """
        ),
        {"roles": [*RUNTIME_ROLES, OWNER_ROLE]},
    ).all()

    assert len(rows) == len(RUNTIME_ROLES) + 1, f"missing login roles: {rows}"
    for name, bypass, superuser, createdb, createrole in rows:
        assert not bypass, f"{name} has BYPASSRLS"
        assert not superuser, f"{name} is a superuser"
        assert not createdb, f"{name} can create databases"
        assert not createrole, f"{name} can create roles"

    owned = owner_conn.execute(
        text(
            """
            select c.relname, r.rolname
              from pg_class c
              join pg_namespace n on n.oid = c.relnamespace
              join pg_roles r on r.oid = c.relowner
             where n.nspname = 'public'
               and c.relkind in ('r', 'p')
               and r.rolname = any(:roles)
             order by c.relname
            """
        ),
        {"roles": list(RUNTIME_ROLES)},
    ).all()
    assert owned == [], (
        f"runtime roles own tables, so FORCE is the only thing stopping them: {owned}"
    )


def test_the_owner_is_also_subject_to_rls(owner_conn: Connection) -> None:
    """FORCE applies to the owner too. Without it, `fortitude_migrator` would
    be a quiet way around every policy.

    **Asked of the catalogue and of Postgres, not of a row count** (RECONCILE
    item 1d). This test used to count every row in ``trade_cards`` and expect
    zero, which assumes nothing else has ever committed one - and
    ``pytest-randomly`` can schedule it after the api suite, which does. Worse
    than a flake: on an empty database it passed **for the wrong reason**, and
    the first row anyone committed showed that it had never been testing FORCE
    at all. See the test below for what it was actually measuring.

    ``row_security = off`` is the direct question. For a table's owner it is
    honoured silently when RLS is merely enabled, and refused outright when
    RLS is *forced* - Postgres even names the remedy in its hint. So the
    refusal is the proof, it needs no rows, and it cannot pass by accident.
    """
    with as_role(owner_conn, OWNER_ROLE):
        forced = owner_conn.execute(
            text(
                "select relrowsecurity and relforcerowsecurity "
                "  from pg_class where relname = 'trade_cards'"
            )
        ).scalar()
        assert forced, "trade_cards does not have RLS forced"

        savepoint = owner_conn.begin_nested()
        with pytest.raises(DBAPIError) as refused:
            owner_conn.execute(text("set local row_security = off"))
            owner_conn.execute(text("select count(*) from trade_cards"))
        savepoint.rollback()

    assert "row-level security" in str(refused.value), str(refused.value)


def test_the_owner_reads_through_a_policy_rather_than_around_one(
    owner_conn: Connection,
) -> None:
    """And what it reads is every row, which is worth stating out loud.

    ``db/init/00_roles.sql`` grants ``fortitude_system`` to
    ``fortitude_migrator``, and production needs that grant: a migration that
    touches data says ``set local role fortitude_system`` in plain sight.
    Membership is inherited by default, and RLS policies apply to any role the
    current user has the privileges of - so the owner picks up every
    ``*_system`` policy, each of which is ``using (true)``.

    That is the design, not a hole: the migrator holds the schema and every
    password-bearing migration anyway. But it is **not** what the test above
    was claiming, and the difference only became visible once a row existed.
    ``grant fortitude_system to fortitude_migrator with inherit false`` would
    close it while leaving ``set local role`` working, since that needs
    membership and not inherited privilege. ``db/init/`` has another owner;
    the note is in ``docs/schema-requests/module-2.md``.

    Scoped to the row this test seeded, so it says the same thing whatever
    else has committed.
    """
    user_id = make_user(owner_conn)

    with as_role(owner_conn, conftest.SEED_ROLE):
        factories.insert_row(owner_conn, "trade_cards", user_id=user_id)

    with as_role(owner_conn, OWNER_ROLE):
        inherits_system = owner_conn.execute(
            text("select pg_has_role(current_user, 'fortitude_system', 'USAGE')")
        ).scalar()
        rows = owner_conn.execute(
            text("select count(*) from trade_cards where user_id = :u"),
            {"u": user_id},
        ).scalar()

    assert inherits_system, (
        "the owner no longer inherits fortitude_system, so this test is stale - "
        "and the read below should now be refused rather than allowed"
    )
    assert rows == 1, (
        "the owner saw neither the seeded row nor an error, which means it is "
        "no longer inheriting the *_system policy this test documents"
    )


def test_every_user_table_has_a_factory(owner_conn: Connection) -> None:
    """The isolation test below is only as good as its coverage: a user table
    with no factory is a table nobody checked."""
    tables = set(user_tables(owner_conn))
    known = set(factories.FACTORIES)

    assert tables - known == set(), f"user tables with no factory: {sorted(tables - known)}"
    assert known - tables == set(), f"factories for tables that are gone: {sorted(known - tables)}"


def test_cross_user_isolation(owner_conn: Connection, two_users: tuple[UUID, UUID]) -> None:
    """For every user table: B cannot read A's row, and B cannot write a row
    owned by someone else.

    Run as ``fortitude_app``, the role the API uses, which is the one that sees
    free-text user input.

    The forbidden write is attempted for a *third* user, not for A. Several
    tables are keyed on ``user_id`` alone — ``user_preferences``,
    ``whatsapp_links`` — so a second row for A would be refused by a unique
    index whether RLS was working or not, and the test would pass for the
    wrong reason.

    A role with no SELECT grant at all counts as a pass. ``events``,
    ``audit_events`` and ``jobs`` are insert-only for ``fortitude_app``
    (handover 5.1), which is a stronger guarantee than a policy.
    """
    alice, bob = two_users
    carol = make_user(owner_conn)

    leaked: list[str] = []
    writable: list[str] = []

    for table in sorted(factories.FACTORIES):
        savepoint = owner_conn.begin_nested()
        try:
            with as_role(owner_conn, conftest.SEED_ROLE):
                factories.insert_row(owner_conn, table, user_id=alice)

            with as_role(owner_conn, "fortitude_app", user_id=bob):
                read = owner_conn.begin_nested()
                try:
                    seen = owner_conn.execute(
                        text(f"select count(*) from {table} where user_id = :a"),  # noqa: S608
                        {"a": alice},
                    ).scalar()
                    if seen:
                        leaked.append(table)
                except DBAPIError as error:
                    if "permission denied" not in str(error):
                        raise
                finally:
                    read.rollback()

                write = owner_conn.begin_nested()
                try:
                    factories.insert_row(owner_conn, table, user_id=carol)
                    writable.append(table)
                except DBAPIError:
                    pass
                finally:
                    write.rollback()
        finally:
            savepoint.rollback()

    assert leaked == [], f"one user could read another's rows in: {leaked}"
    assert writable == [], f"one user could write rows owned by another in: {writable}"


def test_the_isolation_test_would_notice_a_missing_policy(owner_conn: Connection) -> None:
    """Prove the mechanism rather than trusting it: a table whose policy says
    `using (true)` is visible across users, and the query above catches it."""
    alice = make_user(owner_conn)
    bob = make_user(owner_conn)
    owner_conn.execute(text("create table rls_canary (user_id uuid not null, note text)"))
    owner_conn.execute(text("alter table rls_canary enable row level security"))
    owner_conn.execute(text("alter table rls_canary force row level security"))
    owner_conn.execute(
        text("create policy canary_everything on rls_canary for all to fortitude_app using (true)")
    )
    owner_conn.execute(text("grant select, insert on rls_canary to fortitude_app"))
    owner_conn.execute(
        text("insert into rls_canary (user_id, note) values (:a, 'x')"), {"a": alice}
    )

    with as_role(owner_conn, "fortitude_app", user_id=bob):
        seen = owner_conn.execute(
            text("select count(*) from rls_canary where user_id = :a"), {"a": alice}
        ).scalar()

    assert seen == 1, "the cross-user query cannot see a leak, so a pass above means nothing"


def test_a_trader_cannot_change_his_own_role_status_or_contact(owner_conn: Connection) -> None:
    """Security review 26 Nov (R7), migration 0040: inside his own row the api's
    role may change his name and language only. ``role`` in particular, so a
    trader can never make himself an admin."""
    trader = make_user(owner_conn)
    for column, value in (
        ("role", "admin"),
        ("status", "revoked"),
        ("email", "someone-else@example.com"),
        ("phone_e164", "+919800000000"),
    ):
        attempt = owner_conn.begin_nested()
        try:
            with (
                as_role(owner_conn, "fortitude_app", user_id=trader),
                pytest.raises(DBAPIError, match="permission denied"),
            ):
                owner_conn.execute(
                    text(f"update users set {column} = :v where id = :i"),  # noqa: S608
                    {"v": value, "i": trader},
                )
        finally:
            attempt.rollback()
    with as_role(owner_conn, "fortitude_app", user_id=trader):
        changed = owner_conn.execute(
            text("update users set display_name = 'Ravi K', language = 'en' where id = :i"),
            {"i": trader},
        ).rowcount
    assert changed == 1
