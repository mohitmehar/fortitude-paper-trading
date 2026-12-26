"""The market-data reference tables 0019 added, and the rules they carry.

D7 asks Module 1 to leave three things behind for Module 2: recorded order
books, a rupee rate, and the margin and liquidation fields on ``instruments``.
A table that merely exists is not the deliverable — the constraints are, because
each one stands in for a check some later module would otherwise have to
remember to run:

* a book's level counts cannot disagree with its arrays, so a replay can trust
  them;
* a rupee rate cannot be zero, negative, in an unknown pair or from an unknown
  source, because it multiplies into every figure the trader acts on (rule 1);
* an instrument cannot become ``listed`` without the two margin fractions a
  liquidation price is computed from (rule 11, fail closed).

Prices and sizes are stored as JSON *strings*, not JSON numbers. A JSON number
is a float, and a float in the book is a float in the fill price.

**Everything here writes as ``fortitude_system``.** These are reference tables:
the engine and the worker write them, and nobody else can. The owner cannot
either — FORCE ROW LEVEL SECURITY applies to the table owner and no policy
names the migrator — which is why even a test that only needs a row to exist
has to say whose job writing it is.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from db.tests import factories
from db.tests.conftest import SEED_ROLE, as_role, make_user

pytestmark = pytest.mark.db


def refused(conn: Connection, statement: str, **params: object) -> str:
    """Run ``statement`` as the engine, require it to fail, return the error.

    The savepoint is the point of this helper, exactly as in
    ``test_append_only.py``: a failed statement aborts the transaction, and
    every command after it is refused until something rolls back — including
    the next assertion in the same test. Without this, a test with two expected
    violations passes for the wrong reason and a test with one poisons the
    connection on its way out.
    """
    savepoint = conn.begin_nested()
    try:
        with as_role(conn, SEED_ROLE):
            conn.execute(text(statement), params)
    except DBAPIError as error:
        return str(error)
    else:
        pytest.fail(f"the database accepted it:\n{statement}")
    finally:
        savepoint.rollback()


@pytest.fixture
def seeded(owner_conn: Connection) -> Iterator[factories.Fixtures]:
    """``Fixtures`` bound to a real user, inside the seeding role.

    The reference-data builders need no user, but ``Fixtures`` is built around
    one. Yielding from inside ``as_role`` means a caller can use the builders
    directly without each test repeating whose job the write is.
    """
    user_id = make_user(owner_conn)
    with as_role(owner_conn, SEED_ROLE):
        yield factories.Fixtures(owner_conn, user_id)


# Every column `instruments` needs before the 0019 additions, so that the tests
# below differ only in the thing each one is about.
_INSTRUMENT_BASE_COLUMNS = (
    "env, symbol, product_id, display_name, contract_value, quoting_asset, "
    "settling_asset, tick_size, max_leverage_venue, market_hours_profile, listed"
)
_INSTRUMENT_BASE_VALUES = (
    "'live', :symbol, :product_id, 'Fixture', 1, 'USD', 'USD', 0.1, 20, 'always', :listed"
)


def instrument_insert(*, initial: bool = False, maintenance: bool = False) -> str:
    """An ``insert into instruments``, optionally naming the margin columns."""
    columns, values = _INSTRUMENT_BASE_COLUMNS, _INSTRUMENT_BASE_VALUES
    if initial:
        columns += ", initial_margin_fraction"
        values += ", :initial"
    if maintenance:
        columns += ", maintenance_margin_fraction"
        values += ", :maintenance"
    return f"insert into instruments ({columns}) values ({values})"  # noqa: S608


# ---------------------------------------------------------------------------
# orderbook_snapshots
# ---------------------------------------------------------------------------


def test_a_recorded_book_round_trips(owner_conn: Connection, seeded: factories.Fixtures) -> None:
    """D7, and spec 01's acceptance test 6: snapshots read back in order."""
    seeded.orderbook_snapshot()

    rows = owner_conn.execute(
        text(
            """
            select bid_levels, ask_levels, bids -> 0 ->> 0
              from orderbook_snapshots order by ts
            """
        )
    ).all()

    assert rows, "the snapshot did not land"
    bid_levels, ask_levels, best_bid = rows[0]
    assert (bid_levels, ask_levels) == (2, 2)
    # If this ever reads back unquoted, the book has become binary floating
    # point and so has every fill price derived from it.
    assert best_bid == "100.4"


def test_several_snapshots_read_back_in_timestamp_order(
    owner_conn: Connection, seeded: factories.Fixtures
) -> None:
    """Module 2 replays an hour of book. Order is the whole contract."""
    instrument_id = seeded.instrument()
    for offset in (120, 30, 90, 60):
        owner_conn.execute(
            text(
                """
                insert into orderbook_snapshots
                  (instrument_id, ts, bids, asks, bid_levels, ask_levels, venue_sequence)
                values
                  (:id, timestamptz '2026-01-01 00:00:00+00' + make_interval(secs => :o),
                   '[["1","1"]]', '[["2","1"]]', 1, 1, :o)
                """
            ),
            {"id": instrument_id, "o": offset},
        )

    sequences = owner_conn.execute(
        text(
            "select venue_sequence from orderbook_snapshots where instrument_id = :id order by ts"
        ),
        {"id": instrument_id},
    ).scalars()
    assert list(sequences) == [30, 60, 90, 120]


def test_a_books_level_count_must_match_its_array(seeded: factories.Fixtures) -> None:
    """Otherwise ``bid_levels`` is decoration that a replay nonetheless trusts.

    A thin book at 03:00 genuinely may not have 20 levels on both sides. The
    counts exist so a replay knows when it has run out of book rather than
    inferring an empty one — which only works if they cannot disagree with the
    arrays they describe.
    """
    error = refused(
        seeded.conn,
        """
        insert into orderbook_snapshots
          (instrument_id, ts, bids, asks, bid_levels, ask_levels)
        values (:id, now(), '[["1","1"]]', '[["2","1"]]', 20, 20)
        """,
        id=seeded.instrument(),
    )
    assert "levels_match_the_arrays" in error


def test_a_book_side_must_be_an_array(seeded: factories.Fixtures) -> None:
    """jsonb would otherwise happily accept an object or a bare string."""
    error = refused(
        seeded.conn,
        """
        insert into orderbook_snapshots
          (instrument_id, ts, bids, asks, bid_levels, ask_levels)
        values (:id, now(), '{"price": "1"}', '[]', 0, 0)
        """,
        id=seeded.instrument(),
    )
    assert "sides_are_arrays" in error


# ---------------------------------------------------------------------------
# fx_rates
# ---------------------------------------------------------------------------


def test_an_fx_rate_round_trips_at_full_precision(
    owner_conn: Connection, seeded: factories.Fixtures
) -> None:
    """Rule 1: every figure the trader acts on reaches rupees through this rate."""
    ts = seeded.fx_rate()

    # Scoped to the row this test seeded, not "the latest". The application now
    # writes real rates into this database, so the newest USDINR row belongs to
    # the ingest and answering with it would prove nothing about precision.
    row = owner_conn.execute(
        text("select rate, source from fx_rates where pair = 'USDINR' and ts = :ts"),
        {"ts": ts},
    ).first()

    assert row is not None
    rate, source = row
    assert str(rate) == "88.250000000000000000", f"rate lost precision: {rate}"
    assert source == "reference_daily"


@pytest.mark.parametrize("bad", ["0", "-88.25"])
def test_a_zero_or_negative_rate_is_refused(seeded: factories.Fixtures, bad: str) -> None:
    """A zero rate makes every "most you can lose" figure zero rupees, which is
    the one wrong answer a trader has no reason to question."""
    refused(
        seeded.conn,
        "insert into fx_rates (pair, ts, rate, source) "
        "values ('USDINR', now(), :rate, 'venue_public')",
        rate=bad,
    )


def test_an_unknown_currency_pair_is_refused(seeded: factories.Fixtures) -> None:
    """A free-text pair column would make a typo a silently unused rate."""
    refused(
        seeded.conn,
        "insert into fx_rates (pair, ts, rate, source) "
        "values ('USDJPY', now(), 150, 'venue_public')",
    )


def test_an_unknown_rate_source_is_refused(seeded: factories.Fixtures) -> None:
    """D7 leaves the choice of source open, so which one a figure came from is
    recorded per row. A value outside the two it allows means the adapter is
    writing something nobody has reasoned about."""
    refused(
        seeded.conn,
        "insert into fx_rates (pair, ts, rate, source) "
        "values ('USDINR', now(), 88.25, 'some_blog')",
    )


# ---------------------------------------------------------------------------
# The margin and liquidation fields
# ---------------------------------------------------------------------------


def test_a_listed_instrument_must_know_its_margin(seeded: factories.Fixtures) -> None:
    """Rule 11, fail closed, as a constraint rather than a hope.

    ``listed`` is what the risk engine checks before it allows an entry, and
    Module 2 computes the liquidation price from the two margin fractions. So an
    instrument cannot become tradeable while they are unknown — otherwise the
    first card on it would show a liquidation price derived from a null.
    """
    error = refused(
        seeded.conn,
        instrument_insert(),
        symbol="NOMARGIN",
        product_id=999_001,
        listed=True,
    )
    assert "listed_needs_margin_fields" in error


def test_half_the_margin_fields_is_still_not_enough(seeded: factories.Fixtures) -> None:
    """A liquidation price needs both fractions, so either one alone fails."""
    error = refused(
        seeded.conn,
        instrument_insert(initial=True),
        symbol="HALFMARGIN",
        product_id=999_004,
        listed=True,
        initial="0.02",
    )
    assert "listed_needs_margin_fields" in error


def test_an_unlisted_instrument_may_still_be_missing_its_margin(
    seeded: factories.Fixtures,
) -> None:
    """The product sync inserts first and lists afterwards, so the gap is legal.

    This is why the five columns are nullable rather than NOT NULL with a
    default: a default would be a made-up margin, and an unlisted instrument
    with no margin yet is the honest intermediate state.
    """
    seeded.conn.execute(
        text(instrument_insert()),
        {"symbol": "PENDING", "product_id": 999_002, "listed": False},
    )


def test_a_listed_instrument_with_both_fractions_is_accepted(
    seeded: factories.Fixtures,
) -> None:
    """The constraint has to permit the normal case, or the sync can never list."""
    seeded.conn.execute(
        text(instrument_insert(initial=True, maintenance=True)),
        {
            "symbol": "GOODMARGIN",
            "product_id": 999_005,
            "listed": True,
            "initial": "0.02",
            "maintenance": "0.01",
        },
    )


def test_maintenance_margin_cannot_exceed_initial_margin(
    seeded: factories.Fixtures,
) -> None:
    """It would mean a position is liquidatable the instant it opens.

    No venue publishes that, so a sync that produces it has misread the payload
    — and the database should say so rather than let Module 2 compute a
    liquidation price above the entry.
    """
    error = refused(
        seeded.conn,
        instrument_insert(initial=True, maintenance=True),
        symbol="BADMARGIN",
        product_id=999_003,
        listed=True,
        initial="0.01",
        maintenance="0.02",
    )
    assert "maintenance_margin_below_initial" in error


def test_equal_margin_fractions_are_allowed(seeded: factories.Fixtures) -> None:
    """The constraint is <=, not <. A venue may set them equal."""
    seeded.conn.execute(
        text(instrument_insert(initial=True, maintenance=True)),
        {
            "symbol": "EQUALMARGIN",
            "product_id": 999_006,
            "listed": True,
            "initial": "0.02",
            "maintenance": "0.02",
        },
    )


def test_a_margin_fraction_above_one_is_refused(seeded: factories.Fixtures) -> None:
    """These are fractions of notional. Above 1 means the venue field was read
    as a percentage, which would make every margin figure 100x too large."""
    refused(
        seeded.conn,
        instrument_insert(initial=True, maintenance=True),
        symbol="PERCENTMARGIN",
        product_id=999_007,
        listed=True,
        initial="2",
        maintenance="1",
    )
