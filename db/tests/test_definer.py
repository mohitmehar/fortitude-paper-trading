"""SECURITY DEFINER functions under PRODUCTION role grants (migration 0033).

Locally and in CI, ``db/init/00_roles.sql`` lets the migrator *inherit*
``fortitude_system``. Production grants that membership ``with inherit false``
(``infra/db/production-roles.sql``), and nothing here used to run in that shape.
So a SECURITY DEFINER function owned by the migrator worked in every test and
saw no rows in production: sign-in found nobody and sent no code. Found on the
first real deploy (16 Nov 2026).

These tests rebuild the production memberships **inside one transaction that is
rolled back** - role grants are transactional catalog changes in Postgres - so
nothing outlives the test and no schema is touched. Changing another role's
memberships needs a superuser, which is what CI hands the suite
(``TEST_DATABASE_URL``); with anything less they skip and say why.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, text

from db.tests.conftest import OWNER_ROLE, SEED_ROLE, as_role

pytestmark = pytest.mark.db

DEFINER = "fortitude_definer"
SECDEF_FUNCTIONS = {
    "app.admit_open_beta",
    "app.find_sign_in_target",
    "app.issue_invite",
    "app.open_invite",
    "app.pause_agent",
    "app.redeem_invite",
    "app.release_idle_instruments",
    "app.request_access",
}


def _seed_user(conn: Connection) -> tuple[UUID, str]:
    user_id = uuid4()
    email = f"{user_id}@fortitude.test"
    with as_role(conn, SEED_ROLE):
        conn.execute(
            text(
                "insert into users (id, email, display_name, role, status) "
                "values (:id, :email, 'Prod Grants', 'user', 'active')"
            ),
            {"id": user_id, "email": email},
        )
    return user_id, email


def _request_code(conn: Connection, email: str) -> UUID | None:
    """The api's "send me a code", in SQL: ``store_pg`` looks the user up as
    ``fortitude_app`` through the SECURITY DEFINER function, then writes the
    code as that user (``as_user``). Returns the new code's id, or ``None``
    when the lookup found nobody - which is the silent production failure."""
    with as_role(conn, "fortitude_app"):
        user_id = conn.execute(
            text("select app.find_sign_in_target(cast(:e as citext), null)"), {"e": email}
        ).scalar()
    if user_id is None:
        return None
    now = datetime.now(UTC)
    with as_role(conn, "fortitude_app", user_id):
        return conn.execute(
            text(
                "insert into sign_in_codes"
                " (user_id, channel, code_hash, expires_at, delivered_to, created_at) "
                "values (:u, 'email', :h, :exp, 'p***@fortitude.test', :now) returning id"
            ),
            {"u": user_id, "h": b"\x00" * 32, "exp": now + timedelta(minutes=10), "now": now},
        ).scalar()


def test_the_harness_really_is_in_the_production_shape(prod_grants: Connection) -> None:
    inherits = prod_grants.execute(
        text(
            "select pg_has_role(:m, 'fortitude_system', 'USAGE'),"
            " pg_has_role(:m, 'fortitude_system', 'SET')"
        ),
        {"m": OWNER_ROLE},
    ).one()
    assert tuple(inherits) == (False, True), (
        "the migrator must be SET-only on fortitude_system, as in production"
    )


def test_sign_in_makes_a_code_under_production_grants(prod_grants: Connection) -> None:
    user_id, email = _seed_user(prod_grants)

    code_id = _request_code(prod_grants, email)

    assert code_id is not None, (
        "app.find_sign_in_target found no user under the production grants, so sign-in "
        "would answer 'a code is on its way' and send nothing"
    )
    with as_role(prod_grants, SEED_ROLE):
        rows = prod_grants.execute(
            text("select count(*) from sign_in_codes where user_id = :u"), {"u": user_id}
        ).scalar()
    assert rows == 1


def test_the_old_ownership_is_what_broke_it(prod_grants: Connection) -> None:
    """Hand the lookup back to the migrator (as before 0033) and the same request
    finds nobody. This is the test that would have caught the bug."""
    _, email = _seed_user(prod_grants)
    savepoint = prod_grants.begin_nested()
    try:
        prod_grants.execute(
            text(f"alter function app.find_sign_in_target(citext, text) owner to {OWNER_ROLE}")
        )
        assert _request_code(prod_grants, email) is None
    finally:
        savepoint.rollback()


def test_every_security_definer_function_belongs_to_the_definer(prod_grants: Connection) -> None:
    rows = prod_grants.execute(
        text(
            """
            select n.nspname || '.' || p.proname, pg_get_userbyid(p.proowner), p.proconfig
              from pg_proc p join pg_namespace n on n.oid = p.pronamespace
             where p.prosecdef and n.nspname not in ('pg_catalog', 'information_schema')
            """
        )
    ).all()
    owners = {name: owner for name, owner, _ in rows}
    assert set(owners) == SECDEF_FUNCTIONS, f"SECURITY DEFINER functions changed: {sorted(owners)}"
    assert set(owners.values()) == {DEFINER}, f"not all owned by {DEFINER}: {owners}"
    for name, _, config in rows:
        assert config and any(c.startswith("search_path=") for c in config), (
            f"{name} lost its SET search_path"
        )


def test_the_definer_is_nologin_and_owns_no_relation(prod_grants: Connection) -> None:
    role = prod_grants.execute(
        text("select rolcanlogin, rolbypassrls, rolsuper from pg_roles where rolname = :r"),
        {"r": DEFINER},
    ).one()
    assert tuple(role) == (False, False, False)
    owned = prod_grants.execute(
        text("select count(*) from pg_class where relowner = cast(:r as regrole)"), {"r": DEFINER}
    ).scalar()
    assert owned == 0
