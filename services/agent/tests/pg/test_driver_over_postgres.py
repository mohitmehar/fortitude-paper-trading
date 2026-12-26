"""The driver against a real database: the enumeration is the system role's, the rest is not."""

from __future__ import annotations

from typing import Any, Literal

from agent_pg_support import Trader, Urls  # type: ignore[import-not-found]

from fortitude_agent.config import AgentConfig
from fortitude_agent.driver import AgentDriver
from fortitude_agent.ports import RiskDecision, RosterReading
from fortitude_agent.store.db import AgentDb
from fortitude_agent.store.roster import SystemRoster
from fortitude_agent.wiring import PgConnections, UtcClock, runtime_factory


def test_the_system_roster_lists_the_active_user_and_counts_the_rest(
    system_db: AgentDb, fresh_trader: Trader
) -> None:
    reading = SystemRoster(system_db).read()
    assert fresh_trader.user_id in reading.user_ids
    assert fresh_trader.other_user_id not in reading.user_ids  # no agent, nothing to run


def test_the_agent_role_cannot_enumerate_users(agent_db: AgentDb, fresh_trader: Trader) -> None:
    """The reason the roster is a system read: scoped to one user, the agent role sees only him."""
    assert SystemRoster(agent_db).read().user_ids == ()  # no scope set: forced RLS shows nothing
    scoped = agent_db.all("select user_id::text as u from agents", (), user_id=fresh_trader.user_id)
    assert {r["u"] for r in scoped} == {fresh_trader.user_id}


async def test_a_tick_over_postgres_runs_the_user_and_calls_no_model(
    urls: Urls, system_db: AgentDb, fresh_trader: Trader
) -> None:
    cfg = AgentConfig(anthropic_api_key="recorded-run-key-not-real")
    me = fresh_trader.user_id

    class OnlyMe:
        """The real roster, narrowed to the test's user (the shared test database holds many)."""

        def read(self) -> RosterReading:
            full = SystemRoster(system_db).read()
            assert me in full.user_ids
            return RosterReading((me,), full.paused_agents)

    class Gate:
        def check(self, row: dict[str, Any], phase: Literal["card_build"]) -> RiskDecision:
            raise AssertionError("the gate is only reached when the model proposes something")

    clock = UtcClock()
    factory = runtime_factory(cfg, PgConnections(urls.agent, urls.system), clock, Gate(), None)
    driver = AgentDriver(cfg, OnlyMe(), factory, clock, risk_gate_supplied=True)
    # No transport exists, so a model call would abstain "not_configured"; the seeded world
    # has no trigger, so the re-check must stop at "no_trigger" before any call.
    report = await driver.tick()
    assert report.errors == []
    assert [(r.slot, r.reason, r.model_called) for r in report.runs] == [
        ("recheck", "no_trigger", False)
    ]
    again = await driver.tick()  # same quarter hour: the unique slot_key says it is done
    assert again.runs == [] and again.replayed == 1
