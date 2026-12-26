"""One trade, from card to closed position, through Postgres.

RECONCILE item 4, the whole of it. The engine drives the paper venue and a real
:class:`~fortitude_engine.orders.persistence.PostgresJournal` over one
``fortitude_system`` connection, and then the assertions are all reads of the
database: ``orders``, ``order_transitions``, ``brackets``, ``fills``,
``positions``, ``paper_ledger``, ``risk_checks``, ``intent_receipts`` and
``audit_events``.

The instrument spec is built by :mod:`fortitude_engine.instruments` from the
seeded row, so the maintenance margin the liquidation price uses in this test is
the one in the column (item 3) and not a constant.

Nothing is committed and no DDL is applied; see ``conftest.py``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.money import Paise, format_paise
from fortitude_engine.instruments import load_specs
from fortitude_engine.orders import Card, InMemorySequencer, OrderEngine
from fortitude_engine.orders.persistence import PostgresJournal
from fortitude_engine.paper import PaperVenue
from fortitude_engine.risk.context import gate_for
from fortitude_engine.risk.types import IntentDraft
from fortitude_engine.testing import START, FakeClock, FakeFeed

pytestmark = pytest.mark.db

D = Decimal


async def one(conn: AsyncConnection, sql: str, **params: Any) -> Any:
    return (await conn.execute(text(sql), params)).one()


async def value(conn: AsyncConnection, sql: str, **params: Any) -> Any:
    return (await conn.execute(text(sql), params)).scalar()


class Live:
    """The engine, the venue and the feed, all pointed at one connection."""

    def __init__(self, engine: OrderEngine, venue: PaperVenue, feed: FakeFeed, spec: Any) -> None:
        self.engine = engine
        self.venue = venue
        self.feed = feed
        self.spec = spec


@pytest.fixture
async def live(conn: AsyncConnection, seed: dict[str, UUID]) -> Live:
    load = await load_specs(conn, env="testnet")
    spec = load.specs[seed["instrument_id"]]
    assert spec.maintenance_margin_fraction == D("0.004"), (
        "the spec this test trades on must come from the column, not a constant"
    )

    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    feed.set_book(
        spec,
        bids=[("2000.00", 200), ("1999.50", 200)],
        asks=[("2000.50", 200), ("2001.00", 200)],
    )
    feed.set_mark(spec, "2000.25")
    feed.funding_rates[spec.instrument_id] = D("0.0001")

    venue = PaperVenue(
        user_id=seed["user_id"],
        feed=feed,
        clock=clock,
        specs={spec.instrument_id: spec},
    )
    venue.open_account(Paise(10_000_000))

    journal = PostgresJournal(conn, user_id=seed["user_id"])
    engine = OrderEngine(
        user_id=seed["user_id"],
        venue=venue,
        clock=clock,
        sequencer=InMemorySequencer(),
        specs={spec.instrument_id: spec},
        # The same object as both, which is what keeps every row and its audit
        # row on one connection inside one transaction (rule 6).
        audit=journal,
        journal=journal,
    )
    engine.boot_reconciled = True
    return Live(engine, venue, feed, spec)


def a_card(live: Live, seed: dict[str, UUID]) -> Card:
    draft = IntentDraft(
        user_id=seed["user_id"],
        instrument_id=live.spec.instrument_id,
        side="long",
        order_type="limit",
        entry=D("2000.50"),
        stop=D("1900.00"),
        size_contracts=10,
        leverage=D(3),
        max_loss_paise=Paise(50_000),
        signal_key="pg-end-to-end",
    )
    return Card(
        id=seed["card_id"],
        draft=draft,
        expires_at=START + timedelta(minutes=10),
        approval_mode="confirm_each",
        user_words="buy gold, risk 500",
    )


def a_context(live: Live) -> Any:
    from fortitude_core.market_hours import MarketHolidays
    from fortitude_engine.risk.types import Limits, RiskContext

    return RiskContext(
        now=START,
        spec=live.spec,
        limits=Limits(budget_paise=Paise(2_500_000)),
        # Computed, not handed in (item 6). gold_24x5 needs no calendar; the
        # NYSE one is exercised in test_context_pg.py.
        gate=gate_for(live.spec, at=START, holidays=MarketHolidays()),
        mark=D("2000.25"),
        mark_age_seconds=1,
        fx_rate=D(84),
        funding_rate=D("0.0001"),
        equity_paise=Paise(2_500_000),
        account_equity_paise=Paise(2_500_000),
    )


async def test_a_card_becomes_rows(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """submit, approve, send — and the state machine is now in the database."""
    card, ctx = a_card(live, seed), a_context(live)
    result = await live.engine.submit_card(card, ctx)
    assert result.accepted, result.rejected_reason
    await live.engine.approve(card.id, kind="tap")
    sent = await live.engine.send(card.id, ctx)
    assert sent.accepted, sent.rejected_reason

    order = await one(
        conn,
        """
        select client_order_id, role, side, order_type, size_contracts, state,
               leverage, env, bracket_id, trade_card_id
          from orders
         where user_id = :u and role = 'entry'
        """,
        u=seed["user_id"],
    )
    assert order.role == "entry"
    assert order.order_type == "limit"
    assert order.size_contracts == 10
    assert order.leverage == D(3)
    assert order.env == "paper"
    assert order.trade_card_id == seed["card_id"]
    # The foreign key is populated, which is how S28 walks a leg back to its
    # entry. It was null before `_flush_bracket` existed.
    assert order.bracket_id is not None

    bracket = await one(
        conn,
        "select id, entry_order_id, status from brackets where user_id = :u",
        u=seed["user_id"],
    )
    assert bracket.id == order.bracket_id
    assert bracket.status in ("resting", "stop_confirmed")


async def test_every_transition_has_a_row_and_an_audit_row(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """Rule 6, over a real transaction rather than a recording double."""
    card, ctx = a_card(live, seed), a_context(live)
    await live.engine.submit_card(card, ctx)
    await live.engine.approve(card.id, kind="tap")
    await live.engine.send(card.id, ctx)

    transitions = await value(
        conn,
        "select count(*) from order_transitions where user_id = :u",
        u=seed["user_id"],
    )
    audits = await value(
        conn,
        "select count(*) from audit_events where user_id = :u and action = 'order.transition'",
        u=seed["user_id"],
    )
    assert transitions > 0
    assert transitions == audits, (
        "one order_transitions row and one audit_events row per state change, "
        "in the same transaction — that is rule 6, and the count is the check"
    )


async def test_both_risk_phases_are_stored_with_the_full_digest(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """Rule 5: the engine runs the checks twice and both verdicts are kept."""
    card, ctx = a_card(live, seed), a_context(live)
    await live.engine.submit_card(card, ctx)
    await live.engine.approve(card.id, kind="tap")
    await live.engine.send(card.id, ctx)

    rows = (
        await conn.execute(
            text(
                "select phase, passed, written_by, length(intent_digest) as digest_len "
                "from risk_checks where user_id = :u order by phase"
            ),
            {"u": seed["user_id"]},
        )
    ).all()
    assert [row.phase for row in rows] == ["card_build", "pre_send"]
    assert all(row.passed for row in rows)
    assert all(row.digest_len == 32 for row in rows)
    # Only the system role may insert a pre_send row, and the database says who
    # did rather than the application claiming it.
    assert all(row.written_by == "fortitude_system" for row in rows)


async def test_approval_leaves_a_receipt_with_his_own_words(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """C1."""
    card, ctx = a_card(live, seed), a_context(live)
    await live.engine.submit_card(card, ctx)
    await live.engine.approve(card.id, kind="tap")

    receipt = await one(
        conn,
        "select user_words, approval_kind, card_snapshot from intent_receipts where user_id = :u",
        u=seed["user_id"],
    )
    assert receipt.user_words == "buy gold, risk 500"
    assert receipt.approval_kind == "tap"
    # Every figure is a string, so a Decimal survives jsonb exactly (R10).
    assert receipt.card_snapshot["stop"] == "1900.00"
    assert receipt.card_snapshot["max_loss_paise"] == 50_000


async def test_a_fill_lands_in_fills_and_opens_a_position(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    card, ctx = a_card(live, seed), a_context(live)
    await live.engine.submit_card(card, ctx)
    await live.engine.approve(card.id, kind="tap")
    await live.engine.send(card.id, ctx)
    await live.venue.poll()
    await live.engine.sync()
    applied = await live.engine.ingest_fills()
    assert applied, "a marketable limit against a 200-deep book fills"

    fill = await one(
        conn,
        "select price, size_contracts, liquidity, fx_rate, gst_paise, fee_paise, env "
        "from fills where user_id = :u order by ts limit 1",
        u=seed["user_id"],
    )
    assert fill.liquidity in ("maker", "taker")
    assert fill.fx_rate == D(84)
    assert fill.fee_paise > 0
    assert fill.gst_paise > 0
    assert fill.env == "paper"

    position = await one(
        conn,
        "select size_contracts, avg_entry, fees_paise, gst_paise, peak_contracts, "
        "closed_at, protecting_bracket_id from positions where user_id = :u",
        u=seed["user_id"],
    )
    assert position.size_contracts == 10
    assert position.avg_entry > 0
    assert position.fees_paise > 0
    assert position.gst_paise > 0
    assert position.peak_contracts == 10
    assert position.closed_at is None
    assert position.protecting_bracket_id is not None


async def test_the_paper_wallet_is_in_the_database_not_in_the_process(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """RECONCILE item 1's biggest consequence: the balance survives a restart.

    The acceptance test the spec states for ``paper_ledger`` is "the ledger sum
    equals the reported balance", and that is what this asserts — against the
    rows, not against the list inside the venue.
    """
    card, ctx = a_card(live, seed), a_context(live)
    await live.engine.submit_card(card, ctx)
    await live.engine.approve(card.id, kind="tap")
    await live.engine.send(card.id, ctx)
    await live.venue.poll()
    await live.engine.ingest_fills()

    stored = await value(
        conn,
        "select sum(amount_paise) from paper_ledger where user_id = :u",
        u=seed["user_id"],
    )
    wallet = await live.venue.wallet()
    assert stored == int(wallet.balance_paise)
    assert stored == int(live.venue.ledger_sum())

    kinds = {
        row.kind
        for row in (
            await conn.execute(
                text("select distinct kind from paper_ledger where user_id = :u"),
                {"u": seed["user_id"]},
            )
        ).all()
    }
    assert "deposit" in kinds
    assert {"fee", "gst"} & kinds, "a taker entry pays a fee and GST on it"


async def test_a_stop_out_closes_the_row_with_the_five_columns(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """RECONCILE item 6c, end to end. The daily summary stops showing gross."""
    card, ctx = a_card(live, seed), a_context(live)
    await live.engine.submit_card(card, ctx)
    await live.engine.approve(card.id, kind="tap")
    await live.engine.send(card.id, ctx)
    await live.venue.poll()
    await live.engine.sync()
    await live.engine.ingest_fills()

    live.feed.set_mark(live.spec, "1890.00")
    live.feed.set_book(
        live.spec,
        bids=[("1890.00", 400), ("1889.50", 400)],
        asks=[("1890.50", 400), ("1891.00", 400)],
    )
    await live.venue.poll()
    await live.engine.sync()
    await live.engine.ingest_fills()

    position = await one(
        conn,
        """
        select size_contracts, exit_price, exit_reason, closed_at, peak_contracts,
               realised_paise, fees_paise, gst_paise, funding_paise,
               realised_paise - fees_paise - gst_paise - funding_paise as net
          from positions
         where user_id = :u
        """,
        u=seed["user_id"],
    )
    assert position.size_contracts == 0
    assert position.closed_at is not None
    assert position.exit_reason == "stop"
    assert position.exit_price is not None
    assert position.exit_price <= D("1900.00")
    assert position.peak_contracts == 10
    assert position.realised_paise < 0, "stopped out below the entry"
    assert position.fees_paise > 0
    assert position.net < position.realised_paise, "net is worse than gross"

    closed = await one(
        conn,
        "select inputs from audit_events where user_id = :u and action = 'position.closed'",
        u=seed["user_id"],
    )
    assert closed.inputs["exit_reason"] == "stop"
    assert closed.inputs["net_paise"] == position.net


async def test_a_second_ingest_changes_nothing(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """O4: the stream and the ten-second reconcile deliver the same fills."""
    card, ctx = a_card(live, seed), a_context(live)
    await live.engine.submit_card(card, ctx)
    await live.engine.approve(card.id, kind="tap")
    await live.engine.send(card.id, ctx)
    await live.venue.poll()
    await live.engine.ingest_fills()

    before = (
        await value(conn, "select count(*) from fills where user_id = :u", u=seed["user_id"]),
        await value(
            conn,
            "select sum(fees_paise) from positions where user_id = :u",
            u=seed["user_id"],
        ),
        await value(
            conn,
            "select sum(amount_paise) from paper_ledger where user_id = :u",
            u=seed["user_id"],
        ),
    )
    await live.engine.ingest_fills()
    await live.engine.ingest_fills()
    after = (
        await value(conn, "select count(*) from fills where user_id = :u", u=seed["user_id"]),
        await value(
            conn,
            "select sum(fees_paise) from positions where user_id = :u",
            u=seed["user_id"],
        ),
        await value(
            conn,
            "select sum(amount_paise) from paper_ledger where user_id = :u",
            u=seed["user_id"],
        ),
    )
    assert before == after, "counting a fee twice is money"


async def test_the_engine_s_heartbeat_reaches_the_admin_panel(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """RECONCILE 6c's second half: the panel showed "unknown" for all of these."""
    await live.engine.beat(detail={"orders_open": 1})
    row = await one(
        conn,
        "select service, beat_at, detail from service_heartbeats where service = 'engine'",
    )
    assert row.detail == {"orders_open": 1}
    assert row.beat_at is not None


async def test_a_blocked_entry_writes_its_verdict_and_no_order(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """Rule 5: a block is logged. Fail closed, and say so in a row."""
    from dataclasses import replace

    card = a_card(live, seed)
    shut = replace(a_context(live), stopped=True)
    result = await live.engine.submit_card(card, shut)
    assert not result.accepted
    assert result.rejected_reason == "STOPPED"

    verdict = await one(
        conn,
        "select phase, passed, results from risk_checks where user_id = :u",
        u=seed["user_id"],
    )
    assert verdict.phase == "card_build"
    assert verdict.passed is False
    assert any(item["reason_code"] == "STOPPED" for item in verdict.results if not item["passed"])
    assert (
        await value(conn, "select count(*) from orders where user_id = :u", u=seed["user_id"]) == 0
    )


# ---------------------------------------------------------------------------
# N1: the fill, the stop hit and the target hit reach the alerts centre
# ---------------------------------------------------------------------------
#
# The 17 Nov audit: FT-1117-0002 filled on production and `GET /v1/alerts` was
# empty, because nothing on this path wrote `alerts`. These read the rows the
# api's alerts centre lists (`alerts_owner` lets him read his own).


async def _fill(live: Live, seed: dict[str, UUID]) -> str:
    card, ctx = a_card(live, seed), a_context(live)
    await live.engine.submit_card(card, ctx)
    await live.engine.approve(card.id, kind="tap")
    await live.engine.send(card.id, ctx)
    await live.venue.poll()
    await live.engine.sync()
    await live.engine.ingest_fills()
    return next(o.client_order_id for o in live.engine.orders.values() if o.role == "entry")


async def _stop_out(live: Live) -> None:
    live.feed.set_mark(live.spec, "1890.00")
    live.feed.set_book(
        live.spec,
        bids=[("1890.00", 400), ("1889.50", 400)],
        asks=[("1890.50", 400), ("1891.00", 400)],
    )
    await live.venue.poll()
    await live.engine.sync()
    await live.engine.ingest_fills()


async def _alerts(conn: AsyncConnection, seed: dict[str, UUID]) -> list[Any]:
    return list(
        (
            await conn.execute(
                text(
                    "select id, kind, severity, ignores_quiet_hours, title, body, deep_link, "
                    "payload, held from alerts where user_id = :u order by created_at, kind"
                ),
                {"u": seed["user_id"]},
            )
        ).all()
    )


async def test_a_fill_on_the_paper_venue_writes_the_filled_alert(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    cid = await _fill(live, seed)

    rows = await _alerts(conn, seed)
    assert [r.kind for r in rows] == ["order_filled"]
    alert = rows[0]
    assert alert.deep_link == f"/orders/{cid}/why"
    assert alert.severity == "normal"
    assert alert.ignores_quiet_hours is False
    assert alert.held is False, "no quiet-hours window covers 15:00 IST"
    assert "₹" in alert.body
    assert alert.payload["dedupe_key"] == f"order_filled:{cid}"

    raised = await value(
        conn,
        "select count(*) from audit_events where user_id = :u and action = 'alert.raised' "
        "and subject_id = :a",
        u=seed["user_id"],
        a=str(alert.id),
    )
    assert raised == 1, "the alert and its audit row are one transaction (rule 6)"


async def test_a_stop_hit_writes_its_alert_with_the_net_rupees(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    cid = await _fill(live, seed)
    await _stop_out(live)

    net = await value(
        conn,
        "select realised_paise - fees_paise - gst_paise - funding_paise from positions "
        "where user_id = :u",
        u=seed["user_id"],
    )
    hits = [r for r in await _alerts(conn, seed) if r.kind == "stop_or_target_hit"]
    assert len(hits) == 1
    hit = hits[0]
    assert hit.ignores_quiet_hours is True
    assert hit.deep_link == f"/orders/{cid}/why"
    assert hit.payload["exit_reason"] == "stop"
    assert hit.payload["net_paise"] == net < 0
    assert format_paise(Paise(net)) in hit.body


async def test_quiet_hours_hold_the_filled_alert_but_not_the_stop_hit(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """N2: held, not dropped - and a stop hit is not a matter of preference."""
    # START is 15:00 IST; a window around it.
    await conn.execute(
        text(
            "insert into user_preferences (user_id, quiet_start, quiet_end) "
            "values (:u, '14:00', '16:00')"
        ),
        {"u": seed["user_id"]},
    )
    await _fill(live, seed)
    await _stop_out(live)

    held = {r.kind: r.held for r in await _alerts(conn, seed)}
    assert held == {"order_filled": True, "stop_or_target_hit": False}


async def test_the_same_alert_twice_is_one_row(
    conn: AsyncConnection, seed: dict[str, UUID], live: Live
) -> None:
    """A restart re-reads the venue's fills; the dedupe key keeps it one alert."""
    await _fill(live, seed)
    journal = PostgresJournal(conn, user_id=seed["user_id"])
    (first,) = await _alerts(conn, seed)
    again = await journal.raise_alert(
        kind="order_filled",
        title="again",
        body="again",
        deep_link=first.deep_link,
        dedupe_key=first.payload["dedupe_key"],
        payload={},
        critical=False,
        ignores_quiet_hours=False,
        at=START,
    )
    assert again is None
    assert len(await _alerts(conn, seed)) == 1
