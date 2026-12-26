"""The journal writes each row, and its audit row, on the caller's connection.

No database here (``make test`` runs without one): the connection is a double
that records the statements and their parameters. What is being asserted is the
thing that matters about this module — that the audit row goes out on the **same
connection** as the change, in the same call, with no commit of its own.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from fortitude_core.money import Paise
from fortitude_engine.orders.engine import BracketRecord, OrderRecord
from fortitude_engine.orders.persistence import ENV, PostgresJournal
from fortitude_engine.risk import check
from fortitude_engine.testing import START, TEST_USER, context_for, draft_for, spec_for

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"))


class FakeResult:
    def scalar_one(self) -> int:
        return 1


class FakeConnection:
    """Records every statement. Has no commit, on purpose."""

    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: Any = None) -> FakeResult:
        self.statements.append((str(statement), dict(params or {})))
        return FakeResult()

    def tables(self) -> list[str]:
        out = []
        for sql, _ in self.statements:
            lowered = sql.lower()
            for verb in ("insert into ", "update "):
                if verb in lowered:
                    tail = lowered.split(verb, 1)[1].strip()
                    out.append(tail.split()[0].strip("("))
                    break
        return out


def journal() -> tuple[PostgresJournal, FakeConnection]:
    conn = FakeConnection()
    return PostgresJournal(conn, user_id=TEST_USER), conn  # type: ignore[arg-type]


def record() -> OrderRecord:
    return OrderRecord(
        client_order_id="FT-1124-0047",
        user_id=TEST_USER,
        trade_card_id=uuid4(),
        instrument_id=GOLD.instrument_id,
        role="entry",
        side="long",
        order_type="limit",
        size_contracts=3,
        leverage=D(3),
        limit_price=D("2002.50"),
        state="sent",
        created_at=START,
        sent_at=START,
    )


async def test_an_order_row_carries_env_and_the_fortitude_id() -> None:
    writer, conn = journal()
    await writer.upsert_order(record())
    sql, params = conn.statements[0]
    assert "insert into orders" in sql
    assert params["client_order_id"] == "FT-1124-0047"
    assert params["env"] == ENV == "paper"
    assert params["leverage"] == D(3)


async def test_an_order_row_is_an_upsert_on_the_fortitude_id() -> None:
    writer, conn = journal()
    await writer.upsert_order(record())
    sql, _ = conn.statements[0]
    # R12: re-sending the same id must never create a second row either.
    assert "on conflict (client_order_id) do update" in sql


async def test_a_transition_writes_the_row_and_the_audit_row_together() -> None:
    writer, conn = journal()
    await writer.record_transition(
        record(), from_state="approved", to_state="sent", cause="card", at=START
    )
    assert conn.tables() == ["order_transitions", "audit_events"]
    assert len(conn.statements) == 2
    audit_params = conn.statements[1][1]
    assert audit_params["action"] == "order.transition"
    assert audit_params["subject_id"] == "FT-1124-0047"


async def test_a_transition_resolves_the_order_uuid_rather_than_asking_for_it() -> None:
    writer, conn = journal()
    await writer.record_transition(
        record(), from_state=None, to_state="checked", cause="card", at=START
    )
    sql, params = conn.statements[0]
    assert "from orders o" in sql
    assert params["client_order_id"] == "FT-1124-0047"


async def test_risk_checks_store_every_verdict_and_the_digest() -> None:
    writer, conn = journal()
    decision = check(draft_for(GOLD), context_for(GOLD, stopped=True), "pre_send")
    card_id = uuid4()
    await writer.record_risk_checks(trade_card_id=card_id, decision=decision)

    assert conn.tables() == ["risk_checks", "audit_events"]
    _, params = conn.statements[0]
    assert params["phase"] == "pre_send"
    assert params["passed"] is False
    assert params["intent_digest"] == decision.intent_digest
    assert "STOPPED" in params["results"]
    assert params["engine_version"] == decision.engine_version


async def test_risk_checks_let_the_database_fill_written_by() -> None:
    writer, conn = journal()
    decision = check(draft_for(GOLD), context_for(GOLD), "card_build")
    await writer.record_risk_checks(trade_card_id=uuid4(), decision=decision)
    sql, params = conn.statements[0]
    # `written_by` is the one claim the application cannot forge, so it is not
    # in the insert at all.
    assert "written_by" not in sql
    assert "written_by" not in params


async def test_a_bracket_row_links_the_three_orders_by_their_fortitude_ids() -> None:
    writer, conn = journal()
    bracket = BracketRecord(
        id=uuid4(),
        user_id=TEST_USER,
        entry_client_order_id="FT-1124-0047",
        stop_client_order_id="FT-1124-0047-S",
        target_client_order_id="FT-1124-0047-T",
        status="stop_confirmed",
        stop_qty=3,
        stop_confirmed_at=START + timedelta(seconds=1),
    )
    await writer.upsert_bracket(bracket)
    sql, params = conn.statements[0]
    assert "insert into brackets" in sql
    assert params["entry_cid"] == "FT-1124-0047"
    assert params["stop_cid"] == "FT-1124-0047-S"
    assert params["status"] == "stop_confirmed"


async def test_an_intent_receipt_stores_the_snapshot_and_its_hash() -> None:
    writer, conn = journal()
    card_id = uuid4()
    snapshot = {"entry": "2000", "stop": "1900", "max_loss_paise": 50_000}
    await writer.record_intent_receipt(
        trade_card_id=card_id,
        card_snapshot=snapshot,
        user_words="buy gold, risk 500",
        approval_kind="tap",
        approval_ref=None,
        order_ids=[],
    )
    assert conn.tables() == ["intent_receipts", "audit_events"]
    _, params = conn.statements[0]
    assert params["user_words"] == "buy gold, risk 500"
    assert len(params["card_hash"]) == 32  # sha256 digest bytes
    assert params["approval_kind"] == "tap"


async def test_a_stop_out_adds_to_the_trading_days_row() -> None:
    writer, conn = journal()
    await writer.record_stopout(instrument_id=GOLD.instrument_id, at=START, counts=2)
    sql, params = conn.statements[0]
    assert "on conflict (user_id, instrument_id, trading_day)" in sql
    assert "guard_state.stopouts_today + excluded.stopouts_today" in sql
    assert params["trading_day"] == START.date()
    assert params["counts"] == 2


async def test_engaging_a_kill_switch_writes_both_rows() -> None:
    writer, conn = journal()
    await writer.engage_kill_switch(
        scope="user", scope_id=None, reason="user_pressed_stop", at=START
    )
    assert conn.tables() == ["kill_switches", "audit_events"]
    assert conn.statements[1][1]["action"] == "kill.engaged"


async def test_a_global_kill_switch_has_no_user_id() -> None:
    writer, conn = journal()
    await writer.engage_kill_switch(scope="global", scope_id=None, reason="admin", at=START)
    # kill_switches_global_has_no_user: (scope = 'global') = (user_id is null).
    assert conn.statements[0][1]["user_id"] is None


async def test_releasing_a_kill_switch_writes_both_rows() -> None:
    writer, conn = journal()
    await writer.release_kill_switch(scope="user", scope_id=None, at=START)
    assert conn.tables() == ["kill_switches", "audit_events"]
    assert conn.statements[1][1]["action"] == "kill.released"


async def test_a_forced_close_is_stored_as_a_forced_fill() -> None:
    """0022 widened ``fills.liquidity`` to allow it, so the workaround is gone.

    It used to be stored as ``taker`` with the real value in the audit row,
    which meant "how many forced closes has he had" could not be answered from
    ``fills`` — and K2 counts a forced close as **two** stop-outs, so that is a
    question the revenge guard needs answered.
    """
    writer, conn = journal()
    await writer.record_fill(
        client_order_id="FT-1124-0047-S",
        venue_fill_id="fill-00000001",
        price=D("1610.45"),
        size_contracts=3,
        fee_usd=D(0),
        fee_paise=Paise(0),
        gst_paise=Paise(0),
        liquidity="forced",
        fx_rate=D("84"),
        ts=START,
    )
    _, params = conn.statements[0]
    assert params["liquidity"] == "forced"
    assert params["fx_rate"] == D("84")
    assert params["gst_paise"] == 0
    assert params["env"] == ENV


async def test_a_fill_with_no_fx_rate_is_refused() -> None:
    """The column is nullable; a *new* fill without one is not.

    0022 left ``fills.fx_rate`` nullable so that fills seeded before it stayed
    valid. A fill written now without a rate is a rupee figure nobody can
    recompute from the row, which is the whole reason the rate is frozen on it.
    """
    writer, _ = journal()
    with pytest.raises(ValueError, match="fx_rate"):
        await writer.record_fill(
            client_order_id="FT-1124-0047",
            venue_fill_id="fill-00000003",
            price=D("2000.50"),
            size_contracts=1,
            fee_usd=D("0.01"),
            fee_paise=Paise(84),
            gst_paise=Paise(15),
            liquidity="taker",
            fx_rate=None,
            ts=START,
        )


async def test_a_fill_is_idempotent_on_the_venue_fill_id() -> None:
    writer, conn = journal()
    await writer.record_fill(
        client_order_id="FT-1124-0047",
        venue_fill_id="fill-00000002",
        price=D("2000.50"),
        size_contracts=1,
        fee_usd=D("0.01"),
        fee_paise=Paise(84),
        gst_paise=Paise(15),
        liquidity="taker",
        fx_rate=D("84"),
        ts=START,
    )
    sql, _ = conn.statements[0]
    # Replaying the stream or a reconcile must not double-count a fill.
    assert "on conflict (venue_fill_id) do nothing" in sql


async def test_the_journal_has_no_way_to_commit() -> None:
    writer, conn = journal()
    assert not hasattr(writer, "commit")
    # The connection double has none either, so a commit here would be a crash
    # in the test rather than a silent split transaction in production.
    assert not hasattr(conn, "commit")


async def test_a_secret_in_an_audit_payload_is_refused_not_redacted() -> None:
    writer, _ = journal()
    from fortitude_core.audit import SecretInAuditPayload

    with pytest.raises(SecretInAuditPayload):
        await writer.write(
            action="order.transition",
            subject_kind="order",
            subject_id="FT-1124-0047",
            inputs={"api_key": "sk_live_000000000000000000000000"},
            payload={},
        )
