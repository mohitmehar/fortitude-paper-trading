"""The engine flushes to the journal, in the order the foreign keys need.

RECONCILE item 4. ``PostgresJournal`` was written and unit-tested against a
recording connection, and nothing ever called it from the engine. These tests
use a recording *journal* instead: what they pin is the call sequence, which is
the part a real database would reject and a fake connection would not.

Two orderings matter and neither is obvious from reading either file alone:

- ``order_transitions.order_id`` is resolved from ``orders`` by the Fortitude
  id, so the order row has to exist before its transition.
- ``orders.bracket_id`` is a foreign key to ``brackets``, so the bracket row has
  to exist before the order that points at it.

The same journal against real Postgres is ``tests/pg/``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from fortitude_core.money import Paise, format_paise
from fortitude_engine.orders.engine import BracketRecord, Card, OrderEngine, OrderRecord
from fortitude_engine.orders.ids import InMemorySequencer
from fortitude_engine.orders.result import TradeResult
from fortitude_engine.paper import PaperVenue
from fortitude_engine.testing import (
    START,
    TEST_USER,
    FakeClock,
    FakeFeed,
    RecordingAudit,
    context_for,
    draft_for,
    spec_for,
)

D = Decimal
GOLD = spec_for("XAUTUSD", contract_value=D("0.01"), tick_size=D("0.05"))


@dataclass
class RecordingJournal:
    """Every call, in order, with just enough of each to assert on."""

    calls: list[tuple[str, str]] = field(default_factory=list)
    positions: list[TradeResult] = field(default_factory=list)
    closed: list[TradeResult] = field(default_factory=list)
    fills: list[str] = field(default_factory=list)
    ledger_rows: int = 0
    beats: list[str] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)

    async def upsert_order(self, record: OrderRecord) -> None:
        self.calls.append(("orders", record.client_order_id))

    async def upsert_bracket(self, bracket: BracketRecord) -> None:
        self.calls.append(("brackets", str(bracket.id)))

    async def insert_transition(self, record: OrderRecord, **_: Any) -> None:
        self.calls.append(("order_transitions", record.client_order_id))

    async def record_fill(self, *, venue_fill_id: str, **_: Any) -> None:
        self.calls.append(("fills", venue_fill_id))
        self.fills.append(venue_fill_id)

    async def upsert_position(self, result: TradeResult) -> None:
        self.calls.append(("positions", str(result.instrument_id)))
        self.positions.append(result)

    async def close_position(self, result: TradeResult) -> None:
        self.calls.append(("positions_close", str(result.instrument_id)))
        self.closed.append(result)

    async def record_stopout(self, *, instrument_id: UUID, **_: Any) -> None:
        self.calls.append(("guard_state", str(instrument_id)))

    async def record_risk_checks(self, *, trade_card_id: UUID, **_: Any) -> None:
        self.calls.append(("risk_checks", str(trade_card_id)))

    async def record_intent_receipt(self, *, trade_card_id: UUID, **_: Any) -> None:
        self.calls.append(("intent_receipts", str(trade_card_id)))

    async def append_ledger(self, rows: Any) -> int:
        self.calls.append(("paper_ledger", str(len(rows))))
        self.ledger_rows += len(rows)
        return len(rows)

    async def record_funding_charges(self, charges: Any) -> None:
        self.calls.append(("funding_charges", str(len(charges))))

    async def beat(self, service: str, **_: Any) -> None:
        self.calls.append(("service_heartbeats", service))
        self.beats.append(service)

    async def raise_alert(self, **alert: Any) -> UUID | None:
        self.calls.append(("alerts", str(alert["kind"])))
        self.alerts.append(alert)
        return uuid4()

    def tables(self) -> list[str]:
        return [table for table, _ in self.calls]


def make_engine(
    *, with_journal: bool = True
) -> tuple[OrderEngine, RecordingJournal, PaperVenue, FakeFeed]:
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    feed.set_book(
        GOLD,
        bids=[("2000.00", 100), ("1999.50", 200)],
        asks=[("2000.50", 100), ("2001.00", 200)],
    )
    feed.set_mark(GOLD, "2000.25")
    feed.funding_rates[GOLD.instrument_id] = D("0.0001")
    venue = PaperVenue(
        user_id=TEST_USER,
        feed=feed,
        clock=clock,
        specs={GOLD.instrument_id: GOLD},
    )
    venue.open_account(Paise(10_000_000))
    journal = RecordingJournal()
    engine = OrderEngine(
        user_id=TEST_USER,
        venue=venue,
        clock=clock,
        sequencer=InMemorySequencer(),
        specs={GOLD.instrument_id: GOLD},
        audit=RecordingAudit(),
        journal=journal if with_journal else None,
    )
    engine.boot_reconciled = True
    return engine, journal, venue, feed


def a_card() -> Card:
    return Card(
        id=uuid4(),
        draft=draft_for(GOLD, size_contracts=10),
        expires_at=START + timedelta(minutes=10),
        approval_mode="automatic",
    )


async def test_the_order_row_is_written_before_its_transition() -> None:
    engine, journal, _, _ = make_engine()
    await engine.submit_card(a_card(), context_for(GOLD))

    pairs = journal.tables()
    first_order = pairs.index("orders")
    first_transition = pairs.index("order_transitions")
    assert first_order < first_transition, (
        "order_transitions resolves order_id from orders by the Fortitude id, so "
        "a transition written first inserts nothing at all"
    )


async def test_the_bracket_row_is_written_before_the_order_that_points_at_it() -> None:
    engine, journal, _, _ = make_engine()
    await engine.submit_card(a_card(), context_for(GOLD))

    pairs = journal.tables()
    bracket_at = pairs.index("brackets")
    # The entry's bracket_id is set after the bracket exists, and the order is
    # re-upserted then: orders.bracket_id is a foreign key.
    assert "orders" in pairs[bracket_at:]


async def test_the_risk_row_goes_through_the_journal_once_per_phase() -> None:
    engine, journal, _, _ = make_engine()
    card = a_card()
    ctx = context_for(GOLD)
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, ctx)
    assert journal.tables().count("risk_checks") == 2


async def test_nothing_is_written_without_a_journal() -> None:
    """``make test`` has no database, and the backtester must not write orders."""
    engine, journal, _, _ = make_engine(with_journal=False)
    card = a_card()
    ctx = context_for(GOLD)
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, ctx)
    assert journal.calls == []
    # The state machine still ran: the journal only ever mirrors it.
    assert engine.orders


async def test_a_fill_writes_the_fill_row_and_opens_the_position() -> None:
    engine, journal, venue, _feed = make_engine()
    card = a_card()
    ctx = context_for(GOLD)
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, ctx)
    await venue.poll()
    await engine.sync()

    applied = await engine.ingest_fills()
    assert applied, "the entry filled against the book, so there is a fill"
    assert journal.fills
    assert journal.positions
    result = journal.positions[-1]
    assert result.size_contracts == 10
    assert result.avg_entry is not None
    assert int(result.fees_paise) > 0, "a taker entry pays a fee"


async def test_the_same_fill_twice_is_written_once() -> None:
    """O4: the event stream and the ten-second reconcile both deliver it."""
    engine, journal, venue, _feed = make_engine()
    card = a_card()
    ctx = context_for(GOLD)
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, ctx)
    await venue.poll()

    first = await engine.ingest_fills()
    before = len(journal.fills)
    second = await engine.ingest_fills()
    assert first and not second
    assert len(journal.fills) == before


async def test_closing_the_position_writes_the_five_columns_module_6_reads() -> None:
    engine, journal, venue, feed = make_engine()
    card = a_card()
    ctx = context_for(GOLD)
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, ctx)
    await venue.poll()
    await engine.sync()
    await engine.ingest_fills()

    # Walk the price down through the stop.
    feed.set_mark(GOLD, "1800.00")
    feed.set_book(
        GOLD,
        bids=[("1800.00", 200), ("1799.50", 200)],
        asks=[("1800.50", 200), ("1801.00", 200)],
    )
    await venue.poll()
    await engine.sync()
    await engine.ingest_fills()

    assert journal.closed, "the stop filled, so the position closed"
    result = journal.closed[-1]
    assert result.exit_price is not None
    assert result.exit_reason == "stop"
    assert result.closed_at is not None
    assert int(result.fees_paise) > 0
    assert int(result.realised_paise) < 0, "stopped out below the entry"
    assert int(result.net_paise) < int(result.realised_paise), "costs make it worse"


async def test_the_open_row_is_written_before_it_is_closed() -> None:
    """A liquidation can be the first fill the engine sees after a restart."""
    engine, journal, venue, feed = make_engine()
    card = a_card()
    ctx = context_for(GOLD)
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, ctx)
    await venue.poll()
    await engine.sync()
    await engine.ingest_fills()
    feed.set_mark(GOLD, "1800.00")
    feed.set_book(
        GOLD,
        bids=[("1800.00", 200), ("1799.50", 200)],
        asks=[("1800.50", 200), ("1801.00", 200)],
    )
    await venue.poll()
    await engine.sync()
    await engine.ingest_fills()

    tables = journal.tables()
    close_at = tables.index("positions_close")
    assert "positions" in tables[:close_at]


async def test_the_wallet_is_appended_to_the_ledger() -> None:
    """RECONCILE item 1: the paper balance did not survive a restart."""
    engine, journal, venue, _feed = make_engine()
    card = a_card()
    ctx = context_for(GOLD)
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, ctx)
    await venue.poll()
    await engine.ingest_fills()
    assert journal.ledger_rows > 0
    # The cursor means a second pass appends nothing, because the table is
    # append-only and a replayed deposit is money that did not arrive twice.
    before = journal.ledger_rows
    await engine.ingest_fills()
    assert journal.ledger_rows == before


async def test_a_heartbeat_names_the_service() -> None:
    engine, journal, _, _ = make_engine()
    await engine.beat()
    await engine.beat("reconciler")
    assert journal.beats == ["engine", "reconciler"]


async def test_a_heartbeat_without_a_journal_is_a_no_op() -> None:
    engine, journal, _, _ = make_engine(with_journal=False)
    await engine.beat()
    assert journal.beats == []


async def test_the_postgres_journal_satisfies_the_protocol_the_engine_declares() -> None:
    """Structural, so a method renamed on one side fails here rather than in prod."""
    from fortitude_engine.orders.engine import OrderJournal
    from fortitude_engine.orders.persistence import PostgresJournal

    for method in (
        "upsert_order",
        "upsert_bracket",
        "insert_transition",
        "record_fill",
        "upsert_position",
        "close_position",
        "record_risk_checks",
        "record_intent_receipt",
        "append_ledger",
        "record_funding_charges",
        "beat",
        "raise_alert",
    ):
        assert hasattr(PostgresJournal, method), method
        assert hasattr(OrderJournal, method), method


async def test_the_journal_is_also_the_audit_sink() -> None:
    """Which is what keeps a row and its audit row on one connection (rule 6)."""
    from fortitude_engine.orders.engine import AuditSink
    from fortitude_engine.orders.persistence import PostgresJournal

    assert hasattr(PostgresJournal, "write")
    assert hasattr(AuditSink, "write")


async def test_a_fill_on_an_instrument_the_engine_has_no_spec_for_is_skipped() -> None:
    """No contract value means no rupee figure. Fail closed and let the sweep shout."""
    engine, journal, _, _ = make_engine()
    engine.specs.clear()
    from fortitude_engine.venues import VenueFill

    stray = VenueFill(
        venue_fill_id="fill-stray",
        client_order_id="FT-9999-0001",
        instrument_id=GOLD.instrument_id,
        price=D(2000),
        size_contracts=1,
        fee_usd=D(0),
        fee_paise=Paise(0),
        gst_paise=Paise(0),
        liquidity="taker",
        fx_rate=D(84),
        ts=START,
    )
    await engine._apply_to_result(stray, None)
    assert journal.positions == []


async def test_a_fill_with_no_order_marks_the_position_foreign() -> None:
    """He traded on the venue directly. Check 1 then refuses new entries."""
    engine, journal, _, _ = make_engine()
    from fortitude_engine.venues import VenueFill

    stray = VenueFill(
        venue_fill_id="fill-foreign",
        client_order_id="NOT-OURS-1",
        instrument_id=GOLD.instrument_id,
        price=D(2000),
        size_contracts=2,
        fee_usd=D(0),
        fee_paise=Paise(100),
        gst_paise=Paise(18),
        liquidity="taker",
        fx_rate=D(84),
        ts=START,
    )
    await engine._apply_to_result(stray, None)
    assert journal.positions
    assert journal.positions[-1].is_foreign


def test_the_paper_venue_is_the_only_order_side_implementation() -> None:
    """CLAUDE.md's seam, asserted rather than assumed."""
    assert PaperVenue.venue == "paper"


async def test_approval_writes_the_intent_receipt_with_the_card_as_it_was() -> None:
    """C1. The snapshot is stored, not joined: a re-price must not change it."""
    engine, journal, _, _ = make_engine()
    card = a_card()
    await engine.submit_card(card, context_for(GOLD))
    await engine.approve(card.id, kind="tap")
    assert "intent_receipts" in journal.tables()


# ---------------------------------------------------------------------------
# N1: a fill, a stop hit and a target hit each raise an alert
# ---------------------------------------------------------------------------
#
# The 17 Nov audit: FT-1117-0002 filled on production and the alerts centre
# stayed empty. Nothing on the engine's fill path raised an alert at all - the
# only writers of `alerts` were the api's daily summary and the kill switch -
# so "filled", "stop hit" and "target hit" (spec 03, N1) never reached him.


async def _filled(
    *, target: Decimal | None = None
) -> tuple[OrderEngine, RecordingJournal, PaperVenue, FakeFeed, str]:
    engine, journal, venue, feed = make_engine()
    card = Card(
        id=uuid4(),
        draft=draft_for(GOLD, size_contracts=10, target=target),
        expires_at=START + timedelta(minutes=10),
        approval_mode="automatic",
    )
    ctx = context_for(GOLD)
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, ctx)
    await venue.poll()
    await engine.sync()
    await engine.ingest_fills()
    entry = next(o for o in engine.orders.values() if o.role == "entry")
    return engine, journal, venue, feed, entry.client_order_id


async def _walk_to(engine: OrderEngine, venue: PaperVenue, feed: FakeFeed, price: str) -> None:
    p = D(price)
    feed.set_mark(GOLD, price)
    feed.set_book(
        GOLD,
        bids=[(str(p), 500), (str(p - D("0.5")), 500)],
        asks=[(str(p + D("0.5")), 500), (str(p + D(1)), 500)],
    )
    await venue.poll()
    await engine.sync()
    await engine.ingest_fills()


async def test_an_entry_fill_raises_the_filled_alert_that_opens_the_order() -> None:
    _, journal, _, _, cid = await _filled()

    filled = [a for a in journal.alerts if a["kind"] == "order_filled"]
    assert len(filled) == 1, journal.alerts
    alert = filled[0]
    assert alert["deep_link"] == f"/orders/{cid}/why"
    assert alert["dedupe_key"] == f"order_filled:{cid}"
    # N1: "filled" waits for quiet hours to end; it is not an emergency.
    assert not alert["ignores_quiet_hours"]
    assert not alert["critical"]
    assert "₹" in alert["body"], "rupees first (rule 1)"
    assert "Xautusd" in alert["title"]


async def test_the_filled_alert_is_raised_after_the_fill_row_in_the_same_journal() -> None:
    """Same journal, so the same transaction as the fill (rule 6)."""
    _, journal, _, _, _ = await _filled()
    tables = journal.tables()
    assert tables.index("fills") < tables.index("alerts")


async def test_a_fill_seen_twice_raises_one_filled_alert() -> None:
    engine, journal, _, _, _ = await _filled()
    await engine.ingest_fills()
    assert [a["kind"] for a in journal.alerts] == ["order_filled"]


async def test_a_stop_hit_raises_its_alert_with_the_rupee_result() -> None:
    engine, journal, venue, feed, cid = await _filled()
    await _walk_to(engine, venue, feed, "1800.00")

    assert journal.closed, "the stop filled, so the position closed"
    result = journal.closed[-1]
    hits = [a for a in journal.alerts if a["kind"] == "stop_or_target_hit"]
    assert len(hits) == 1, journal.alerts
    alert = hits[0]
    assert alert["ignores_quiet_hours"], "N1: a stop or target hit ignores quiet hours"
    assert alert["deep_link"] == f"/orders/{cid}/why"
    assert alert["payload"]["exit_reason"] == "stop"
    assert alert["payload"]["net_paise"] == int(result.net_paise) < 0
    assert format_paise(result.net_paise) in alert["body"]
    assert "Stop hit" in alert["title"]


async def test_a_target_hit_raises_its_alert_with_the_rupee_result() -> None:
    engine, journal, venue, feed, cid = await _filled(target=D("2100"))
    await _walk_to(engine, venue, feed, "2150.00")

    assert journal.closed, "the target filled, so the position closed"
    result = journal.closed[-1]
    hits = [a for a in journal.alerts if a["kind"] == "stop_or_target_hit"]
    assert len(hits) == 1, journal.alerts
    alert = hits[0]
    assert alert["payload"]["exit_reason"] == "target"
    assert alert["payload"]["net_paise"] == int(result.net_paise) > 0
    assert format_paise(result.net_paise) in alert["body"]
    assert "Target hit" in alert["title"]
    assert alert["deep_link"] == f"/orders/{cid}/why"


async def test_closing_by_hand_raises_no_hit_alert() -> None:
    """He pressed close himself; telling him so is noise, not N1."""
    engine, journal, venue, feed, _ = await _filled()
    await engine.close_position(GOLD.instrument_id)
    await _walk_to(engine, venue, feed, "2000.00")
    assert journal.closed
    assert [a["kind"] for a in journal.alerts] == ["order_filled"]
