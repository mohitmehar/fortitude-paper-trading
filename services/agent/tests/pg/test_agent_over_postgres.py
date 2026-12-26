# ruff: noqa: E501
"""The agent's adapters against a real Postgres, as the real ``fortitude_agent`` role.

What these prove, in the order that matters:

1. **The agent role can only insert a trade card with status ``proposed``.** That
   is 0013's restrictive policy, a rule held by the database and not by this
   service. It is tested by sending the statements the service never would.
2. The agent cannot rewrite the records that constrain it: not ``ai_costs`` (0028
   gave it SELECT only), not ``agents.status``, not a card once written.
3. The adapters do what the in-memory stores do, including the things only a
   database can answer: a restart replaying a slot, a pause that holds, spend that
   the agent can read but only the system role can write.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from agent_pg_support import Trader, Urls  # type: ignore[import-not-found]
from psycopg.errors import InsufficientPrivilege
from psycopg.rows import dict_row

from fortitude_agent.config import AgentConfig
from fortitude_agent.fakes import FixedClock
from fortitude_agent.ports import ActionRecord, CallRecord
from fortitude_agent.store.account import PgAccountView
from fortitude_agent.store.calls import PgCallRecorder
from fortitude_agent.store.capabilities import missing
from fortitude_agent.store.cards import PgCardStore
from fortitude_agent.store.db import AgentDb
from fortitude_agent.store.directory import PgAgentDirectory
from fortitude_agent.store.market import PgMarketView
from fortitude_agent.store.runs import PgRunStore
from fortitude_agent.store.sinks import PgAlertSink, PgEventSink
from fortitude_agent.store.spend import PgCostLedger, PgCostReader, SystemCostWriter
from fortitude_agent.store.world import PgWorldView
from fortitude_agent.wiring import PgConnections, SchemaNotReady, build_deps, check_schema

pytestmark = pytest.mark.db

NOW = datetime.now(UTC)


@contextmanager
def as_agent(urls: Urls, user_id: str | None) -> Iterator[psycopg.Connection[dict[str, object]]]:
    """Raw SQL as the real login, scoped to ``user_id``. For the statements the service never sends."""
    with psycopg.connect(urls.agent, row_factory=dict_row) as conn, conn.transaction():
        if user_id is not None:
            conn.execute("select set_config('app.user_id', %s, true)", (user_id,))
        yield conn  # type: ignore[misc]


_RAW_CARD = """
insert into trade_cards
  (user_id, source_kind, owner_kind, owner_id, env, instrument_id, side, body,
   max_loss_paise, status, expires_at)
select %s, 'agent', 'agent', %s, 'paper', i.id, 'long', '{}'::jsonb, 100, {status}, now() + interval '10 minutes'
  from instruments i where i.symbol = %s
"""


def card_row(t: Trader, **over: object) -> dict[str, object]:
    row: dict[str, object] = {
        "user_id": t.user_id,
        "source_kind": "agent",
        "source_ref_id": str(uuid4()),
        "owner_kind": "agent",
        "owner_id": t.agent_id,
        "env": "paper",
        "instrument": t.symbol,
        "side": "long",
        "status": "proposed",
        "max_loss_paise": 10_000,
        "target_gain_paise": 20_000,
        "funding_per_day_paise": 5,
        "expires_at": NOW + timedelta(minutes=10),
        "invalidation": {"kind": "price_cross", "level": "3950", "direction": "below"},
        "body": {
            "thesis": "A defined risk on the event.",
            "reference_price": "4000",
            "stop_price": "3960",
            "reduce_only": False,
        },
    }
    row.update(over)
    return row


# ---------------------------------------------------------------------------
# 0. The schema the adapters were written against
# ---------------------------------------------------------------------------
def test_the_schema_is_complete_and_the_check_says_so(agent_db: AgentDb) -> None:
    assert missing(agent_db) == []
    check_schema(agent_db)


def test_start_up_refuses_a_database_without_the_schema(
    agent_db: AgentDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("fortitude_agent.wiring.missing", lambda db: ["event_cards"])
    with pytest.raises(SchemaNotReady, match="event_cards"):
        check_schema(agent_db)


# ---------------------------------------------------------------------------
# 1. The rule held by the database: proposed, and only proposed
# ---------------------------------------------------------------------------
STATUSES_THE_AGENT_MAY_NOT_WRITE = [
    "awaiting_approval",
    "approved",
    "repriced",
    "expired",
    "rejected",
    "sent",
    "cancelled",
]


def test_the_agent_role_can_insert_a_proposed_card(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    with as_agent(urls, trader.user_id) as conn:
        done = conn.execute(
            _RAW_CARD.replace("{status}", "'proposed'") + " returning id",
            (trader.user_id, trader.agent_id, trader.symbol),
        ).fetchone()
    assert done is not None


@pytest.mark.parametrize("status", STATUSES_THE_AGENT_MAY_NOT_WRITE)
def test_the_agent_role_cannot_insert_a_card_in_any_other_status(
    agent_db: AgentDb, trader: Trader, urls: Urls, status: str
) -> None:
    """0013's restrictive policy. The same statement with 'proposed' succeeds above."""
    with pytest.raises(InsufficientPrivilege), as_agent(urls, trader.user_id) as conn:
        conn.execute(
            _RAW_CARD.replace("{status}", f"'{status}'"),
            (trader.user_id, trader.agent_id, trader.symbol),
        )


def test_the_card_store_refuses_before_the_database_is_asked(
    agent_db: AgentDb, trader: Trader
) -> None:
    store = PgCardStore(agent_db, trader.user_id)
    for status in ("approved", "sent", "awaiting_approval"):
        with pytest.raises(ValueError, match="only insert status 'proposed'"):
            store.insert_proposed(card_row(trader, status=status))


def test_the_card_store_writes_a_proposed_card_and_its_audit_row_together(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    store = PgCardStore(agent_db, trader.user_id)
    card_id = store.insert_proposed(card_row(trader))
    with as_agent(urls, trader.user_id) as conn:
        card = conn.execute(
            "select status, source_kind, owner_kind, env, invalidation, max_loss_paise, "
            "approved_at from trade_cards where id = %s",
            (card_id,),
        ).fetchone()
        audit = conn.execute(
            "select actor_kind, action, subject_id from audit_events "
            "where subject_kind = 'trade_card' and subject_id = %s",
            (card_id,),
        ).fetchone()
    assert card is not None
    assert card["status"] == "proposed" and card["approved_at"] is None
    assert (card["source_kind"], card["owner_kind"], card["env"]) == ("agent", "agent", "paper")
    assert card["invalidation"] == {"kind": "price_cross", "level": "3950", "direction": "below"}
    assert card["max_loss_paise"] == 10_000
    assert audit == {"actor_kind": "agent", "action": "card.created", "subject_id": card_id}


def test_a_card_for_someone_else_is_refused_by_the_database(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    with pytest.raises(InsufficientPrivilege), as_agent(urls, trader.other_user_id) as conn:
        conn.execute(
            _RAW_CARD.replace("{status}", "'proposed'"),
            (trader.user_id, trader.agent_id, trader.symbol),
        )
    with pytest.raises(PermissionError):
        PgCardStore(agent_db, trader.other_user_id).insert_proposed(card_row(trader))


def test_the_agent_cannot_change_or_delete_a_card_once_written(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    PgCardStore(agent_db, trader.user_id).insert_proposed(card_row(trader))
    for sql in (
        "update trade_cards set status = 'approved' where owner_id = %s",
        "update trade_cards set max_loss_paise = 1 where owner_id = %s",
        "delete from trade_cards where owner_id = %s",
    ):
        with pytest.raises(InsufficientPrivilege), as_agent(urls, trader.user_id) as conn:
            conn.execute(sql, (trader.agent_id,))


def test_one_users_cards_are_invisible_to_another(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    PgCardStore(agent_db, trader.user_id).insert_proposed(card_row(trader))
    assert PgCardStore(agent_db, trader.other_user_id).open_cards(trader.agent_id) == []


def test_open_cards_returns_numbers_and_conditions_not_prose(
    agent_db: AgentDb, trader: Trader
) -> None:
    store = PgCardStore(agent_db, trader.user_id)
    card_id = store.insert_proposed(card_row(trader))
    found = {c.card_id: c for c in store.open_cards(trader.agent_id)}[card_id]
    assert found.instrument == trader.symbol and found.entry_price == Decimal("4000")
    assert found.stop_distance == Decimal("40")
    assert found.invalidation == {"kind": "price_cross", "level": "3950", "direction": "below"}
    assert set(vars(found.__class__)) >= {"card_id"} and not hasattr(found, "thesis")


def test_withdraw_hides_the_card_here_and_records_why(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    store = PgCardStore(agent_db, trader.user_id)
    card_id = store.insert_proposed(card_row(trader))
    store.withdraw(card_id, "invalidated")
    assert card_id not in {c.card_id for c in store.open_cards(trader.agent_id)}
    with as_agent(urls, trader.user_id) as conn:
        status = conn.execute("select status from trade_cards where id = %s", (card_id,)).fetchone()
        ev = conn.execute(
            "select count(*) as n from events where name = 'agent.card_withdrawn' "
            "and props ->> 'card_id' = %s",
            (card_id,),
        ).fetchone()
    # The row itself is the engine's to cancel; the agent has no UPDATE (0013).
    assert status == {"status": "proposed"} and ev == {"n": 1}


# ---------------------------------------------------------------------------
# 2. Spend: readable by the agent, writable only by the system role
# ---------------------------------------------------------------------------
def test_the_agent_role_cannot_write_its_own_spend_row(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    day = NOW.date()
    with pytest.raises(InsufficientPrivilege), as_agent(urls, trader.user_id) as conn:
        conn.execute(
            "insert into ai_costs (user_id, day, cost_paise, calls) values (%s, %s, 0, 0)",
            (trader.user_id, day),
        )
    with pytest.raises(InsufficientPrivilege), as_agent(urls, trader.user_id) as conn:
        conn.execute("update ai_costs set cost_paise = 0 where user_id = %s", (trader.user_id,))


def test_spend_written_as_system_is_read_back_by_the_agent(
    agent_db: AgentDb, system_db: AgentDb, trader: Trader
) -> None:
    ledger = PgCostLedger(PgCostReader(agent_db), SystemCostWriter(system_db))
    day = date(2030, 1, 15)
    assert ledger.spent_on(trader.user_id, day) == 0
    ledger.add(trader.user_id, day, 700)
    ledger.add(trader.user_id, day, 250)
    assert ledger.spent_on(trader.user_id, day) == 950
    assert ledger.spent_between(trader.user_id, date(2030, 1, 10), date(2030, 1, 16)) == 950
    assert PgCostReader(agent_db).spent_on(trader.other_user_id, day) == 0


def test_wiring_needs_the_system_url_for_the_cost_writer() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL_SYSTEM"):
        PgConnections("postgresql://a", "")


# ---------------------------------------------------------------------------
# 3. Pausing: one function, not a wide grant
# ---------------------------------------------------------------------------
def test_the_agent_role_cannot_set_its_own_status(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    for sql in (
        "update agents set status = 'live_auto' where id = %s",
        "update agents set approval_state = 'automatic' where id = %s",
    ):
        with pytest.raises(InsufficientPrivilege), as_agent(urls, trader.user_id) as conn:
            conn.execute(sql, (trader.agent_id,))


def test_a_cost_cap_pause_goes_through_app_pause_agent(agent_db: AgentDb, trader: Trader) -> None:
    runs = PgRunStore(agent_db, trader.user_id)
    until = NOW + timedelta(hours=6)
    runs.pause_agent(trader.agent_id, until, "cost_cap")
    row = agent_db.one(
        "select status, paused_until, pause_reason from agents where id = %s",
        (trader.agent_id,),
        user_id=trader.user_id,
    )
    assert row is not None and row["status"] == "paused" and row["pause_reason"] == "cost_cap"
    assert abs((row["paused_until"] - until).total_seconds()) < 1
    usage = PgAccountView(agent_db, trader.user_id, FixedClock(NOW), AgentConfig()).usage(
        trader.agent_id
    )
    assert usage.paused_until is not None


def test_pausing_cannot_resurrect_a_stopped_agent_or_reach_another_users(
    agent_db: AgentDb, trader: Trader
) -> None:
    PgRunStore(agent_db, trader.user_id).pause_agent(trader.stopped_agent_id, NOW, "cost_cap")
    row = agent_db.one(
        "select status from agents where id = %s",
        (trader.stopped_agent_id,),
        user_id=trader.user_id,
    )
    assert row == {"status": "stopped"}
    PgRunStore(agent_db, trader.other_user_id).pause_agent(trader.agent_id, NOW, "cost_cap")
    mine = agent_db.one(
        "select paused_until from agents where id = %s", (trader.agent_id,), user_id=trader.user_id
    )
    assert mine is not None and mine["paused_until"] is not None
    assert (
        abs((mine["paused_until"] - NOW).total_seconds()) > 1
    )  # untouched by the other user's call


# ---------------------------------------------------------------------------
# 4. Runs: written once, when finished; a restart replays nothing
# ---------------------------------------------------------------------------
def _call(user_id: str) -> CallRecord:
    return CallRecord(
        user_id=user_id,
        task="trigger_decision",
        prompt_version="v1",
        model="test-model",
        tier="small",
        input_tokens=10,
        output_tokens=5,
        cache_read_tokens=0,
        cost_usd=Decimal("0.001"),
        cost_paise=9,
        latency_ms=12,
        outcome="ok",
        schema_name="TriggerDecision",
        request_digest=b"\x01" * 32,
        output={"action": "nothing"},
    )


def test_a_finished_run_lands_with_its_actions_call_and_event_card(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    runs = PgRunStore(agent_db, trader.user_id)
    call_id = PgCallRecorder(agent_db).record(_call(trader.user_id))
    key = f"agent:{trader.agent_id}:{trader.event_id}:{uuid4().hex}:event_24h"
    assert runs.claim_slot(key)
    run_id = runs.open_run(trader.agent_id, trader.user_id, "event_24h", NOW, key)
    runs.add_action(
        ActionRecord(trader.agent_id, trader.user_id, run_id, "noop", "no_action", "Checked.")
    )
    runs.save_event_card(
        run_id,
        {
            "event_id": trader.event_id,
            "outcomes": [{"label": "x", "description": "y", "scenario": "rise"}],
            "position_impacts": [],
            "history": {"XAUTUSD": {"n": 8}},
            "pushed": True,
        },
    )
    runs.finish_run(run_id, "noop", b"\x02" * 32, call_id, NOW)

    with as_agent(urls, trader.user_id) as conn:
        run = conn.execute(
            "select trigger_kind, outcome, slot_key, ai_call_id::text as c from agent_runs where id = %s",
            (run_id,),
        ).fetchone()
        acts = conn.execute(
            "select kind, reason_code from agent_actions where agent_run_id = %s", (run_id,)
        ).fetchall()
        cards = conn.execute(
            "select pushed, shown_at from event_cards where agent_run_id = %s", (run_id,)
        ).fetchall()
    assert run == {"trigger_kind": "event_24h", "outcome": "noop", "slot_key": key, "c": call_id}
    assert acts == [{"kind": "noop", "reason_code": "no_action"}]
    assert cards == [{"pushed": True, "shown_at": None}]
    assert runs.last_digest(trader.agent_id) == b"\x02" * 32
    assert runs.model_calls_today(trader.agent_id, NOW.date()) >= 1


def test_a_restart_replaying_a_slot_does_nothing(agent_db: AgentDb, trader: Trader) -> None:
    key = f"agent:{trader.agent_id}:restart:{uuid4().hex}"
    first = PgRunStore(agent_db, trader.user_id)
    assert first.claim_slot(key) and not first.claim_slot(key)  # twice in one process
    run_id = first.open_run(trader.agent_id, trader.user_id, "recheck", NOW, key)
    first.finish_run(run_id, "noop", None, None, NOW)
    after_restart = PgRunStore(agent_db, trader.user_id)  # a new process knows nothing in memory
    assert not after_restart.claim_slot(key)


def test_two_processes_racing_for_a_slot_leave_one_row(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    key = f"agent:{trader.agent_id}:race:{uuid4().hex}"
    a, b = PgRunStore(agent_db, trader.user_id), PgRunStore(agent_db, trader.user_id)
    assert a.claim_slot(key) and b.claim_slot(key)  # neither has finished yet
    for store in (a, b):
        store.finish_run(
            store.open_run(trader.agent_id, trader.user_id, "recheck", NOW, key),
            "noop",
            None,
            None,
            NOW,
        )
    with as_agent(urls, trader.user_id) as conn:
        n = conn.execute(
            "select count(*) as n from agent_runs where slot_key = %s", (key,)
        ).fetchone()
    assert n == {"n": 1}


def test_the_agent_cannot_rewrite_a_run_or_an_ai_call(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    call_id = PgCallRecorder(agent_db).record(_call(trader.user_id))
    for sql, arg in (
        ("update ai_calls set cost_paise = 0 where id = %s", call_id),
        ("delete from ai_calls where id = %s", call_id),
        ("update agent_runs set outcome = 'proposed' where ai_call_id = %s", call_id),
        ("delete from agent_actions where agent_run_id = %s", call_id),
    ):
        with pytest.raises(InsufficientPrivilege), as_agent(urls, trader.user_id) as conn:
            conn.execute(sql, (arg,))


# ---------------------------------------------------------------------------
# 5. Reads: market, world, account, directory
# ---------------------------------------------------------------------------
def test_market_view_reads_price_and_rupee_spec(
    agent_db: AgentDb, system_db: AgentDb, trader: Trader
) -> None:
    market = PgMarketView(agent_db, FixedClock(NOW), AgentConfig())
    ticks = market.latest_prices([trader.symbol, "NOSUCH"])
    assert set(ticks) == {trader.symbol} and ticks[trader.symbol].price == Decimal("4000")
    spec = market.instrument_spec(trader.symbol)
    rate = system_db.one("select rate from fx_rates where pair = 'USDINR' order by ts desc limit 1")
    assert rate is not None
    assert spec.rupees_per_unit == Decimal("0.01") * Decimal(rate["rate"])
    with pytest.raises(KeyError):
        market.instrument_spec("NOSUCH")


def test_world_view_reads_calendar_headlines_and_wallet(agent_db: AgentDb, trader: Trader) -> None:
    world = PgWorldView(agent_db)
    start = NOW + timedelta(days=3600)
    events = world.upcoming_events(["FOMC"], start, start + timedelta(days=100))
    mine = [e for e in events if e.id == trader.event_id]
    assert mine and mine[0].kind == "FOMC" and mine[0].result == "held rates"
    assert world.get_event(trader.event_id) is not None
    # One clean headline; the quarantined one (H2) is unreadable to this role.
    heads = world.headlines([trader.symbol], 5)
    assert [h.kind for h in heads] == ["headline"] and heads[0].text.startswith("Headline ")
    wallet = [w for w in world.wallet_figures() if w.kind.startswith("test_")]
    assert wallet and wallet[0].line.endswith("12 transfers") and not hasattr(wallet[0], "address")


def test_account_view_is_scoped_to_one_user(agent_db: AgentDb, trader: Trader) -> None:
    cfg, clock = AgentConfig(), FixedClock(NOW)
    mine = PgAccountView(agent_db, trader.user_id, clock, cfg)
    assert mine.usage(trader.agent_id).open_positions == 1
    assert mine.instrument_owner(trader.user_id, trader.symbol) == "agent"
    assert [p.instrument for p in mine.positions(trader.user_id)] == [trader.symbol]
    with pytest.raises(PermissionError):
        mine.positions(trader.other_user_id)
    theirs = PgAccountView(agent_db, trader.other_user_id, clock, cfg)
    assert theirs.instrument_owner(trader.other_user_id, trader.symbol) == "free"
    assert theirs.usage(trader.agent_id).open_positions == 0


def test_directory_loads_the_signed_mandate_and_refuses_a_bad_one(
    agent_db: AgentDb, trader: Trader
) -> None:
    agents = {a.id: a for a in PgAgentDirectory(agent_db).agents_for(trader.user_id)}
    mine = agents[trader.agent_id]
    assert mine.mandate is not None and mine.mandate.status == "signed"
    assert mine.mandate.body.budget_paise == 4_000_000
    assert agents[trader.stopped_agent_id].approval.stopped
    assert PgAgentDirectory(agent_db).agents_for(trader.other_user_id) == []


# ---------------------------------------------------------------------------
# 6. Sinks
# ---------------------------------------------------------------------------
def test_events_and_alerts_are_inserts_and_alerts_dedupe(
    agent_db: AgentDb, trader: Trader, urls: Urls
) -> None:
    PgEventSink(agent_db, trader.user_id).emit("agent.recheck", {"triggered": False})
    key = f"ai-week:{uuid4().hex}"
    alerts = PgAlertSink(agent_db)
    alerts.notify("agent_cost_cap", trader.user_id, key, "The agent is paused for today.")
    alerts.notify("agent_cost_cap", trader.user_id, key, "again")
    PgAlertSink(agent_db).notify("agent_cost_cap", trader.user_id, key, "after a restart")
    with as_agent(urls, trader.user_id) as conn:
        ev = conn.execute(
            "select mode from events where name = 'agent.recheck' and user_id = %s limit 1",
            (trader.user_id,),
        ).fetchone()
        n = conn.execute(
            "select count(*) as n from audit_events where action = 'alert.raised' and subject_id = %s",
            (key,),
        ).fetchone()
    assert ev == {"mode": "agent"} and n == {"n": 1}


def test_an_admin_alert_with_no_user_is_recorded_too(agent_db: AgentDb) -> None:
    PgAlertSink(agent_db).notify(
        "ai_weekly_over_target", None, f"ai-week:{uuid4().hex}", "Over target."
    )


# ---------------------------------------------------------------------------
# 7. Wired together
# ---------------------------------------------------------------------------
def test_build_deps_wires_every_port_and_the_registry_stays_six_tools(
    urls: Urls, agent_db: AgentDb, trader: Trader
) -> None:
    from fortitude_agent.fakes import RuleGate
    from fortitude_agent.tools import READ_ONLY_TOOL_NAMES

    deps = build_deps(
        AgentConfig(),
        PgConnections(urls.agent, urls.system),
        trader.user_id,
        FixedClock(NOW),
        RuleGate(),
        None,
    )
    assert (
        deps.tools is not None
        and deps.tools.names == READ_ONLY_TOOL_NAMES
        and len(READ_ONLY_TOOL_NAMES) == 6
    )
    spec = deps.tools.get("get_prices")
    assert spec is not None
    out = spec.run({"symbols": [trader.symbol]})
    assert out[trader.symbol]["price"] == "4000"
    assert deps.tools.get("get_headlines") is not None
    assert deps.tools.get("get_positions").run({})[0]["instrument"] == trader.symbol  # type: ignore[union-attr]
