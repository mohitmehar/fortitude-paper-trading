"""R8: ``audit_events`` and ``access_log`` are append-only.

Two mechanisms, tested separately because they fail differently:

- **Revoked privileges** stop a role that tries. A role with no UPDATE on the
  table gets ``permission denied``.
- **A trigger** stops everyone else, the owner included. Privileges alone
  would leave ``fortitude_migrator`` — and anyone who gets its password — able
  to rewrite history, and an audit log that the operator can edit is not
  evidence.

TRUNCATE is covered on its own because it is neither an UPDATE nor a DELETE and
a revoke that forgets it leaves the whole table removable in one statement.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from db.tests.conftest import OWNER_ROLE, RUNTIME_ROLES, as_role, make_user

pytestmark = pytest.mark.db

APPEND_ONLY = ("audit_events", "access_log")
EVERY_ROLE = (*RUNTIME_ROLES, OWNER_ROLE)


def _seed(conn: Connection, table: str) -> None:
    user_id = make_user(conn)
    if table == "audit_events":
        conn.execute(
            text(
                "insert into audit_events (user_id, actor_kind, actor_id, action, "
                "subject_kind, subject_id, inputs, payload_hash) "
                "values (:u, 'system', 'engine', 'risk.checked', 'trade_card', "
                ":s, '{}'::jsonb, :h)"
            ),
            {"u": user_id, "s": str(user_id), "h": b"\x00" * 32},
        )
    else:
        conn.execute(
            text(
                "insert into access_log (user_id, accessor_kind, accessor_id, "
                "resource_kind, resource_id, purpose) "
                "values (:u, 'system', 'engine', 'position', :r, 'reconcile')"
            ),
            {"u": user_id, "r": str(user_id)},
        )


def _refuse(conn: Connection, statement: str) -> str:
    """Run ``statement`` expecting a refusal, and return the message.

    The savepoint is the point of this helper. A failed statement aborts the
    transaction, so without one every command after it — including the ``SET
    LOCAL ROLE`` that puts the role back — is refused with "current
    transaction is aborted" and the test fails for a reason that has nothing
    to do with what it was testing.
    """
    savepoint = conn.begin_nested()
    try:
        with pytest.raises(DBAPIError) as caught:
            conn.execute(text(statement))
        return str(caught.value)
    finally:
        savepoint.rollback()


@pytest.mark.parametrize("table", APPEND_ONLY)
@pytest.mark.parametrize("role", EVERY_ROLE)
@pytest.mark.parametrize("statement", ["update {t} set ts = now()", "delete from {t}"])
def test_update_and_delete_are_refused(
    owner_conn: Connection, table: str, role: str, statement: str
) -> None:
    _seed(owner_conn, table)

    with as_role(owner_conn, role):
        message = _refuse(owner_conn, statement.format(t=table))
    assert "append-only" in message or "permission denied" in message, message


@pytest.mark.parametrize("table", APPEND_ONLY)
@pytest.mark.parametrize("role", EVERY_ROLE)
def test_truncate_is_refused(owner_conn: Connection, table: str, role: str) -> None:
    with as_role(owner_conn, role):
        message = _refuse(owner_conn, f"truncate table {table}")
    assert "append-only" in message or "permission denied" in message, message


@pytest.mark.parametrize("table", APPEND_ONLY)
def test_inserting_still_works(owner_conn: Connection, table: str) -> None:
    """Append-only, not read-only. If this fails the audit writer cannot write
    and every other test here passes for the wrong reason."""
    # S608 off for these: `table` comes from APPEND_ONLY, a literal tuple in
    # this file, and a table name cannot be a bind parameter.
    before = owner_conn.execute(text(f"select count(*) from {table}")).scalar()  # noqa: S608
    _seed(owner_conn, table)
    after = owner_conn.execute(text(f"select count(*) from {table}")).scalar()  # noqa: S608
    assert after == (before or 0) + 1


@pytest.mark.parametrize("table", APPEND_ONLY)
def test_the_trigger_is_what_stops_the_owner(owner_conn: Connection, table: str) -> None:
    """Name the mechanism, so that a future migration which grants UPDATE back
    to a role does not quietly make this suite depend on privileges alone."""
    _seed(owner_conn, table)

    with as_role(owner_conn, OWNER_ROLE):
        message = _refuse(owner_conn, f"update {table} set ts = now()")  # noqa: S608
    assert "append-only" in message, (
        "the owner was stopped by privileges rather than the trigger; a revoke "
        "cannot be applied to the table owner, so the trigger has to be the thing"
    )


@pytest.mark.parametrize("table", APPEND_ONLY)
def test_no_role_holds_update_or_delete(owner_conn: Connection, table: str) -> None:
    held = owner_conn.execute(
        text(
            """
            select grantee, privilege_type
              from information_schema.table_privileges
             where table_schema = 'public'
               and table_name = :t
               and privilege_type in ('UPDATE', 'DELETE', 'TRUNCATE')
             order by grantee, privilege_type
            """
        ),
        {"t": table},
    ).all()
    # The owner's implicit privileges are not listed here; what matters is that
    # no grant was handed out.
    offenders = [row for row in held if row[0] != OWNER_ROLE]
    assert offenders == [], f"{table} has mutating grants: {offenders}"
