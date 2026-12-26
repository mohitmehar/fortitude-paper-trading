"""Assemble a ``Deps`` for one user from Postgres.

Two connections, and only two. The agent role (``DATABASE_URL_AGENT``) does
everything the loop does. The system role (``DATABASE_URL_SYSTEM``) is used for
exactly one statement, the ``ai_costs`` upsert (``spend.SystemCostWriter``), because
the agent role may read its spend row but not write it (0028).

The risk gate is not built here and has no default: it is the engine's risk checks,
injected by whoever runs the loop (``ports.RiskGate``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fortitude_agent.config import AgentConfig
from fortitude_agent.driver import AgentDriver, RuntimeFactory, UserRuntime
from fortitude_agent.gateway import Gateway
from fortitude_agent.ports import Clock, RiskGate
from fortitude_agent.runner import AgentRunner, Deps
from fortitude_agent.store.account import PgAccountView
from fortitude_agent.store.calls import PgCallRecorder
from fortitude_agent.store.capabilities import missing
from fortitude_agent.store.cards import PgCardStore
from fortitude_agent.store.db import AgentDb
from fortitude_agent.store.directory import PgAgentDirectory
from fortitude_agent.store.market import PgMarketView
from fortitude_agent.store.readonly import PortsReadOnlyData
from fortitude_agent.store.roster import SystemRoster
from fortitude_agent.store.runs import PgRunStore
from fortitude_agent.store.sinks import PgAlertSink, PgEventSink
from fortitude_agent.store.spend import PgCostLedger, PgCostReader, SystemCostWriter
from fortitude_agent.store.world import PgWorldView
from fortitude_agent.tools import build_registry
from fortitude_agent.transport import AnthropicTransport, Transport
from fortitude_core.timeutil import utc_now


class SchemaNotReady(RuntimeError):
    """The database lacks the 0028 schema. Raised at start-up, never mid-run."""


@dataclass(frozen=True, slots=True)
class PgConnections:
    agent_url: str
    system_url: str

    def __post_init__(self) -> None:
        if not self.agent_url or not self.system_url:
            raise ValueError(
                "DATABASE_URL_AGENT and DATABASE_URL_SYSTEM are both needed: the second is "
                "used only to record spend in ai_costs, which the agent role cannot write"
            )


def check_schema(agent_db: AgentDb) -> None:
    absent = missing(agent_db)
    if absent:
        raise SchemaNotReady(f"the database is missing: {', '.join(absent)} (migration 0028)")


def build_deps(
    cfg: AgentConfig,
    urls: PgConnections,
    user_id: str,
    clock: Clock,
    gate: RiskGate,
    transport: Transport | None,
) -> Deps:
    db = AgentDb(urls.agent_url)
    check_schema(db)
    ledger = PgCostLedger(PgCostReader(db), SystemCostWriter(AgentDb(urls.system_url)))
    alerts = PgAlertSink(db)
    market = PgMarketView(db, clock, cfg)
    account = PgAccountView(db, user_id, clock, cfg)
    world = PgWorldView(db)
    gateway = Gateway(cfg, transport, PgCallRecorder(db), ledger, alerts)
    return Deps(
        cfg=cfg,
        clock=clock,
        market=market,
        account=account,
        world=world,
        gate=gate,
        cards=PgCardStore(db, user_id),
        runs=PgRunStore(db, user_id),
        events=PgEventSink(db, user_id),
        alerts=alerts,
        gateway=gateway,
        tools=build_registry(PortsReadOnlyData(market, account, world, user_id, clock)),
    )


# ---------------------------------------------------------------------------
# The driver: who to run (system role) and how to run one user (agent role)
# ---------------------------------------------------------------------------
class UtcClock:
    def now(self) -> datetime:
        return utc_now()


def runtime_factory(
    cfg: AgentConfig,
    urls: PgConnections,
    clock: Clock,
    gate: RiskGate | None,
    transport: Transport | None,
) -> RuntimeFactory:
    """Build one user's runtime from a user id. Agent connection only, scoped to that id."""

    def build(user_id: str) -> UserRuntime:
        if gate is None:
            raise RuntimeError("no risk gate: a runtime is never built without one")
        deps = build_deps(cfg, urls, user_id, clock, gate, transport)
        directory = PgAgentDirectory(AgentDb(urls.agent_url))
        return UserRuntime(AgentRunner(deps), deps, directory.agents_for)

    return build


def build_driver(
    cfg: AgentConfig,
    urls: PgConnections,
    *,
    gate: RiskGate | None,
    transport: Transport | None = None,
    clock: Clock | None = None,
) -> AgentDriver:
    """The roster reads as ``fortitude_system``; every run after it is ``fortitude_agent``."""
    the_clock = clock or UtcClock()
    if transport is None and cfg.gateway_ready:
        transport = AnthropicTransport(cfg)
    return AgentDriver(
        cfg,
        SystemRoster(AgentDb(urls.system_url)),
        runtime_factory(cfg, urls, the_clock, gate, transport),
        the_clock,
        risk_gate_supplied=gate is not None,
    )
