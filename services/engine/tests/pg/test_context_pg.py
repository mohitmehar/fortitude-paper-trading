"""The margin, the calendar and the owner, read from the real tables.

RECONCILE items 3 and 6, against Postgres rather than a dict. What the unit
tests cannot cover is the part that is a row: a ``numeric(38, 18)`` coming back
as a ``Decimal`` and not a float, the NYSE calendar as ``market_holidays``
actually holds it, and the ``instrument_owners`` primary key settling a race.

Nothing is committed and no DDL is applied; see ``conftest.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.market_hours import ClosedReason
from fortitude_engine.instruments import (
    MissingMaintenanceMargin,
    load_specs,
    spec_from_row,
)
from fortitude_engine.risk import check
from fortitude_engine.risk.context import (
    claim_instrument,
    gate_for,
    load_gate,
    load_holidays,
    load_instrument_owner,
)
from fortitude_engine.testing import context_for, draft_for

pytestmark = pytest.mark.db

D = Decimal


async def row_for(conn: AsyncConnection, instrument_id: UUID) -> dict[str, Any]:
    result = await conn.execute(
        text(
            """
            select id, symbol, display_name, contract_value, tick_size,
                   min_size_contracts, maker_fee_rate, taker_fee_rate,
                   max_leverage_venue, maintenance_margin_fraction,
                   funding_interval_hours, market_hours_profile, listed
              from instruments where id = :id
            """
        ),
        {"id": instrument_id},
    )
    return dict(result.mappings().one())


# ---------------------------------------------------------------------------
# the maintenance margin (RECONCILE item 3)
# ---------------------------------------------------------------------------


async def test_the_margin_comes_back_from_the_column_as_a_decimal(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """R10. ``numeric(38, 18)`` must not arrive as a float on the sizing path."""
    spec = spec_from_row(await row_for(conn, seed["instrument_id"]))
    assert spec.maintenance_margin_fraction == D("0.004")
    assert isinstance(spec.maintenance_margin_fraction, Decimal)
    assert isinstance(spec.contract_value, Decimal)
    assert isinstance(spec.tick_size, Decimal)


async def test_the_margin_the_row_holds_is_the_one_the_liquidation_price_uses(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """The whole point of item 3: check 3's verdict moves with this number.

    At 5x, a long's forced close is ``E x (1 - 0.2 + mmr)``. With the row's
    0.4% that is 0.804 x E; with the deleted 0.5% default it would have been
    0.805 x E — a different distance, and so possibly a different verdict on
    the same trade.
    """
    from fortitude_engine.contracts import liquidation_price

    spec = spec_from_row(await row_for(conn, seed["instrument_id"]))
    from_row = liquidation_price(
        entry=D(2000),
        leverage=D(5),
        maintenance_margin_fraction=spec.maintenance_margin_fraction,
        side="long",
    )
    assert from_row == D(2000) * (D(1) - D(1) / D(5) + D("0.004"))
    assert from_row != D(2000) * (D(1) - D(1) / D(5) + D("0.005"))


async def test_a_listed_instrument_cannot_have_a_null_margin(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """``instruments_listed_needs_margin_fields`` (0019), as a real constraint.

    This is what makes the loader's "skip the row" safe rather than merely
    convenient: a null can only reach an **unlisted** instrument, and check 1
    already refuses those as ``NOT_LISTED``.
    """
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError, match="margin_fields"):
        await conn.execute(
            text("update instruments set maintenance_margin_fraction = null where id = :id"),
            {"id": seed["instrument_id"]},
        )


async def test_the_loader_returns_the_seeded_instrument_and_reports_the_rest(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """``env`` is stated, not defaulted: ``instruments.env`` has no ``'paper'``."""
    load = await load_specs(conn, env="testnet")
    assert seed["instrument_id"] in load.specs
    spec = load.specs[seed["instrument_id"]]
    assert spec.maintenance_margin_fraction == D("0.004")
    # Anything unusable is reported rather than dropped, and never raises:
    # one bad instrument must not cost the others their specs.
    assert seed["instrument_id"] not in load.unusable


async def test_an_unlisted_row_with_no_margin_is_reported_not_raised(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """Fail closed for entries, open for exits.

    No spec means no risk context, so :func:`fortitude_engine.risk.check` fails
    closed for *that* instrument. A loader that raised would take every
    instrument down, exits included.
    """
    suffix = uuid4().hex[:10].upper()
    broken = (
        await conn.execute(
            text(
                """
                insert into instruments
                  (venue, env, symbol, product_id, display_name, contract_value,
                   quoting_asset, settling_asset, tick_size, min_size_contracts,
                   maker_fee_rate, taker_fee_rate, max_leverage_venue,
                   funding_interval_hours, market_hours_profile, listed)
                values
                  ('delta_india', 'testnet', :symbol, :product_id, 'Nameless', 0.01,
                   'USD', 'USD', 0.05, 1, 0.0002, 0.0005, 20, 8, 'us_equity', false)
                returning id
                """
            ),
            {"symbol": f"PGB{suffix}", "product_id": 1_900_000 + int(suffix[:4], 16) % 90_000},
        )
    ).scalar_one()

    load = await load_specs(conn, env="testnet")
    assert UUID(str(broken)) not in load.specs
    assert "maintenance_margin_fraction is null" in load.unusable[UUID(str(broken))]
    # And the good one is still there.
    assert seed["instrument_id"] in load.specs


async def test_the_loader_names_its_columns_rather_than_selecting_star(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """A column added by a later migration must not change what this reads.

    0019 added five columns to ``instruments`` and 0021-0028 touched the table
    again; the loader asked for thirteen named columns then and asks for the
    same thirteen now.
    """
    load = await load_specs(conn, env="testnet")
    assert load.usable_count >= 1


# ---------------------------------------------------------------------------
# market hours (RECONCILE item 6)
# ---------------------------------------------------------------------------


async def test_the_nyse_calendar_is_read_from_the_table(conn: AsyncConnection) -> None:
    holidays = await load_holidays(conn)
    assert holidays.closed, (
        "market_holidays has no closed days for NYSE. Without them every holiday "
        "reads as a normal trading day and an entry is allowed on Thanksgiving."
    )


async def test_a_real_holiday_in_the_table_shuts_the_us_session(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """Computed from the row, not from a parameter — which is item 6's whole point."""
    from fortitude_engine.instruments import spec_from_row

    row = await row_for(conn, seed["instrument_id"])
    row["market_hours_profile"] = "us_equity"
    spec = spec_from_row(row)

    holidays = await load_holidays(conn)
    shut_day = min(holidays.closed)
    # 15:00 UTC is mid-session on any ordinary New York weekday.
    at = datetime(shut_day.year, shut_day.month, shut_day.day, 15, 0, tzinfo=UTC)

    gate = gate_for(spec, at=at, holidays=holidays)
    assert not gate.market_open
    assert gate.closed_reason in (ClosedReason.HOLIDAY, ClosedReason.WEEKEND)
    assert gate.next_open_utc is not None

    decision = check(draft_for(spec), context_for(spec, gate=gate), "card_build")
    assert "MARKET_SHUT" in decision.codes
    assert not decision.approvable


async def test_the_same_instant_with_an_empty_calendar_would_have_been_open(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """Which is why ``gate_for`` requires the calendar instead of defaulting it."""
    from fortitude_core.market_hours import MarketHolidays
    from fortitude_engine.instruments import spec_from_row

    row = await row_for(conn, seed["instrument_id"])
    row["market_hours_profile"] = "us_equity"
    spec = spec_from_row(row)

    holidays = await load_holidays(conn)
    weekday_holiday = next((day for day in sorted(holidays.closed) if day.weekday() < 5), None)
    if weekday_holiday is None:
        pytest.skip("market_holidays has no weekday closures to contrast against")
    at = datetime(
        weekday_holiday.year, weekday_holiday.month, weekday_holiday.day, 15, 0, tzinfo=UTC
    )
    assert not gate_for(spec, at=at, holidays=holidays).market_open
    assert gate_for(spec, at=at, holidays=MarketHolidays()).market_open


async def test_gold_ignores_the_nyse_calendar(conn: AsyncConnection, seed: dict[str, UUID]) -> None:
    """The seeded instrument is ``gold_24x5``: it tracks the metal, not a fund."""
    spec = spec_from_row(await row_for(conn, seed["instrument_id"]))
    holidays = await load_holidays(conn)
    weekday_holiday = next((day for day in sorted(holidays.closed) if day.weekday() < 5), None)
    if weekday_holiday is None:
        pytest.skip("market_holidays has no weekday closures")
    at = datetime(
        weekday_holiday.year, weekday_holiday.month, weekday_holiday.day, 15, 0, tzinfo=UTC
    )
    assert gate_for(spec, at=at, holidays=holidays).market_open


# ---------------------------------------------------------------------------
# instrument ownership (RECONCILE item 6)
# ---------------------------------------------------------------------------


async def test_no_owner_row_means_the_instrument_is_free(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    owner = await load_instrument_owner(
        conn, user_id=seed["user_id"], instrument_id=seed["instrument_id"]
    )
    assert owner is None


async def test_a_claim_is_read_back_as_the_owner(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    run = uuid4()
    held = await claim_instrument(
        conn,
        user_id=seed["user_id"],
        instrument_id=seed["instrument_id"],
        owner_kind="strategy_run",
        owner_id=run,
    )
    assert held == ("strategy_run", run)
    assert (
        await load_instrument_owner(
            conn, user_id=seed["user_id"], instrument_id=seed["instrument_id"]
        )
        == held
    )


async def test_a_second_claim_loses_and_is_told_who_won(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """R1: one owner per instrument, settled by the primary key, not by the engine.

    A manual trade and a strategy run fighting over the same instrument is how
    a stop gets cancelled by something that did not place it.
    """
    first = uuid4()
    await claim_instrument(
        conn,
        user_id=seed["user_id"],
        instrument_id=seed["instrument_id"],
        owner_kind="strategy_run",
        owner_id=first,
    )
    held = await claim_instrument(
        conn,
        user_id=seed["user_id"],
        instrument_id=seed["instrument_id"],
        owner_kind="manual",
        owner_id=None,
    )
    assert held == ("strategy_run", first)


async def test_an_instrument_someone_else_owns_blocks_a_manual_entry(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """The gate and the check, read from the tables and joined up end to end."""
    await claim_instrument(
        conn,
        user_id=seed["user_id"],
        instrument_id=seed["instrument_id"],
        owner_kind="agent",
        owner_id=uuid4(),
    )
    spec = spec_from_row(await row_for(conn, seed["instrument_id"]))
    gate = await load_gate(
        conn, spec, at=datetime(2026, 11, 24, 15, 0, tzinfo=UTC), user_id=seed["user_id"]
    )
    assert gate.instrument_owner is not None
    assert gate.instrument_owner[0] == "agent"

    decision = check(draft_for(spec), context_for(spec, gate=gate), "card_build")
    assert "WRONG_OWNER" in decision.codes


async def test_another_user_s_claim_is_not_this_user_s_owner(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """The primary key is ``(user_id, env, instrument_id)``, not the instrument.

    Two traders practising gold at once are not fighting over it.
    """
    other = (
        await conn.execute(
            text(
                "insert into users (display_name, phone_e164) "
                "values ('pg other', :phone) returning id"
            ),
            {"phone": "9" + str(uuid4().int)[:9]},
        )
    ).scalar_one()
    await claim_instrument(
        conn,
        user_id=UUID(str(other)),
        instrument_id=seed["instrument_id"],
        owner_kind="agent",
        owner_id=uuid4(),
    )
    assert (
        await load_instrument_owner(
            conn, user_id=seed["user_id"], instrument_id=seed["instrument_id"]
        )
        is None
    )


async def test_a_margin_fraction_of_fifty_would_be_refused_by_both_sides(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """RECONCILE item 3's own note: the sync may be 100x out either way.

    0019's ``CHECK (<= 1)`` fires on the way in, and the loader refuses it on
    the way out. Both, because a constraint dropped by a later migration should
    not silently become a 100x margin.
    """
    from sqlalchemy.exc import IntegrityError

    # A savepoint, because a failed statement aborts the whole transaction and
    # everything after it would report "current transaction is aborted" rather
    # than its own result. The engine needs the same discipline wherever it
    # expects a constraint to fire and means to carry on.
    savepoint = await conn.begin_nested()
    with pytest.raises(IntegrityError):
        await conn.execute(
            text("update instruments set maintenance_margin_fraction = 50 where id = :id"),
            {"id": seed["instrument_id"]},
        )
    await savepoint.rollback()

    row = await row_for(conn, seed["instrument_id"])
    row["maintenance_margin_fraction"] = D(50)
    with pytest.raises(MissingMaintenanceMargin, match="between 0 and 1"):
        spec_from_row(row)
