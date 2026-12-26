"""The schema rules the product depends on, asserted against the catalogue.

This file replaces ``services/engine/tests/test_migrations.py``, which F1
inherited and which read the migration SQL as *text* — grepping for
``numeric``, for a trigger name, for the word ``funding``. Two problems with
that, now that the migrations are Alembic revisions:

* It described the Kisa model. Most of what it asserted (fee cards, funding
  treatment, ``contracts``) is in ``archive`` and is no longer a guarantee the
  product makes.
* Reading SQL text is easy to fool. A column inside a commented-out block
  counts; a column added by an ``ALTER`` in a later revision does not; a type
  spelled ``double precision`` in one file and ``float8`` in another needs two
  patterns.

Asking ``pg_catalog`` what the schema actually is cannot be fooled by any of
that, and it sees the result of every revision together — which is the thing
that has to be right.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Connection, text

pytestmark = pytest.mark.db


def test_no_column_anywhere_uses_a_floating_point_type(owner_conn: Connection) -> None:
    """R10. Binary floating point cannot hold 0.1, and a ledger that drifts
    cannot be reconciled against a venue statement."""
    offenders = owner_conn.execute(
        text(
            """
            select c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
              from pg_attribute a
              join pg_class c on c.oid = a.attrelid
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public'
               and c.relkind in ('r', 'p', 'v')
               and a.attnum > 0
               and not a.attisdropped
               and a.atttypid in ('real'::regtype, 'double precision'::regtype)
             order by c.relname, a.attname
            """
        )
    ).all()
    assert offenders == [], f"floating-point columns: {offenders}"


def test_every_paise_column_is_a_bigint(owner_conn: Connection) -> None:
    """R10. Rupees are integer paise. A ``numeric`` would also be exact, but
    the naming convention is what the Python side keys on: ``*_paise`` round
    trips through ``Paise = NewType('Paise', int)``."""
    wrong = owner_conn.execute(
        text(
            """
            select c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
              from pg_attribute a
              join pg_class c on c.oid = a.attrelid
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public'
               and c.relkind in ('r', 'p')
               and a.attnum > 0
               and not a.attisdropped
               and a.attname like '%\\_paise'
               and a.atttypid <> 'bigint'::regtype
             order by c.relname, a.attname
            """
        )
    ).all()
    assert wrong == [], f"*_paise columns that are not bigint: {wrong}"


def test_there_are_paise_columns_to_check(owner_conn: Connection) -> None:
    """A guard on the guard above, which passes trivially on an empty set."""
    count = owner_conn.execute(
        text(
            """
            select count(*)
              from pg_attribute a
              join pg_class c on c.oid = a.attrelid
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public' and a.attname like '%\\_paise'
            """
        )
    ).scalar()
    assert count and count >= 10, f"expected the rupee columns, found {count}"


def test_prices_and_sizes_are_exact_decimal(owner_conn: Connection) -> None:
    """R10. USD prices and contract maths are ``numeric(38, 18)``."""
    columns = {
        ("orders", "limit_price"),
        ("orders", "stop_price"),
        ("orders", "leverage"),
        ("fills", "price"),
        ("positions", "avg_entry"),
        ("instruments", "tick_size"),
        ("instruments", "contract_value"),
        ("candles", "close"),
        ("prices_latest", "mark"),
        ("funding_rates", "rate"),
    }
    rows = owner_conn.execute(
        text(
            """
            select c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
              from pg_attribute a
              join pg_class c on c.oid = a.attrelid
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public' and a.attnum > 0 and not a.attisdropped
            """
        )
    ).all()
    found = {(table, column): kind for table, column, kind in rows}

    for key in sorted(columns):
        assert key in found, f"{key[0]}.{key[1]} is missing"
        assert found[key] == "numeric(38,18)", f"{key[0]}.{key[1]} is {found[key]}"


def test_leverage_cannot_exceed_five(owner_conn: Connection) -> None:
    """Rule 2, and must-pass test 1's other half. A CHECK, so no code path can
    write a sixth — not a bug in the risk engine, not a bad migration, not a
    psql prompt.

    This used to check `orders` and `paper_orders`. 0016 collapsed the second
    into the first, and the point of that collapse was that the ceiling now
    lives in exactly one place instead of two that could drift.
    """
    checks = owner_conn.execute(
        text(
            """
            select pg_get_constraintdef(con.oid)
              from pg_constraint con
              join pg_class c on c.oid = con.conrelid
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public' and c.relname = 'orders' and con.contype = 'c'
            """
        )
    ).scalars()
    definitions = " ".join(checks)
    assert "leverage <= 5" in definitions.replace("(", "").replace(")", ""), (
        f"orders has no leverage ceiling: {definitions}"
    )

    limits = owner_conn.execute(
        text(
            """
            select pg_get_constraintdef(con.oid)
              from pg_constraint con
              join pg_class c on c.oid = con.conrelid
             where c.relname = 'risk_limits' and con.contype = 'c'
            """
        )
    ).scalars()
    assert "max_leverage <= 5" in " ".join(limits).replace("(", "").replace(")", "")


def test_a_stop_order_triggers_on_mark_price(owner_conn: Connection) -> None:
    """R6. Delta can trigger on last price, which a thin book can wick through
    and stop him out at a price that never really traded."""
    checks = owner_conn.execute(
        text(
            """
            select pg_get_constraintdef(con.oid)
              from pg_constraint con
              join pg_class c on c.oid = con.conrelid
             where c.relname = 'orders' and con.contype = 'c'
            """
        )
    ).scalars()
    definitions = " ".join(checks)
    assert "mark_price" in definitions, f"no mark-price rule on orders: {definitions}"


def test_risk_limits_can_only_be_tightened(owner_conn: Connection) -> None:
    """K2. Every ceiling sits at its default, so an UPDATE can make a limit
    stricter and never looser."""
    definitions = (
        " ".join(
            owner_conn.execute(
                text(
                    """
                select pg_get_constraintdef(con.oid)
                  from pg_constraint con
                  join pg_class c on c.oid = con.conrelid
                 where c.relname = 'risk_limits' and con.contype = 'c'
                """
                )
            ).scalars()
        )
        .replace("(", "")
        .replace(")", "")
    )

    for rule in (
        "per_trade_loss_bps <= 200",
        "daily_loss_bps <= 500",
        "total_loss_bps <= 1500",
        "account_daily_loss_bps <= 800",
        "max_open_positions <= 3",
        "max_trades_per_day <= 5",
        "cooldown_after_stop_min >= 30",
        "max_stopouts_per_day <= 2",
    ):
        assert rule in definitions, f"missing: {rule}"


def test_one_owner_per_instrument_is_a_primary_key(owner_conn: Connection) -> None:
    """Risk check R1, held by the database rather than by the engine
    remembering to ask: a manual trade and a strategy run cannot both own the
    same instrument, so neither can cancel a stop the other placed."""
    definition = owner_conn.execute(
        text(
            """
            select pg_get_constraintdef(con.oid)
              from pg_constraint con
              join pg_class c on c.oid = con.conrelid
             where c.relname = 'instrument_owners' and con.contype = 'p'
            """
        )
    ).scalar()
    assert definition is not None
    for column in ("user_id", "env", "instrument_id"):
        assert column in definition, f"{column} is not in the key: {definition}"


def test_a_strategy_version_is_immutable(owner_conn: Connection) -> None:
    """P3. Editing a spec in place would silently change what a past backtest
    claims to have run."""
    triggers = owner_conn.execute(
        text(
            """
            select tgname
              from pg_trigger t
              join pg_class c on c.oid = t.tgrelid
             where c.relname = 'strategy_versions' and not t.tgisinternal
            """
        )
    ).scalars()
    assert "strategy_versions_immutable" in set(triggers)


def test_a_client_order_id_is_unique(owner_conn: Connection) -> None:
    """R12. Dedupe before every send only works if the id is one row."""
    for table in ("orders", "order_send_ledger"):
        indexes = owner_conn.execute(
            text(
                """
                select indexdef from pg_indexes
                 where schemaname = 'public' and tablename = :t
                """
            ),
            {"t": table},
        ).scalars()
        unique = [d for d in indexes if "UNIQUE" in d and "client_order_id" in d]
        assert unique, f"{table}.client_order_id is not unique"


def test_the_equity_era_names_are_gone_from_public(owner_conn: Connection) -> None:
    """Fortitude trades perps on one venue. A table named for the Indian
    equity model, or for another exchange or Mocha, means something was recreated
    rather than archived."""
    names = set(
        owner_conn.execute(
            text(
                """
                select c.relname
                  from pg_class c join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'public' and c.relkind in ('r', 'p', 'v')
                """
            )
        ).scalars()
    )
    for gone in ("contracts", "candles_1d", "candles_1m", "paper_runs", "signals", "watchlists"):
        assert gone not in names, f"{gone} is back in public"


def _public_relations(owner_conn: Connection) -> set[str]:
    return set(
        owner_conn.execute(
            text(
                """
                select c.relname
                  from pg_class c join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'public' and c.relkind in ('r', 'p', 'v')
                """
            )
        ).scalars()
    )


def test_the_pivot_left_no_key_custody_in_public(owner_conn: Connection) -> None:
    """0015. Paper trading holds no key, so the tables about holding one are gone.

    A table back in `public` under one of these names means something was
    recreated rather than archived — which for `venue_connections` would mean a
    ciphertext column in a product that has nothing to encrypt.
    """
    names = _public_relations(owner_conn)
    for gone in ("venue_connections", "whatsapp_links"):
        assert gone not in names, f"{gone} is back in public"

    for column in ("venue_connection_id",):
        rows = owner_conn.execute(
            text(
                """
                select c.relname
                  from pg_attribute a
                  join pg_class c on c.oid = a.attrelid
                  join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'public' and a.attname = :col
                   and a.attnum > 0 and not a.attisdropped
                """
            ),
            {"col": column},
        ).scalars()
        assert not list(rows), f"{column} still hangs off {list(rows)}"


def test_there_is_one_order_table_carrying_env_and_run_id(owner_conn: Connection) -> None:
    """0016, and OPEN-QUESTIONS Q4.

    Two tables of the same shape mean two code paths through the risk engine,
    which is what rule 5 exists to prevent. So: the paper mirror is gone from
    `public`, and the three surviving tables carry what it added.
    """
    names = _public_relations(owner_conn)
    for gone in ("paper_orders", "paper_fills", "paper_positions"):
        assert gone not in names, f"{gone} is back in public; the collapse was undone"

    columns = {
        (table, column)
        for table, column in owner_conn.execute(
            text(
                """
                select c.relname, a.attname
                  from pg_attribute a
                  join pg_class c on c.oid = a.attrelid
                  join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'public' and a.attnum > 0 and not a.attisdropped
                   and c.relname in ('orders', 'fills', 'positions')
                """
            )
        ).all()
    }
    for table in ("orders", "fills", "positions"):
        assert (table, "env") in columns, f"{table} has no env column"
        assert (table, "run_id") in columns, f"{table} has no run_id column"


def test_run_id_is_nullable_because_a_manual_ticket_has_no_run(
    owner_conn: Connection,
) -> None:
    """The one thing that could not be copied across from `paper_orders`.

    There it was simply a column on a table where every row belonged to a
    strategy run. Here a manual ticket belongs to none, so a `not null` would
    make the common case unrepresentable.
    """
    nullable = owner_conn.execute(
        text(
            """
            select c.relname, a.attnotnull
              from pg_attribute a
              join pg_class c on c.oid = a.attrelid
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public' and a.attname = 'run_id'
               and a.attnum > 0 and not a.attisdropped
               and c.relname in ('orders', 'fills', 'positions')
            """
        )
    ).all()
    assert len(nullable) == 3, f"expected three run_id columns, found {nullable}"
    for table, notnull in nullable:
        assert not notnull, f"{table}.run_id is NOT NULL; a manual ticket has no run"


@pytest.mark.parametrize("table", ["orders", "positions"])
def test_margin_mode_defaults_to_isolated_and_accepts_only_two_values(
    owner_conn: Connection, table: str
) -> None:
    """0029: existing rows read as isolated, and nothing else can be written."""
    default, nullable = owner_conn.execute(
        text(
            "select column_default, is_nullable from information_schema.columns "
            "where table_schema = 'public' and table_name = :t and column_name = 'margin_mode'"
        ),
        {"t": table},
    ).one()
    assert "isolated" in default and nullable == "NO"
    check = owner_conn.execute(
        text(
            "select pg_get_constraintdef(c.oid) from pg_constraint c "
            "join pg_class r on r.oid = c.conrelid "
            "where r.relname = :t and c.conname = :n"
        ),
        {"t": table, "n": f"{table}_margin_mode_valid"},
    ).scalar_one()
    assert "isolated" in check and "cross" in check


@pytest.mark.parametrize("table", ["orders", "positions"])
def test_the_margin_mode_columns_did_not_loosen_row_level_security(
    owner_conn: Connection, table: str
) -> None:
    enabled, forced = owner_conn.execute(
        text("select relrowsecurity, relforcerowsecurity from pg_class where relname = :t"),
        {"t": table},
    ).one()
    assert enabled and forced
