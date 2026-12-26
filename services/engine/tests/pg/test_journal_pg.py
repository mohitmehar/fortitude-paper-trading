"""``PostgresJournal`` against a real Postgres, as ``fortitude_system``.

RECONCILE item 4: it was written, unit-tested against a recording fake
connection, and nothing had ever called ``upsert_order``, ``upsert_bracket`` or
``record_fill`` against a database. Everything here is what a fake connection
cannot tell you — a foreign key, a partial unique index, a CHECK, an
append-only trigger, a grant that is not there.

Nothing is committed and no DDL is applied; see ``conftest.py``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.money import Paise
from fortitude_engine.orders.engine import BracketRecord, OrderRecord
from fortitude_engine.orders.persistence import ENV, PostgresJournal
from fortitude_engine.orders.result import TradeResult
from fortitude_engine.paper.venue import FundingCharge, LedgerRow
from fortitude_engine.risk import check
from fortitude_engine.testing import START, context_for, draft_for, spec_for

pytestmark = pytest.mark.db

D = Decimal
DEFAULT_LEVERAGE = D(3)

#: The tables ``count`` may be asked about. A closed list, because the table
#: name is interpolated into the SQL: a test helper that could be handed any
#: string is a test helper that could be handed a fragment of one.
COUNTABLE = frozenset(
    {
        "orders",
        "order_transitions",
        "brackets",
        "fills",
        "positions",
        "paper_ledger",
        "funding_charges",
        "risk_checks",
        "intent_receipts",
        "audit_events",
    }
)


def journal(conn: AsyncConnection, seed: dict[str, UUID]) -> PostgresJournal:
    return PostgresJournal(conn, user_id=seed["user_id"])


def order(
    seed: dict[str, UUID],
    *,
    cid: str = "FT-1124-0047",
    role: str = "entry",
    side: str = "long",
    order_type: str = "limit",
    size: int = 10,
    filled: int = 0,
    state: str = "sent",
    leverage: Decimal = DEFAULT_LEVERAGE,
    bracket_id: UUID | None = None,
    stop_price: Decimal | None = None,
) -> OrderRecord:
    return OrderRecord(
        client_order_id=cid,
        user_id=seed["user_id"],
        trade_card_id=seed["card_id"],
        instrument_id=seed["instrument_id"],
        role=role,  # type: ignore[arg-type]
        side=side,  # type: ignore[arg-type]
        order_type=order_type,  # type: ignore[arg-type]
        size_contracts=size,
        filled_contracts=filled,
        leverage=leverage,
        limit_price=D("2000.50") if order_type == "limit" else None,
        stop_price=stop_price,
        state=state,  # type: ignore[arg-type]
        reduce_only=role in ("stop", "target"),
        created_at=START,
        sent_at=START,
        bracket_id=bracket_id,
    )


async def scalar(conn: AsyncConnection, sql: str, **params: Any) -> Any:
    return (await conn.execute(text(sql), params)).scalar()


async def count(
    conn: AsyncConnection, table: str, seed: dict[str, UUID], where: str = "true"
) -> int:
    """Rows **this user** has in ``table``.

    Every query in this suite is scoped to the seeded user, and that is not
    tidiness. ``fortitude_system``'s policy on each of these tables is
    ``using (true)``: the engine's role reads every trader's rows, because it
    runs the reconciler and the STOP sweep for all of them. So an unscoped
    ``count(*)`` here counts whatever else is in the shared database — which is
    exactly how this suite first failed. The same applies to the engine itself:
    a query the journal runs without a ``user_id`` is a cross-user read that no
    policy will stop.
    """
    assert table in COUNTABLE, table
    got = await scalar(
        conn,
        f"select count(*) from {table} where user_id = :user_id and ({where})",  # noqa: S608
        user_id=seed["user_id"],
    )
    return int(got)


# ---------------------------------------------------------------------------
# orders and transitions
# ---------------------------------------------------------------------------


async def test_an_order_row_lands_with_its_env_and_its_fortitude_id(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    await journal(conn, seed).upsert_order(order(seed))
    row = (
        await conn.execute(
            text(
                "select env, client_order_id, leverage, state, trigger_method "
                "from orders where client_order_id = 'FT-1124-0047'"
            )
        )
    ).one()
    assert row.env == ENV == "paper"
    assert row.leverage == D(3)
    assert row.state == "sent"
    # orders_stop_triggers_on_mark: the default is the only legal value.
    assert row.trigger_method == "mark_price"


async def test_the_same_fortitude_id_twice_is_one_row(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """R12. The reason the id is minted before the order exists."""
    writer = journal(conn, seed)
    await writer.upsert_order(order(seed))
    await writer.upsert_order(order(seed, filled=4, state="partly_filled"))
    count = await scalar(conn, "select count(*) from orders where client_order_id = 'FT-1124-0047'")
    assert count == 1
    row = (
        await conn.execute(
            text(
                "select filled_contracts, state from orders where client_order_id = 'FT-1124-0047'"
            )
        )
    ).one()
    assert (row.filled_contracts, row.state) == (4, "partly_filled")


async def test_the_leverage_ceiling_is_the_database_s_too(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """Rule 2's 5x, as a CHECK. The risk engine and the venue both refuse first.

    This is the second line, and the only one a bug in the engine cannot talk
    its way past.
    """
    with pytest.raises(IntegrityError, match="leverage"):
        await journal(conn, seed).upsert_order(order(seed, leverage=D(8)))


async def test_a_stop_leg_may_not_be_a_stop_limit(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """0022's new CHECK. A stop-limit stop could not fill in a gap.

    Which is the one case the stop exists for. D3 allows a stop-limit *entry*
    and the bracket stop is always ``stop_market`` on mark price.
    """
    with pytest.raises(IntegrityError, match="stop_limit"):
        await journal(conn, seed).upsert_order(
            order(seed, cid="FT-1124-0047-S", role="stop", order_type="stop_limit")
        )


async def test_a_stop_limit_entry_is_now_persistable(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """D3, and request 4 in the schema file. 0022 widened the CHECK."""
    await journal(conn, seed).upsert_order(
        order(seed, cid="FT-1124-0051", order_type="stop_limit", stop_price=D("2010.00"))
    )
    assert (
        await scalar(
            conn,
            "select order_type from orders where client_order_id = 'FT-1124-0051'",
        )
        == "stop_limit"
    )


async def test_a_transition_resolves_the_order_uuid_from_the_fortitude_id(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    writer = journal(conn, seed)
    record = order(seed)
    await writer.upsert_order(record)
    await writer.insert_transition(
        record, from_state="approved", to_state="sent", cause="card", at=START
    )
    row = (
        await conn.execute(
            text(
                """
                select t.from_state, t.to_state, t.cause
                  from order_transitions t
                  join orders o on o.id = t.order_id
                 where o.client_order_id = 'FT-1124-0047'
                """
            )
        )
    ).one()
    assert (row.from_state, row.to_state, row.cause) == ("approved", "sent", "card")


async def test_a_transition_before_its_order_writes_nothing(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """Which is why the engine upserts the order first, and a test pins it.

    The insert is a ``select ... from orders`` — with no order row it matches
    nothing and inserts nothing, silently. A fake connection records the
    statement and cannot show you that.
    """
    record = order(seed, cid="FT-1124-0099")
    await journal(conn, seed).insert_transition(
        record, from_state=None, to_state="checked", cause="card", at=START
    )
    assert await count(conn, "order_transitions", seed) == 0


async def test_the_audit_row_for_a_transition_cannot_be_edited_afterwards(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """Rule 6: ``audit_events`` takes inserts only, for every role.

    Note what this test does **not** claim. ``order_transitions`` has no
    append-only trigger and ``fortitude_system`` holds UPDATE on it, so the
    transitions table can be rewritten — only the audit row beside it cannot.
    That is the schema as it stands, and it is worth knowing which of the two
    is the evidence.
    """
    writer = journal(conn, seed)
    record = order(seed)
    await writer.upsert_order(record)
    await writer.record_transition(
        record, from_state="approved", to_state="sent", cause="card", at=START
    )
    assert await count(conn, "audit_events", seed, "action = 'order.transition'") == 1
    with pytest.raises(DBAPIError):
        await conn.execute(
            text("update audit_events set action = 'card.created' where user_id = :u"),
            {"u": seed["user_id"]},
        )


# ---------------------------------------------------------------------------
# brackets
# ---------------------------------------------------------------------------


async def test_a_bracket_links_all_three_legs_by_their_fortitude_ids(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    writer = journal(conn, seed)
    bracket_id = uuid4()
    for cid, role, side in (
        ("FT-1124-0047", "entry", "long"),
        ("FT-1124-0047-S", "stop", "short"),
        ("FT-1124-0047-T", "target", "short"),
    ):
        await writer.upsert_order(
            order(
                seed,
                cid=cid,
                role=role,
                side=side,
                order_type="stop_market" if role == "stop" else "limit",
                stop_price=D("1900.00") if role == "stop" else None,
            )
        )
    await writer.upsert_bracket(
        BracketRecord(
            id=bracket_id,
            user_id=seed["user_id"],
            entry_client_order_id="FT-1124-0047",
            stop_client_order_id="FT-1124-0047-S",
            target_client_order_id="FT-1124-0047-T",
            status="stop_confirmed",
            stop_qty=10,
            stop_confirmed_at=START + timedelta(seconds=1),
        )
    )
    row = (
        await conn.execute(
            text(
                """
                select e.client_order_id as entry,
                       s.client_order_id as stop,
                       t.client_order_id as target,
                       b.status, b.stop_qty
                  from brackets b
                  join orders e on e.id = b.entry_order_id
                  left join orders s on s.id = b.stop_order_id
                  left join orders t on t.id = b.target_order_id
                 where b.id = :id
                """
            ),
            {"id": bracket_id},
        )
    ).one()
    assert row.entry == "FT-1124-0047"
    assert row.stop == "FT-1124-0047-S"
    assert row.target == "FT-1124-0047-T"
    assert (row.status, row.stop_qty) == ("stop_confirmed", 10)


async def test_the_order_s_bracket_id_is_a_foreign_key(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """So the brackets row has to exist first. ``_flush_bracket``'s whole job."""
    with pytest.raises(IntegrityError, match="bracket"):
        await journal(conn, seed).upsert_order(order(seed, bracket_id=uuid4()))


# ---------------------------------------------------------------------------
# fills
# ---------------------------------------------------------------------------


async def a_filled_entry(conn: AsyncConnection, seed: dict[str, UUID]) -> PostgresJournal:
    writer = journal(conn, seed)
    await writer.upsert_order(order(seed, filled=10, state="filled"))
    return writer


async def test_a_fill_carries_the_fx_rate_the_gst_and_the_real_liquidity(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """0022's three columns. All three used to hide in the audit row."""
    writer = await a_filled_entry(conn, seed)
    await writer.record_fill(
        client_order_id="FT-1124-0047",
        venue_fill_id="pg-fill-1",
        price=D("1610.45"),
        size_contracts=3,
        fee_usd=D("0.05"),
        fee_paise=Paise(420),
        gst_paise=Paise(76),
        liquidity="forced",
        fx_rate=D("84.25"),
        ts=START,
    )
    row = (
        await conn.execute(
            text(
                "select fx_rate, gst_paise, liquidity, fee_paise, env "
                "from fills where venue_fill_id = 'pg-fill-1'"
            )
        )
    ).one()
    assert row.fx_rate == D("84.25")
    assert row.gst_paise == 76
    assert row.liquidity == "forced"
    assert row.fee_paise == 420
    assert row.env == ENV


async def test_the_same_fill_twice_is_one_row(conn: AsyncConnection, seed: dict[str, UUID]) -> None:
    """O4: the event stream and the ten-second reconcile both deliver it.

    Counting a fee twice is money, so this is ``on conflict do nothing`` rather
    than an upsert — a fill never changes after it happens.
    """
    writer = await a_filled_entry(conn, seed)
    for _ in range(2):
        await writer.record_fill(
            client_order_id="FT-1124-0047",
            venue_fill_id="pg-fill-2",
            price=D("2000.50"),
            size_contracts=1,
            fee_usd=D("0.01"),
            fee_paise=Paise(84),
            gst_paise=Paise(15),
            liquidity="taker",
            fx_rate=D(84),
            ts=START,
        )
    assert await count(conn, "fills", seed) == 1


async def test_a_fill_for_an_order_that_is_not_there_writes_nothing(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    await journal(conn, seed).record_fill(
        client_order_id="FT-1124-0404",
        venue_fill_id="pg-fill-3",
        price=D(2000),
        size_contracts=1,
        fee_usd=D(0),
        fee_paise=Paise(0),
        gst_paise=Paise(0),
        liquidity="taker",
        fx_rate=D(84),
        ts=START,
    )
    assert await count(conn, "fills", seed) == 0


# ---------------------------------------------------------------------------
# positions: RECONCILE item 6c
# ---------------------------------------------------------------------------


def a_result(seed: dict[str, UUID], **overrides: Any) -> TradeResult:
    result = TradeResult(user_id=seed["user_id"], instrument_id=seed["instrument_id"])
    result.size_contracts = 10
    result.avg_entry = D(2000)
    result.peak_contracts = 10
    result.opened_at = START
    result.fees_paise = Paise(1638)
    result.gst_paise = Paise(295)
    for key, value in overrides.items():
        setattr(result, key, value)
    return result


async def test_an_open_position_carries_its_costs_so_far(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    await journal(conn, seed).upsert_position(a_result(seed))
    row = (
        await conn.execute(
            text(
                "select size_contracts, avg_entry, fees_paise, gst_paise, "
                "funding_paise, peak_contracts, closed_at, env from positions "
                "where user_id = :u"
            ),
            {"u": seed["user_id"]},
        )
    ).one()
    assert row.size_contracts == 10
    assert row.avg_entry == D(2000)
    assert (row.fees_paise, row.gst_paise, row.funding_paise) == (1638, 295, 0)
    assert row.peak_contracts == 10
    assert row.closed_at is None
    assert row.env == ENV


async def test_the_open_row_is_updated_rather_than_duplicated(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """``positions_one_open_per_instrument`` is a **partial** unique index.

    So the upsert's conflict target has to carry the same ``where closed_at is
    null`` predicate. Without it this is an unconstrained insert and he ends up
    with two open gold positions.
    """
    writer = journal(conn, seed)
    await writer.upsert_position(a_result(seed))
    await writer.upsert_position(
        a_result(seed, size_contracts=15, peak_contracts=15, fees_paise=Paise(2500))
    )
    assert await count(conn, "positions", seed) == 1
    row = (
        await conn.execute(
            text(
                "select size_contracts, peak_contracts, fees_paise from positions "
                "where user_id = :u"
            ),
            {"u": seed["user_id"]},
        )
    ).one()
    assert (row.size_contracts, row.peak_contracts, row.fees_paise) == (15, 15, 2500)


async def test_the_peak_never_goes_backwards(conn: AsyncConnection, seed: dict[str, UUID]) -> None:
    """``size_contracts`` is zero once closed, so the export reads the peak."""
    writer = journal(conn, seed)
    await writer.upsert_position(a_result(seed, size_contracts=20, peak_contracts=20))
    await writer.upsert_position(a_result(seed, size_contracts=5, peak_contracts=5))
    assert (
        await scalar(
            conn,
            "select peak_contracts from positions where user_id = :u",
            u=seed["user_id"],
        )
        == 20
    )


async def test_closing_writes_the_five_columns_module_6_reads(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """RECONCILE item 6c, end to end: the daily summary stops showing gross."""
    writer = journal(conn, seed)
    result = a_result(seed)
    await writer.upsert_position(result)

    result.size_contracts = 0
    result.realised_paise = Paise(-84_000)
    result.funding_paise = Paise(620)
    result.exit_price = D(1900)
    result.exit_reason = "stop"
    result.closed_at = START + timedelta(minutes=12)
    await writer.close_position(result)

    row = (
        await conn.execute(
            text(
                """
                select size_contracts, exit_price, exit_reason, closed_at,
                       realised_paise, fees_paise, gst_paise, funding_paise,
                       realised_paise - fees_paise - gst_paise - funding_paise as net
                  from positions
                 where user_id = :u
                """
            ),
            {"u": seed["user_id"]},
        )
    ).one()
    assert row.size_contracts == 0
    assert row.exit_price == D(1900)
    assert row.exit_reason == "stop"
    assert row.closed_at == START + timedelta(minutes=12)
    assert row.net == -84_000 - 1638 - 295 - 620
    assert row.net == int(result.net_paise)


async def test_closing_writes_its_audit_row_on_the_same_connection(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """Rule 6. Not "soon afterwards": in this transaction, or not at all."""
    writer = journal(conn, seed)
    result = a_result(seed)
    await writer.upsert_position(result)
    result.size_contracts = 0
    result.exit_price = D(1900)
    result.exit_reason = "stop"
    result.closed_at = START
    await writer.close_position(result)

    row = (
        await conn.execute(
            text(
                """
                select action, subject_kind, subject_id, actor_kind, inputs
                  from audit_events
                 where action = 'position.closed' and user_id = :u
                """
            ),
            {"u": seed["user_id"]},
        )
    ).one()
    assert row.subject_kind == "position"
    assert row.subject_id == str(seed["instrument_id"])
    assert row.actor_kind == "system"
    assert row.inputs["exit_reason"] == "stop"
    assert row.inputs["net_paise"] == int(result.net_paise)


async def test_a_half_closed_position_is_refused(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """A closed row with no reason is a row the trades export cannot explain."""
    writer = journal(conn, seed)
    result = a_result(seed)
    await writer.upsert_position(result)
    result.size_contracts = 0
    with pytest.raises(ValueError, match="exit reason"):
        await writer.close_position(result)


async def test_an_exit_reason_the_check_does_not_know_is_refused(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    writer = journal(conn, seed)
    result = a_result(seed)
    await writer.upsert_position(result)
    result.size_contracts = 0
    result.exit_price = D(1900)
    result.exit_reason = "gave_up"  # type: ignore[assignment]
    result.closed_at = START
    with pytest.raises(IntegrityError, match="exit_reason"):
        await writer.close_position(result)


async def test_a_negative_cost_column_is_refused(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """``fees_paise >= 0``. A fee stored negative would read as income."""
    with pytest.raises(IntegrityError, match="fees_paise"):
        await journal(conn, seed).upsert_position(a_result(seed, fees_paise=Paise(-100)))


async def test_closing_leaves_room_for_the_next_position(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """He trades gold twice in a day: one open row plus a history, not a rewrite."""
    writer = journal(conn, seed)
    first = a_result(seed)
    await writer.upsert_position(first)
    first.size_contracts = 0
    first.exit_price = D(1900)
    first.exit_reason = "stop"
    first.closed_at = START
    await writer.close_position(first)

    second = a_result(seed, opened_at=START + timedelta(hours=1))
    await writer.upsert_position(second)
    assert await count(conn, "positions", seed) == 2
    assert await count(conn, "positions", seed, "closed_at is null") == 1


# ---------------------------------------------------------------------------
# the paper wallet (0022) — RECONCILE item 1's biggest consequence
# ---------------------------------------------------------------------------


async def test_the_ledger_sum_is_the_balance(conn: AsyncConnection, seed: dict[str, UUID]) -> None:
    rows = [
        LedgerRow(kind="deposit", amount_paise=Paise(2_500_000), at=START),
        LedgerRow(kind="fee", amount_paise=Paise(-840), at=START, client_order_id="FT-1"),
        LedgerRow(kind="gst", amount_paise=Paise(-151), at=START, client_order_id="FT-1"),
        LedgerRow(kind="pnl", amount_paise=Paise(84_000), at=START, client_order_id="FT-1"),
    ]
    written = await journal(conn, seed).append_ledger(rows)
    assert written == 4
    assert await scalar(
        conn,
        "select sum(amount_paise) from paper_ledger where user_id = :u",
        u=seed["user_id"],
    ) == (2_500_000 - 840 - 151 + 84_000)


async def test_the_ledger_cannot_be_edited_or_emptied(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """A wallet whose history can be edited is not a wallet."""
    await journal(conn, seed).append_ledger(
        [LedgerRow(kind="deposit", amount_paise=Paise(100), at=START)]
    )
    with pytest.raises(DBAPIError):
        await conn.execute(
            text("update paper_ledger set amount_paise = 999 where user_id = :u"),
            {"u": seed["user_id"]},
        )


async def test_a_ledger_kind_the_check_does_not_know_is_refused(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """0022 deliberately has no ``margin_lock``: the ledger is cash only.

    A ledger that mixed cash with reservations could not also satisfy "the
    ledger sum equals the reported balance", which is the spec's own acceptance
    test. Locked margin is derived from the open positions and the live orders.
    """
    with pytest.raises(IntegrityError, match="kind"):
        await journal(conn, seed).append_ledger(
            [LedgerRow(kind="margin_lock", amount_paise=Paise(1), at=START)]  # type: ignore[arg-type]
        )


async def test_a_replayed_funding_settlement_is_not_a_second_charge(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """The failure ``funding_charges`` exists to make impossible."""
    charge = FundingCharge(
        instrument_id=seed["instrument_id"],
        interval_end=START + timedelta(hours=8),
        rate=D("0.0001"),
        notional_usd=D("200.00"),
        amount_paise=Paise(-168),
    )
    writer = journal(conn, seed)
    await writer.record_funding_charges([charge])
    await writer.record_funding_charges([charge])
    assert await count(conn, "funding_charges", seed) == 1
    assert (
        await scalar(
            conn,
            "select sum(amount_paise) from funding_charges where user_id = :u",
            u=seed["user_id"],
        )
        == -168
    )


# ---------------------------------------------------------------------------
# admin health — RECONCILE item 6c, second half
# ---------------------------------------------------------------------------


async def test_a_heartbeat_is_one_row_per_service(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """The panel shows "unknown" until something writes these."""
    writer = journal(conn, seed)
    await writer.beat("engine", at=START, detail={"orders_open": 2})
    await writer.beat("engine", at=START + timedelta(seconds=10), detail={"orders_open": 3})
    await writer.beat("reconciler", at=START)

    assert (
        await scalar(
            conn,
            "select count(*) from service_heartbeats where service in ('engine', 'reconciler')",
        )
        == 2
    )
    row = (
        await conn.execute(
            text("select beat_at, detail from service_heartbeats where service = 'engine'")
        )
    ).one()
    assert row.beat_at == START + timedelta(seconds=10)
    assert row.detail == {"orders_open": 3}


async def test_a_fidelity_alert_keeps_the_sign_of_the_difference(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """Flattering a trader and punishing him are different bugs."""
    writer = journal(conn, seed)
    await writer.record_fidelity_alert(
        kind="fill", symbol="XAUTUSD", diff_paise=Paise(-320), detail="walked one level deeper"
    )
    row = (
        await conn.execute(
            text(
                "select kind, symbol, diff_paise from fidelity_alerts "
                "where symbol = :symbol order by id desc limit 1"
            ),
            {"symbol": "XAUTUSD"},
        )
    ).one()
    assert (row.kind, row.symbol, row.diff_paise) == ("fill", "XAUTUSD", -320)
    with pytest.raises(DBAPIError):
        await conn.execute(
            text("update fidelity_alerts set diff_paise = 0 where symbol = :symbol"),
            {"symbol": "XAUTUSD"},
        )


async def test_a_fidelity_kind_the_check_does_not_know_is_refused(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    with pytest.raises(IntegrityError, match="kind"):
        await journal(conn, seed).record_fidelity_alert(
            kind="slippage",  # type: ignore[arg-type]
            symbol="XAUTUSD",
            diff_paise=Paise(1),
        )


# ---------------------------------------------------------------------------
# risk and receipts
# ---------------------------------------------------------------------------


async def test_a_risk_row_stores_the_whole_digest_and_lets_the_db_fill_written_by(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """The digest is 64 hex characters and cannot go in an audit row.

    ``fortitude_core.logging.find_secret`` treats any opaque run of 32 or more
    as a secret and ``write_audit`` refuses rather than redacting, so the full
    value lives here and the audit row carries the first 16.
    """
    spec = spec_for("PGGOLD", instrument_id=seed["instrument_id"])
    decision = check(draft_for(spec), context_for(spec, stopped=True), "pre_send")
    await journal(conn, seed).record_risk_checks(trade_card_id=seed["card_id"], decision=decision)
    row = (
        await conn.execute(
            text(
                "select phase, passed, intent_digest, written_by, engine_version "
                "from risk_checks where user_id = :u"
            ),
            {"u": seed["user_id"]},
        )
    ).one()
    assert row.phase == "pre_send"
    assert row.passed is False
    assert bytes(row.intent_digest) == decision.intent_digest
    # The one claim the application cannot forge: it is not in the insert.
    assert row.written_by == "fortitude_system"

    audit = (
        await conn.execute(
            text("select inputs from audit_events where action = 'risk.checked' and user_id = :u"),
            {"u": seed["user_id"]},
        )
    ).one()
    assert audit.inputs["intent_digest_16"] == decision.intent_digest.hex()[:16]
    assert "intent_digest" not in audit.inputs


async def test_an_intent_receipt_stores_the_snapshot_and_its_hash(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """C1. Stored rather than joined: a re-price must not change the receipt."""
    snapshot = {"entry": "2000", "stop": "1900", "max_loss_paise": 50_000}
    await journal(conn, seed).record_intent_receipt(
        trade_card_id=seed["card_id"],
        card_snapshot=snapshot,
        user_words="buy gold, risk 500",
        approval_kind="tap",
        approval_ref=None,
        order_ids=[],
    )
    row = (
        await conn.execute(
            text(
                "select user_words, card_snapshot, card_hash from intent_receipts "
                "where user_id = :u"
            ),
            {"u": seed["user_id"]},
        )
    ).one()
    assert row.user_words == "buy gold, risk 500"
    assert row.card_snapshot == snapshot
    assert len(bytes(row.card_hash)) == 32


# ---------------------------------------------------------------------------
# the grants themselves (rule 6, rule 7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "table",
    ["orders", "positions", "fills", "order_transitions", "brackets", "audit_events"],
)
async def test_the_engine_s_role_can_never_delete(
    conn: AsyncConnection, seed: dict[str, UUID], table: str
) -> None:
    """Rule 6's shape: a service adds rows, it does not remove them."""
    has_delete = await scalar(
        conn,
        """
        select count(*) from information_schema.table_privileges
         where grantee = 'fortitude_system'
           and table_name = :table
           and privilege_type = 'DELETE'
        """,
        table=table,
    )
    assert has_delete == 0


async def test_the_engine_s_role_is_not_bypassing_rls(conn: AsyncConnection) -> None:
    """Rule 7. The policies above are only worth anything if they apply."""
    row = (
        await conn.execute(
            text("select rolbypassrls, rolsuper from pg_roles where rolname = 'fortitude_system'")
        )
    ).one()
    assert row.rolbypassrls is False
    assert row.rolsuper is False


async def test_the_journal_still_has_no_way_to_commit(
    conn: AsyncConnection, seed: dict[str, UUID]
) -> None:
    """The caller owns the transaction. That is how rule 6 is unavoidable."""
    assert not hasattr(journal(conn, seed), "commit")
