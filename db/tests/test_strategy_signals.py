"""0042: one signal per candle, no entry without a stop, and markets given back."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from db.tests import factories
from db.tests.conftest import SEED_ROLE, as_role, make_user

pytestmark = pytest.mark.db


def _signal(conn: Connection, user_id: UUID) -> dict[str, Any]:
    with as_role(conn, SEED_ROLE):
        factories.insert_row(conn, "strategy_signals", user_id=user_id)
        row = conn.execute(
            text("select * from strategy_signals where user_id = :u"), {"u": user_id}
        ).one()
    return dict(row._mapping)


def _copy(conn: Connection, row: Mapping[str, Any], **changes: Any) -> None:
    values = {
        k: row[k]
        for k in (
            "user_id",
            "run_id",
            "instrument_id",
            "case_id",
            "case_label",
            "kind",
            "side",
            "stop_pct",
            "bar_ts",
            "decided_at",
        )
    } | changes
    names = ", ".join(values)
    params = ", ".join(f":{k}" for k in values)
    with as_role(conn, SEED_ROLE):
        conn.execute(
            text(f"insert into strategy_signals ({names}) values ({params})"),  # noqa: S608
            values,
        )


def test_the_same_candle_cannot_signal_twice(owner_conn: Connection) -> None:
    row = _signal(owner_conn, make_user(owner_conn))
    with pytest.raises(IntegrityError, match="strategy_signals_once"):
        _copy(owner_conn, row)


def test_an_entry_needs_a_stop(owner_conn: Connection) -> None:
    row = _signal(owner_conn, make_user(owner_conn))
    with pytest.raises(IntegrityError, match="entry_has_a_stop"):
        _copy(owner_conn, row, case_id="other", stop_pct=None)


def test_the_trader_cannot_write_a_signal(owner_conn: Connection) -> None:
    user_id = make_user(owner_conn)
    _signal(owner_conn, user_id)
    with (
        pytest.raises(DBAPIError, match="permission denied"),
        as_role(owner_conn, "fortitude_app", user_id),
    ):
        owner_conn.execute(text("update strategy_signals set status = 'placed'"))


def _claim(conn: Connection, user_id: UUID) -> UUID:
    with as_role(conn, SEED_ROLE):
        factories.insert_row(conn, "instrument_owners", user_id=user_id)
        found = conn.execute(
            text("select instrument_id from instrument_owners where user_id = :u"), {"u": user_id}
        ).scalar_one()
    return UUID(str(found))


def _release(conn: Connection, user_id: UUID) -> int:
    with as_role(conn, "fortitude_system"):
        return int(
            conn.execute(
                text("select app.release_idle_instruments(:u, 'paper')"), {"u": user_id}
            ).scalar_one()
        )


def test_an_idle_market_is_given_back(prod_grants: Connection) -> None:
    user_id, other = make_user(prod_grants), make_user(prod_grants)
    _claim(prod_grants, user_id)
    _claim(prod_grants, other)
    assert _release(prod_grants, user_id) == 1
    with as_role(prod_grants, SEED_ROLE):
        left = prod_grants.execute(
            text("select count(*) from instrument_owners where user_id = :u"), {"u": other}
        ).scalar_one()
    assert left == 1, "releasing one trader's markets touched another's"


def test_a_market_with_an_open_position_is_kept(prod_grants: Connection) -> None:
    user_id = make_user(prod_grants)
    instrument_id = _claim(prod_grants, user_id)
    with as_role(prod_grants, SEED_ROLE):
        prod_grants.execute(
            text(
                "insert into positions (user_id, instrument_id, env, owner_kind, size_contracts,"
                " avg_entry, opened_at)"
                " values (:u, :i, 'paper', 'manual', 1, 100, now())"
            ),
            {"u": user_id, "i": instrument_id},
        )
    assert _release(prod_grants, user_id) == 0


def test_the_trader_cannot_release(owner_conn: Connection) -> None:
    user_id = make_user(owner_conn)
    with (
        pytest.raises(DBAPIError, match="permission denied"),
        as_role(owner_conn, "fortitude_app", user_id),
    ):
        owner_conn.execute(text("select app.release_idle_instruments(:u, 'paper')"), {"u": user_id})
