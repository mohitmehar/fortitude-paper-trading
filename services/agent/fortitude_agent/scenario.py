"""A small, fully seeded world: used by the tests and by the offline evals.

One trader, one agent with a signed mandate on gold and silver, a seeded FOMC
a day away, and eight past FOMC reactions per instrument. Every piece is an
in-memory fake; the model is a ``ScriptedTransport`` that plays back a recorded
reply. Nothing here is imported by the service itself at run time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fortitude_agent.approval import ApprovalState, start
from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import (
    CalendarEvent,
    InstrumentSpec,
    PastMove,
    Position,
    UntrustedItem,
)
from fortitude_agent.fakes import (
    FakeAccount,
    FakeMarket,
    FakeWorld,
    FixedClock,
    ListAlerts,
    ListEvents,
    MemoryCards,
    MemoryLedger,
    MemoryRecorder,
    MemoryRuns,
    RuleGate,
)
from fortitude_agent.gateway import Gateway
from fortitude_agent.mandate import MandateRecord
from fortitude_agent.runner import AgentRecord, AgentRunner, Deps
from fortitude_agent.schemas import MandateBody
from fortitude_agent.transport import ModelResponse, ScriptedTransport, submit_response

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)  # a Tuesday, 17:30 IST
USER = "user-1"
AGENT = "agent-1"

SPECS = {
    "XAUTUSD": InstrumentSpec(
        "XAUTUSD", Decimal("0.088"), 1, Decimal("0.012"), Decimal("0.0001"), 8
    ),
    "SLVONUSD": InstrumentSpec(
        "SLVONUSD", Decimal("8.8"), 1, Decimal("0.02"), Decimal("0.0001"), 8
    ),
    "OILUSD": InstrumentSpec("OILUSD", Decimal("0.88"), 1, Decimal("0.02"), None, 8),
    "QQQX": InstrumentSpec("QQQX", Decimal("0.88"), 1, Decimal("0.012"), None, 8),
}
PRICES = {
    "XAUTUSD": Decimal("4100"),
    "SLVONUSD": Decimal("52"),
    "OILUSD": Decimal("72"),
    "QQQX": Decimal("520"),
}


def default_body(**over: Any) -> MandateBody:
    base: dict[str, Any] = {
        "instruments": ("XAUTUSD", "SLVONUSD"),
        "event_types": ("FOMC", "CPI"),
        "budget_paise": 4_000_000,  # Rs 40,000
        "max_leverage": Decimal("5"),
    }
    base.update(over)
    return MandateBody(**base)


def signed_mandate(
    body: MandateBody | None = None, *, at: datetime = NOW - timedelta(days=1)
) -> MandateRecord:
    return MandateRecord(
        id="m-1",
        user_id=USER,
        agent_id=AGENT,
        version=1,
        body=body or default_body(),
        status="signed",
        signed_at=at,
        signed_via="app_tap",
        expires_at=at + timedelta(days=14),
    )


def good_reply(**proposal_over: Any) -> dict[str, Any]:
    proposal: dict[str, Any] = {
        "kind": "trade",
        "instrument": "XAUTUSD",
        "side": "long",
        "stop_distance": "40",
        "target_distance": "80",
        "thesis": "Past CPI and FOMC days have often moved gold sharply; take a defined risk.",
        "case_for": "Gold has reacted strongly on past event days.",
        "case_against": "A quiet print could leave gold flat and the stop could still be hit.",
        "invalidation": {"kind": "price_cross", "level": "4050", "direction": "below"},
    }
    proposal.update(proposal_over)
    return {
        "outcomes": [
            {
                "label": "Hawkish tone",
                "description": "Rates stay high for longer and gold may soften.",
                "scenario": "fall",
            },
            {
                "label": "Softer tone",
                "description": "The tone eases and gold may firm up.",
                "scenario": "rise",
            },
        ],
        "proposal": proposal,
    }


def nothing_reply() -> dict[str, Any]:
    reply = good_reply()
    reply["proposal"] = {"kind": "nothing"}
    return reply


@dataclass(slots=True)
class Scenario:
    cfg: AgentConfig
    clock: FixedClock
    market: FakeMarket
    account: FakeAccount
    world: FakeWorld
    gate: RuleGate
    cards: MemoryCards
    runs: MemoryRuns
    events: ListEvents
    alerts: ListAlerts
    recorder: MemoryRecorder
    ledger: MemoryLedger
    transport: ScriptedTransport
    agent: AgentRecord
    runner: AgentRunner
    event: CalendarEvent
    extra: dict[str, Any] = field(default_factory=dict)


def make(
    *,
    replies: list[ModelResponse | Exception] | None = None,
    body: MandateBody | None = None,
    mandate: MandateRecord | None = None,
    cfg: AgentConfig | None = None,
    api_key: str = "test-key-not-real",
    positions: list[Position] | None = None,
    event_kind: str = "FOMC",
    news: list[UntrustedItem] | None = None,
    approval: ApprovalState | None = None,
) -> Scenario:
    config = cfg or AgentConfig(anthropic_api_key=api_key)
    clock = FixedClock(NOW)
    market = FakeMarket(clock, prices=dict(PRICES), specs=dict(SPECS), us_open=True)
    for sym in ("XAUTUSD", "SLVONUSD"):
        market.moves[sym] = [
            PastMove(f"past-{i}", NOW - timedelta(days=45 * (9 - i)), Decimal(m))
            for i, m in enumerate(
                ["0.012", "-0.008", "0.020", "-0.015", "0.006", "-0.010", "0.018", "-0.004"], 1
            )
        ]
    account = FakeAccount(held=list(positions or []))
    event = CalendarEvent(
        "evt-fomc",
        event_kind,
        NOW + timedelta(hours=24),
        ("XAUTUSD", "SLVONUSD"),
        "FOMC rate decision",
    )
    world = FakeWorld(
        events={event.id: event},
        news=news or [UntrustedItem("headline", "Fed officials meet Wednesday", "wire")],
    )
    gate, cards, runs = RuleGate(), MemoryCards(), MemoryRuns(account=account)
    events, alerts, recorder, ledger = ListEvents(), ListAlerts(), MemoryRecorder(), MemoryLedger()
    transport = ScriptedTransport.of(*(replies or []))
    gateway = Gateway(config, transport, recorder, ledger, alerts)
    agent = AgentRecord(
        AGENT,
        USER,
        "paper",
        mandate or signed_mandate(body),
        approval or start(NOW - timedelta(days=1)),
    )
    runner = AgentRunner(
        Deps(config, clock, market, account, world, gate, cards, runs, events, alerts, gateway)
    )
    return Scenario(
        config,
        clock,
        market,
        account,
        world,
        gate,
        cards,
        runs,
        events,
        alerts,
        recorder,
        ledger,
        transport,
        agent,
        runner,
        event,
    )


def reply_of(payload: dict[str, Any], **kw: int) -> ModelResponse:
    return submit_response(payload, **kw)
