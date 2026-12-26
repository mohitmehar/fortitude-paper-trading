"""What turns the loop: enumerate the users, then run each one under its own scope.

Two scopes, kept apart on purpose.

* **Which users** is a system-level read (``ports.Roster``; the Postgres one connects
  as ``fortitude_system``). It returns user ids and counts and nothing else.
* **Everything after that** runs as ``fortitude_agent`` scoped to one user: a
  ``UserRuntime`` is built *from a user id* by ``RuntimeFactory`` (see ``wiring``),
  and its ports only ever see that user.

This module imports no database code and no adapter, so it is on neither the model's
path nor the store's. It does not decide anything the runner decides. For each active
agent it asks two questions the schedule already answers:

1. Is an event slot (T-24 h, T-2 h) due? ``scheduler.event_slots`` and ``due``; the
   runner claims the slot key, so a replay or a second process gets ``None``.
2. Then the quarter-hour re-check. ``run_recheck`` claims its own key per quarter hour,
   so calling it every tick runs it once per quarter hour. It calls the model only
   when a trigger fires and ``triggers.may_call_model`` allows it (6 a day, a 60-minute
   gap per instrument, unchanged facts, stale price).

The driver never calls the gateway, the card store or the risk gate itself.

**No gate, no proposals.** The risk gate is the engine's and has no default. If none
was supplied the driver runs nothing at all, claims no slot, calls no model, and says
so on every tick; the service must not import the engine, so whoever composes the
process supplies the gate. Likewise with no model key: running a slot would consume
it for a card that cannot be written.

**What it logs.** Outcome words, reason codes and counts. Never a run's event card,
a reply or a reason text: those hold what the model wrote, and a test pins that a
canary in a stored reply never reaches the logs.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

import structlog

from fortitude_agent.config import AgentConfig
from fortitude_agent.ports import Clock, Roster
from fortitude_agent.runner import AgentRecord, AgentRunner, Deps, RunResult
from fortitude_agent.scheduler import PlannedSlot, due, event_slots

log = structlog.get_logger()

# ---------------------------------------------------------------------------
# Why a run did nothing, in words an operator can read. "ok" reasons are a healthy
# "nothing to do"; "attention" reasons mean something is holding the agent back.
# ---------------------------------------------------------------------------
Kind = Literal["ok", "attention"]
REASONS: dict[str, tuple[Kind, str]] = {
    "no_trigger": ("ok", "re-check: no trigger fired, model not called"),
    "same_facts": ("ok", "trigger fired but the facts are unchanged since the last call"),
    "instrument_gap": ("ok", "trigger fired but each instrument was asked about within 60 minutes"),
    "daily_cap": ("attention", "the daily cap on model re-check calls (6) is used up"),
    "stale_price": ("attention", "a price is older than 30 s, so no new entries"),
    "nothing": ("ok", "model asked: nothing to propose"),
    "nothing_to_do": ("ok", "model asked: nothing to propose"),
    "withdraw": ("ok", "an open card was withdrawn after new facts"),
    "withdrawn": ("ok", "an open card was withdrawn by code"),
    "event_moved": ("ok", "the event moved or was cancelled; the slot is outdated"),
    "not_in_mandate": ("ok", "the event is outside the mandate"),
    "proposed": ("ok", "a proposal was written as a card for confirmation"),
    "stopped": ("attention", "the agent is stopped"),
    "agent_paused": ("attention", "the agent is paused"),
    "mandate_unsigned": ("attention", "the mandate is not signed"),
    "mandate_expired": ("attention", "the mandate has ended"),
    "cost_cap": ("attention", "the AI spend cap is reached; the agent paused itself"),
    "not_configured": ("attention", "no model key is set"),
    "model_error": ("attention", "the model call failed"),
    "schema_invalid": ("attention", "the model reply failed its schema and was dropped"),
    "no_answer": ("attention", "the model gave no usable answer"),
    "wording": ("ok", "model text was held back by a wording rule"),
    "wording_blocked": ("ok", "model text was held back by a wording rule"),
    # driver-level
    "no_risk_gate": ("attention", "no risk gate is connected, so the agent proposes nothing"),
    "model_off": ("attention", "no model key is set, so no slot is run or consumed"),
    "agent_not_active": ("ok", "the agent is stopped, expired or paused; nothing to run"),
    "no_active_agents": ("ok", "no user has an active agent"),
}


def explain(code: str) -> str:
    """One plain phrase for a reason code; unknown codes are shown as they are."""
    known = REASONS.get(code)
    return known[1] if known else f"stopped by rule '{code}'"


def needs_attention(code: str) -> bool:
    known = REASONS.get(code)
    return known is None or known[0] == "attention"


# ---------------------------------------------------------------------------
# The per-user seam
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class UserRuntime:
    """Everything one user's runs need, built from that user's id and no one else's."""

    runner: AgentRunner
    deps: Deps
    agents_for: Callable[[str], list[AgentRecord]]


RuntimeFactory = Callable[[str], UserRuntime]


@dataclass(frozen=True, slots=True)
class RunNote:
    user_id: str
    agent_id: str
    slot: str  # event_24h | event_2h | recheck
    outcome: str
    reason: str
    model_called: bool


@dataclass(slots=True)
class TickReport:
    at: datetime
    users: int = 0
    paused_agents: int = 0
    runs: list[RunNote] = field(default_factory=list)
    replayed: int = 0  # slots already claimed: this quarter hour / this event is done
    skipped: Counter[str] = field(default_factory=Counter)  # reason -> agents
    held_back: list[str] = field(default_factory=list)  # driver-level reason codes
    errors: list[str] = field(default_factory=list)

    @property
    def model_calls(self) -> int:
        return sum(1 for r in self.runs if r.model_called)

    @property
    def failed(self) -> bool:
        return bool(self.errors)

    def reasons(self) -> Counter[str]:
        out: Counter[str] = Counter(r.reason or r.outcome for r in self.runs)
        out.update(self.skipped)
        out.update(self.held_back)
        return out


@dataclass(frozen=True, slots=True)
class Health:
    state: Literal["starting", "working", "no_active_agents", "held_back", "stuck"]
    detail: str


class AgentDriver:
    def __init__(
        self,
        cfg: AgentConfig,
        roster: Roster,
        factory: RuntimeFactory,
        clock: Clock,
        *,
        risk_gate_supplied: bool,
    ) -> None:
        self._cfg, self._roster, self._factory, self._clock = cfg, roster, factory, clock
        self._gate_supplied = risk_gate_supplied
        self._runtimes: dict[str, UserRuntime] = {}
        self.ticks = 0
        self.failed_ticks_in_a_row = 0
        self.last_tick_at: datetime | None = None
        self.last_ok_at: datetime | None = None
        self.last_error = ""
        self.last_report: TickReport | None = None
        self.totals: Counter[str] = Counter()
        self._started_at = clock.now()

    # ------------------------------------------------------------------
    async def tick(self) -> TickReport:
        report = TickReport(at=self._clock.now())
        try:
            reading = await asyncio.to_thread(self._roster.read)
        except Exception as error:  # the database being away is a state, not a crash
            report.errors.append(f"roster: {type(error).__name__}: {str(error)[:200]}")
            return self._finish(report)
        report.users, report.paused_agents = len(reading.user_ids), reading.paused_agents

        for gone in set(self._runtimes) - set(reading.user_ids):
            del self._runtimes[gone]
        if not reading.user_ids:
            report.held_back.append("no_active_agents")
            return self._finish(report)
        if not self._gate_supplied:
            report.held_back.append("no_risk_gate")
        if not self._cfg.gateway_ready:
            report.held_back.append("model_off")
        if report.held_back:
            return self._finish(report)

        for user_id in reading.user_ids:
            try:
                await self._run_user(user_id, report)
            except Exception as error:  # one user's trouble never stops the next user
                report.errors.append(f"user {user_id}: {type(error).__name__}: {str(error)[:200]}")
        return self._finish(report)

    # ------------------------------------------------------------------
    async def _run_user(self, user_id: str, report: TickReport) -> None:
        runtime = self._runtimes.get(user_id)
        if runtime is None:
            runtime = await asyncio.to_thread(self._factory, user_id)
            self._runtimes[user_id] = runtime
        agents = await asyncio.to_thread(runtime.agents_for, user_id)
        for agent in agents:
            try:
                await self._run_agent(runtime, agent, report)
            except Exception as error:
                report.errors.append(
                    f"agent {agent.id}: {type(error).__name__}: {str(error)[:200]}"
                )

    async def _run_agent(self, rt: UserRuntime, agent: AgentRecord, report: TickReport) -> None:
        if agent.status not in ("paper", "live_confirm", "live_auto"):
            report.skipped["agent_not_active"] += 1
            return
        if agent.mandate is None or agent.mandate.status == "draft":
            report.skipped["mandate_unsigned"] += 1
            return
        now = self._clock.now()
        for slot in self._due_slots(rt, agent, now):
            self._note(report, agent, slot.kind, await rt.runner.run_event_slot(agent, slot))
        self._note(report, agent, "recheck", await rt.runner.run_recheck(agent))

    def _due_slots(self, rt: UserRuntime, agent: AgentRecord, now: datetime) -> list[PlannedSlot]:
        assert agent.mandate is not None
        cfg = self._cfg
        lateness = timedelta(minutes=cfg.slot_lateness_minutes)
        horizon = now + timedelta(hours=max(cfg.slot_hours)) + lateness
        events = rt.deps.world.upcoming_events(list(agent.mandate.body.event_types), now, horizon)
        planned = [s for e in events for s in event_slots(agent.id, e, cfg)]
        return sorted(due(planned, now, lateness), key=lambda s: s.run_at)

    def _note(
        self, report: TickReport, agent: AgentRecord, slot: str, result: RunResult | None
    ) -> None:
        if result is None:
            report.replayed += 1
            return
        # Only words and codes leave here. Never result.event_card: it carries model text.
        note = RunNote(
            agent.user_id,
            agent.id,
            slot,
            result.outcome,
            result.reason_code,
            result.model_called,
        )
        report.runs.append(note)
        log.info(
            "agent.run",
            agent_id=agent.id,
            slot=slot,
            outcome=note.outcome,
            reason=note.reason or None,
            why=explain(note.reason) if note.reason and note.outcome != "proposed" else None,
            model_called=note.model_called,
        )

    # ------------------------------------------------------------------
    def _finish(self, report: TickReport) -> TickReport:
        self.ticks += 1
        self.last_tick_at = report.at
        self.last_report = report
        if report.failed:
            self.failed_ticks_in_a_row += 1
            self.last_error = report.errors[0]
            log.warning("agent.tick_failed", errors=report.errors[:3])
        else:
            self.failed_ticks_in_a_row = 0
            self.last_ok_at = report.at
        self.totals.update(report.reasons())
        return report

    def record_timeout(self) -> None:
        self.ticks += 1
        self.last_tick_at = self._clock.now()
        self.failed_ticks_in_a_row += 1
        self.last_error = f"a pass took longer than {self._cfg.tick_timeout_seconds} s"
        log.error("agent.tick_timeout", seconds=self._cfg.tick_timeout_seconds)

    def health(self) -> Health:
        """Working-with-nothing-to-do versus stuck, from what the driver itself saw."""
        now = self._clock.now()
        if self.ticks == 0:
            return Health("starting", "no pass has finished yet")
        quiet_for = now - (self.last_ok_at or self._started_at)
        limit = timedelta(seconds=max(3 * self._cfg.tick_seconds, 120))
        if self.failed_ticks_in_a_row >= 3 or quiet_for > limit:
            return Health(
                "stuck",
                f"no clean pass for {int(quiet_for.total_seconds())} s: {self.last_error}",
            )
        report = self.last_report
        if report is None:
            return Health("starting", "no pass has finished cleanly yet")
        if "no_active_agents" in report.held_back:
            return Health("no_active_agents", explain("no_active_agents"))
        if report.held_back:
            return Health("held_back", "; ".join(explain(c) for c in report.held_back))
        return Health("working", f"{report.users} user(s) checked")

    # ------------------------------------------------------------------
    async def serve(self, stop: asyncio.Event) -> None:
        """Tick until told to stop. A hung pass is cut off and counted, not waited on."""
        every_beat = timedelta(minutes=self._cfg.recheck_minutes)
        last_beat: datetime | None = None
        while not stop.is_set():
            try:
                await asyncio.wait_for(self.tick(), timeout=self._cfg.tick_timeout_seconds)
            except TimeoutError:
                self.record_timeout()
            now = self._clock.now()
            if last_beat is None or now - last_beat >= every_beat:
                last_beat = now
                self.heartbeat()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self._cfg.tick_seconds)

    def heartbeat(self) -> None:
        health = self.health()
        report = self.last_report
        emit = log.warning if health.state in ("stuck", "held_back") else log.info
        emit(
            "agent.heartbeat",
            state=health.state,
            detail=health.detail,
            ticks=self.ticks,
            users=report.users if report else 0,
            paused_agents=report.paused_agents if report else 0,
            gate="supplied" if self._gate_supplied else "absent",
            model="enabled" if self._cfg.gateway_ready else "off",
            last_ok=self.last_ok_at.isoformat() if self.last_ok_at else None,
            reasons=dict(self.totals.most_common(12)),
        )


__all__ = [
    "REASONS",
    "AgentDriver",
    "Health",
    "RunNote",
    "RuntimeFactory",
    "TickReport",
    "UserRuntime",
    "explain",
    "needs_attention",
]
