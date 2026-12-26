"""The driver: who runs, when, and what it says when it does nothing.

All in memory, against recorded replies. No model call, no database.
"""

from __future__ import annotations

import asyncio
import pathlib
from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

import structlog

from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import Position
from fortitude_agent.driver import (
    REASONS,
    AgentDriver,
    UserRuntime,
    explain,
    needs_attention,
)
from fortitude_agent.ports import RosterReading
from fortitude_agent.scenario import USER, Scenario, good_reply, make, nothing_reply, reply_of
from fortitude_agent.scheduler import event_slots


@dataclass
class FakeRoster:
    user_ids: tuple[str, ...] = (USER,)
    paused: int = 0
    boom: Exception | None = None
    reads: int = 0

    def read(self) -> RosterReading:
        self.reads += 1
        if self.boom:
            raise self.boom
        return RosterReading(self.user_ids, self.paused)


@dataclass
class Built:
    """Records which user ids the factory was asked for: the only thing the roster hands over."""

    sc: Scenario
    asked: list[str] = field(default_factory=list)

    def __call__(self, user_id: str) -> UserRuntime:
        self.asked.append(user_id)
        return UserRuntime(self.sc.runner, self.sc.runner._d, lambda _u: [self.sc.agent])


def driver_for(
    sc: Scenario, *, roster: FakeRoster | None = None, gate: bool = True
) -> tuple[AgentDriver, Built, FakeRoster]:
    r = roster or FakeRoster()
    built = Built(sc)
    return AgentDriver(sc.cfg, r, built, sc.clock, risk_gate_supplied=gate), built, r


def quiet(**kw: Any) -> Scenario:
    """The seeded world, with the clock between the two slots so only the re-check is due."""
    sc = make(**kw)
    sc.clock.at = sc.event.ts - timedelta(hours=12)
    return sc


def at_slot(sc: Scenario, index: int) -> None:
    """Move the clock to a slot's time: 24 h or 2 h before the seeded event."""
    sc.clock.at = event_slots("agent-1", sc.event, sc.cfg)[index].run_at + timedelta(minutes=1)


# ---------------------------------------------------------------- schedule
async def test_the_t24_slot_runs_once_and_is_not_replayed_by_the_next_tick() -> None:
    sc = quiet(replies=[reply_of(good_reply())])
    at_slot(sc, 0)
    driver, _, _ = driver_for(sc)
    first = await driver.tick()
    slots = [r for r in first.runs if r.slot == "event_24h"]
    assert len(slots) == 1 and slots[0].outcome == "proposed" and slots[0].model_called
    second = await driver.tick()
    assert not [r for r in second.runs if r.slot == "event_24h"]
    assert second.replayed >= 1  # the claimed slot key refused it
    assert len(sc.cards.rows) == 1


async def test_a_restart_with_a_fresh_driver_does_not_repeat_a_slot() -> None:
    sc = quiet(replies=[reply_of(good_reply()), reply_of(good_reply())])
    at_slot(sc, 0)
    await driver_for(sc)[0].tick()
    again = await driver_for(sc)[0].tick()  # new process, same run store
    assert not [r for r in again.runs if r.slot == "event_24h"]
    assert len(sc.cards.rows) == 1


async def test_both_slots_fire_at_their_own_times_and_not_before() -> None:
    sc = quiet(replies=[reply_of(nothing_reply()), reply_of(nothing_reply())])
    driver, _, _ = driver_for(sc)
    early = await driver.tick()  # 24 h ahead of the event, but not yet T-24h + lateness window
    sc.clock.at = sc.event.ts - timedelta(hours=30)
    assert not [r for r in (await driver.tick()).runs if r.slot.startswith("event")]
    assert not [r for r in early.runs if r.slot == "event_2h"]
    at_slot(sc, 1)
    slots = [r.slot for r in (await driver.tick()).runs]
    assert "event_2h" in slots and "event_24h" not in slots


async def test_a_slot_the_driver_slept_through_is_not_run_late() -> None:
    sc = quiet(replies=[reply_of(good_reply())])
    sc.clock.at = sc.event.ts - timedelta(hours=24) + timedelta(hours=3)
    report = await driver_for(sc)[0].tick()
    assert not [r for r in report.runs if r.slot == "event_24h"]
    assert sc.transport.seen == []


async def test_recheck_runs_once_a_quarter_hour_and_calls_no_model_without_a_trigger() -> None:
    sc = quiet()
    driver, _, _ = driver_for(sc)
    first = await driver.tick()
    assert [(r.slot, r.reason, r.model_called) for r in first.runs] == [
        ("recheck", "no_trigger", False)
    ]
    again = await driver.tick()  # same quarter hour
    assert again.runs == [] and again.replayed == 1
    sc.clock.advance(minutes=15)
    third = await driver.tick()
    assert [r.slot for r in third.runs] == ["recheck"]
    assert sc.transport.seen == []


async def test_a_trigger_calls_the_model_and_the_daily_cap_then_says_so() -> None:
    cfg = replace(AgentConfig(anthropic_api_key="k"), max_trigger_calls_per_day=1)
    sc = quiet(cfg=cfg, replies=[reply_of({"action": "nothing"})] * 3)
    sc.market.before["XAUTUSD"] = sc.market.prices["XAUTUSD"] / 2
    driver, _, _ = driver_for(sc)
    first = await driver.tick()
    assert first.runs[0].model_called and first.runs[0].reason == "nothing"
    sc.market.before["XAUTUSD"] = sc.market.prices["XAUTUSD"] / 3
    sc.clock.advance(minutes=15)
    second = await driver.tick()
    assert second.runs[0].reason == "daily_cap" and not second.runs[0].model_called
    assert "6" not in explain("daily_cap") or "cap" in explain("daily_cap")
    assert len(sc.transport.seen) == 1


async def test_a_stale_price_stops_the_recheck_and_the_report_says_which_rule() -> None:
    held = Position(
        "XAUTUSD",
        "long",
        100,
        Decimal("4000"),
        Decimal("4100"),
        Decimal("3960"),
        "agent",
        Decimal("0.088"),
    )
    sc = quiet(positions=[held])
    sc.market.ages = {"XAUTUSD": 120}
    sc.market.before["XAUTUSD"] = sc.market.prices["XAUTUSD"] / 2
    report = await driver_for(sc)[0].tick()
    assert [(r.reason, r.model_called) for r in report.runs] == [("stale_price", False)]
    assert sc.transport.seen == []


# ---------------------------------------------------------------- the two scopes
async def test_the_factory_is_handed_only_a_user_id_from_the_roster() -> None:
    sc = quiet()
    roster = FakeRoster(user_ids=(USER,))
    driver, built, _ = driver_for(sc, roster=roster)
    await driver.tick()
    await driver.tick()
    assert built.asked == [USER]  # built once, from nothing but the id, then reused


async def test_a_user_who_leaves_the_roster_is_dropped_and_not_run() -> None:
    sc = quiet()
    roster = FakeRoster()
    driver, built, _ = driver_for(sc, roster=roster)
    await driver.tick()
    roster.user_ids = ()
    report = await driver.tick()
    assert report.runs == [] and "no_active_agents" in report.held_back
    roster.user_ids = (USER,)
    await driver.tick()
    assert built.asked == [USER, USER]  # rebuilt: nothing carried over


async def test_one_users_failure_does_not_stop_the_next() -> None:
    sc = quiet()
    built = Built(sc)

    def factory(user_id: str) -> UserRuntime:
        if user_id == "bad":
            raise RuntimeError("schema missing")
        return built(user_id)

    driver = AgentDriver(
        sc.cfg, FakeRoster(("bad", USER)), factory, sc.clock, risk_gate_supplied=True
    )
    report = await driver.tick()
    assert [r.slot for r in report.runs] == ["recheck"]
    assert report.errors and "bad" in report.errors[0]


# ---------------------------------------------------------------- no gate, no key
async def test_without_a_risk_gate_nothing_runs_no_slot_is_claimed_and_no_model_is_called() -> None:
    sc = quiet(replies=[reply_of(good_reply())])
    at_slot(sc, 0)
    driver, built, _ = driver_for(sc, gate=False)
    report = await driver.tick()
    assert report.runs == [] and report.held_back == ["no_risk_gate"]
    assert built.asked == [] and sc.transport.seen == [] and sc.cards.rows == {}
    assert sc.runs.claimed == set()
    health = driver.health()
    assert health.state == "held_back" and "risk gate" in health.detail
    # the gate arriving later finds the slot unspent
    driver2, _, _ = driver_for(sc, gate=True)
    assert next(r.outcome for r in (await driver2.tick()).runs) == "proposed"


async def test_without_a_model_key_no_slot_is_consumed() -> None:
    sc = quiet(api_key="")
    at_slot(sc, 0)
    driver, _, _ = driver_for(sc)
    report = await driver.tick()
    assert report.held_back == ["model_off"] and report.runs == []
    assert sc.runs.claimed == set()
    assert driver.health().state == "held_back"


async def test_a_paused_or_unsigned_agent_is_skipped_with_a_reason_and_no_row() -> None:
    sc = quiet()
    sc.agent.status = "paused"
    report = await driver_for(sc)[0].tick()
    assert report.skipped == {"agent_not_active": 1} and report.runs == []
    assert sc.runs.runs == {}


# ---------------------------------------------------------------- observability
async def test_health_distinguishes_working_idle_and_stuck() -> None:
    sc = quiet()
    driver, _, roster = driver_for(sc)
    assert driver.health().state == "starting"
    await driver.tick()
    assert driver.health().state == "working"
    roster.user_ids = ()
    await driver.tick()
    assert driver.health().state == "no_active_agents"
    roster.boom = ConnectionError("db away")
    for _ in range(3):
        await driver.tick()
    stuck = driver.health()
    assert stuck.state == "stuck" and "ConnectionError" in stuck.detail
    roster.boom = None
    roster.user_ids = (USER,)
    await driver.tick()
    assert driver.health().state == "working"  # recovers by itself


async def test_silence_alone_turns_into_stuck() -> None:
    sc = quiet()
    driver, _, _ = driver_for(sc)
    await driver.tick()
    sc.clock.advance(minutes=10)
    assert driver.health().state == "stuck"


async def test_a_hung_pass_is_cut_off_and_counted() -> None:
    sc = quiet()
    cfg = replace(sc.cfg, tick_timeout_seconds=1, tick_seconds=1)
    stop = asyncio.Event()

    class Hang:
        def read(self) -> RosterReading:
            import time

            time.sleep(1.5)
            return RosterReading((USER,))

    driver = AgentDriver(cfg, Hang(), Built(sc), sc.clock, risk_gate_supplied=True)
    task = asyncio.create_task(driver.serve(stop))
    await asyncio.sleep(1.3)
    stop.set()
    await asyncio.wait_for(task, timeout=5)
    assert driver.failed_ticks_in_a_row >= 1 and "longer than" in driver.last_error


def test_every_reason_has_a_sentence_and_unknown_ones_are_flagged() -> None:
    assert all(explain(code) for code in REASONS)
    assert needs_attention("some_new_code") and not needs_attention("no_trigger")
    assert needs_attention("no_risk_gate") and needs_attention("daily_cap")


async def test_a_run_log_line_names_the_reason_and_never_carries_model_text() -> None:
    canary = "CANARY-9c1e-model-wrote-this"
    reply = good_reply()
    reply["proposal"]["thesis"] = f"{canary} gold event position with a defined stop and exit."
    reply["outcomes"][0]["description"] = f"{canary} tone stays firm and gold may soften."
    sc = quiet(replies=[reply_of(reply)])
    at_slot(sc, 0)
    driver, _, _ = driver_for(sc)
    with structlog.testing.capture_logs() as logs:
        report = await driver.tick()
        driver.heartbeat()
    assert canary in str(sc.cards.rows)  # stored for the trader to read
    assert canary not in str(logs) and canary not in repr(report)
    assert {"agent.run", "agent.heartbeat"} <= {entry["event"] for entry in logs}
    recheck = next(e for e in logs if e["event"] == "agent.run" and e["slot"] == "recheck")
    assert recheck["reason"] == "no_trigger" and "no trigger" in recheck["why"]


# ---------------------------------------------------------------- structure (rule 3)
PKG = pathlib.Path(__file__).resolve().parents[1] / "fortitude_agent"


def test_the_driver_is_not_reachable_from_the_model_path_or_the_store() -> None:
    import grimp

    graph = grimp.build_graph("fortitude_agent", cache_dir=None)
    for module in ("driver", "wiring", "__main__"):
        importers = graph.find_downstream_modules(f"fortitude_agent.{module}")
        assert not importers & {
            "fortitude_agent.prompts",
            "fortitude_agent.facts",
            "fortitude_agent.tools",
            "fortitude_agent.gateway",
            "fortitude_agent.transport",
            "fortitude_agent.screen",
            "fortitude_agent.wording",
            "fortitude_agent.schemas",
        }, module
    # and the driver imports no adapter and no engine
    assert not graph.find_modules_directly_imported_by("fortitude_agent.driver") & {
        m for m in graph.modules if m.startswith("fortitude_agent.store")
    }


def test_the_roster_reads_only_agents_and_returns_ids_and_counts() -> None:
    text = (PKG / "store" / "roster.py").read_text(encoding="utf-8").lower()
    assert "from agents" in text
    for forbidden in ("ai_calls", "agent_actions", "agent_runs", "insert", "update ", "delete"):
        assert forbidden not in text.split('"""', 2)[2], forbidden


def test_the_system_connection_is_used_by_exactly_the_roster_and_the_cost_writer() -> None:
    users = {
        p.name
        for p in PKG.rglob("*.py")
        if "system_url" in p.read_text(encoding="utf-8") or "system_db" in p.read_text("utf-8")
    }
    assert users == {"__main__.py", "roster.py", "spend.py", "wiring.py"}


def test_the_driver_has_no_automatic_path() -> None:
    """Q18: confirm-each for the whole beta. The driver neither mentions nor offers one."""
    text = (PKG / "driver.py").read_text(encoding="utf-8").lower()
    assert "automatic" not in text and "auto_approve" not in text
