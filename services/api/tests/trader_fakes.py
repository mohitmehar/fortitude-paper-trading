"""In-memory half of the trader-screen store methods.

Mixed into ``api_fakes._User``. Tests seed ``state.t`` with the rows a screen
reads; the writes (a run, a mandate, a habit clear) land in lists the tests can
inspect, and roll back with the transaction like everything else in ``MemStore``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from fortitude_api.store_nudges import CardBrief, PastTrade
from fortitude_api.store_trader import (
    ActivityRow,
    AgentRow,
    BacktestRow,
    CatalogueRow,
    EventCardRow,
    GuardRow,
    InstrumentRef,
    MandateRow,
    NewAgent,
    NewRuleVersion,
    NewRun,
    RiskLimitRow,
    RuleRow,
    RuleSummaryRow,
    RuleVersionRow,
    RunLimits,
    RunRow,
    UsageToday,
)


@dataclass
class TraderState:
    catalogue: list[CatalogueRow] = field(default_factory=list)
    instruments: dict[str, InstrumentRef] = field(default_factory=dict)
    owners: dict[tuple[UUID, UUID], str] = field(default_factory=dict)
    runs: list[dict[str, Any]] = field(default_factory=list)
    limit_rows: list[dict[str, Any]] = field(default_factory=list)
    mandates: list[dict[str, Any]] = field(default_factory=list)
    agents: dict[UUID, dict[str, Any]] = field(default_factory=dict)
    rules: dict[UUID, tuple[UUID, RuleRow, list[RuleVersionRow]]] = field(default_factory=dict)
    backtests: dict[UUID, BacktestRow] = field(default_factory=dict)
    account: dict[UUID, RiskLimitRow] = field(default_factory=dict)
    guards: dict[UUID, list[GuardRow]] = field(default_factory=dict)
    usage: dict[UUID, UsageToday] = field(default_factory=dict)
    run_rows: dict[UUID, list[RunRow]] = field(default_factory=dict)
    missed: dict[UUID, dict[UUID, int]] = field(default_factory=dict)
    user_kill: set[UUID] = field(default_factory=set)
    next_events: dict[UUID, tuple[str, datetime]] = field(default_factory=dict)
    event_cards: dict[UUID, EventCardRow] = field(default_factory=dict)
    activity: dict[UUID, list[ActivityRow]] = field(default_factory=dict)
    recent_cards: dict[UUID, list[tuple[UUID, str, datetime]]] = field(default_factory=dict)
    tags: list[dict[str, Any]] = field(default_factory=list)
    # T12. History and cards keyed by owner, so one trader never reads another's.
    history: dict[UUID, list[PastTrade]] = field(default_factory=dict)
    cards: dict[UUID, tuple[UUID, CardBrief]] = field(default_factory=dict)
    nudge_events: list[dict[str, Any]] = field(default_factory=list)
    fewer: dict[tuple[UUID, str], bool] = field(default_factory=dict)
    drafts: list[dict[str, Any]] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)


class TraderMixin:
    user_id: UUID
    state: Any

    @property
    def _t(self) -> TraderState:
        t: TraderState = self.state.t
        return t

    # --- marketplace
    async def catalogue_latest(self) -> list[CatalogueRow]:
        best: dict[str, CatalogueRow] = {}
        for r in self._t.catalogue:
            if r.slug not in best or r.version > best[r.slug].version:
                best[r.slug] = r
        return list(best.values())

    async def catalogue_get(self, slug: str) -> CatalogueRow | None:
        return next((r for r in await self.catalogue_latest() if r.slug == slug), None)

    async def instrument_by_symbol(self, symbol: str) -> InstrumentRef | None:
        return self._t.instruments.get(symbol)

    async def instrument_owner(self, instrument_id: UUID) -> str | None:
        return self._t.owners.get((self.user_id, instrument_id))

    async def run_on_instrument(self, instrument_id: UUID) -> bool:
        return any(
            r["user_id"] == self.user_id
            and r["instrument_id"] == instrument_id
            and r["status"] in ("running", "paused")
            for r in self._t.runs
        )

    async def create_strategy_run(
        self,
        *,
        catalogue_id: UUID,
        instrument_id: UUID,
        limits: RunLimits,
        approval_mode: str,
        mandate_body: Mapping[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> NewRun:
        run_id, limits_id, mandate_id = uuid4(), uuid4(), uuid4()
        self._t.limit_rows.append(
            {"id": limits_id, "user_id": self.user_id, "scope": "strategy_run", "limits": limits}
        )
        self._t.runs.append(
            {
                "id": run_id,
                "user_id": self.user_id,
                "catalogue_id": catalogue_id,
                "instrument_id": instrument_id,
                "approval_mode": approval_mode,
                "status": "running",
                "started_at": now,
                "mode": "paper",
                "expires_at": expires_at,
            }
        )
        self._t.mandates.append(
            {
                "id": mandate_id,
                "user_id": self.user_id,
                "strategy_run_id": run_id,
                "body": dict(mandate_body),
                "status": "signed",
                "signed_via": "app_tap",
            }
        )
        return NewRun(run_id, limits_id, mandate_id)

    # --- rules
    async def rule_list(self) -> list[RuleSummaryRow]:
        out: list[RuleSummaryRow] = []
        for owner, rule, versions in self._t.rules.values():
            if owner != self.user_id or not versions:
                continue
            latest = max(versions, key=lambda v: v.version)
            backtest = self._t.backtests.get(latest.id)
            out.append(
                RuleSummaryRow(
                    id=rule.id,
                    name=rule.name,
                    origin=rule.origin,
                    created_at=rule.created_at,
                    version=latest.version,
                    version_id=latest.id,
                    spec=latest.spec,
                    running=latest.running,
                    robustness=backtest.robustness if backtest else {},
                )
            )
        return sorted(out, key=lambda r: r.created_at, reverse=True)

    async def rule_get(self, rule_id: UUID) -> RuleRow | None:
        found = self._t.rules.get(rule_id)
        return found[1] if found and found[0] == self.user_id else None

    async def rule_versions(self, rule_id: UUID) -> list[RuleVersionRow]:
        found = self._t.rules.get(rule_id)
        return list(found[2]) if found and found[0] == self.user_id else []

    async def rule_backtest(self, version_id: UUID) -> BacktestRow | None:
        return self._t.backtests.get(version_id)

    async def rule_name_taken(self, name: str) -> bool:
        return any(
            owner == self.user_id and rule.name == name for owner, rule, _ in self._t.rules.values()
        )

    async def rule_save_version(
        self,
        *,
        strategy_id: UUID,
        name: str,
        origin: str,
        version: int,
        spec: Mapping[str, Any],
        risk_per_case: Mapping[str, int],
        readback: Mapping[str, Any],
        diff: Sequence[Mapping[str, Any]] | None,
        spec_hash: str,
        created_by: str,
        session_id: str,
        user_words: Sequence[str],
        now: datetime,
    ) -> NewRuleVersion:
        version_id = uuid4()
        row = RuleVersionRow(
            id=version_id,
            version=version,
            spec=dict(spec),
            risk_per_case=dict(risk_per_case),
            diff=None if diff is None else [dict(d) for d in diff],
            created_by=created_by,
            created_at=now,
            running=False,
        )
        held = self._t.rules.get(strategy_id)
        if held is None:
            rule = RuleRow(strategy_id, name, origin, now)
            self._t.rules[strategy_id] = (self.user_id, rule, [row])
        else:
            held[2].insert(0, row)
            held[2].sort(key=lambda v: v.version, reverse=True)
        self._t.drafts.append(
            {
                "user_id": self.user_id,
                "session_id": session_id,
                "user_words": list(user_words),
                "spec": dict(spec),
                "status": "confirmed",
            }
        )
        return NewRuleVersion(strategy_id, version_id, version)

    async def rule_run(self, rule_id: UUID) -> RunRow | None:
        held = self._t.rules.get(rule_id)
        if held is None or held[0] != self.user_id:
            return None
        ids = {v.id for v in held[2]}
        for run in self._t.runs:
            if (
                run["user_id"] == self.user_id
                and run.get("strategy_version_id") in ids
                and run["status"] in ("running", "paused")
            ):
                return self._run_row(run, held[1].name)
        return None

    @staticmethod
    def _run_row(run: Mapping[str, Any], name: str) -> RunRow:
        return RunRow(
            id=run["id"],
            kind="strategy" if run["catalogue_id"] else "rules",
            name=name,
            instrument="",
            approval=run["approval_mode"],
            confirmed_trades=0,
            started_at=run["started_at"],
            status=run["status"],
            pause_reason=run.get("pause_reason"),
            paused_until=None,
        )

    async def run_get(self, run_id: UUID) -> RunRow | None:
        for run in self._t.runs:
            if (
                run["id"] == run_id
                and run["user_id"] == self.user_id
                and run["status"] in ("running", "paused")
            ):
                return self._run_row(run, "A run")
        return None

    async def create_rule_run(
        self,
        *,
        strategy_version_id: UUID,
        instrument_id: UUID,
        limits: RunLimits,
        approval_mode: str,
        mandate_body: Mapping[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> NewRun:
        run_id, limits_id, mandate_id = uuid4(), uuid4(), uuid4()
        self._t.limit_rows.append(
            {"id": limits_id, "user_id": self.user_id, "scope": "strategy_run", "limits": limits}
        )
        self._t.runs.append(
            {
                "id": run_id,
                "user_id": self.user_id,
                "catalogue_id": None,
                "strategy_version_id": strategy_version_id,
                "instrument_id": instrument_id,
                "approval_mode": approval_mode,
                "status": "running",
                "mode": "paper",
                "started_at": now,
                "pause_reason": None,
                "expires_at": expires_at,
            }
        )
        self._t.mandates.append(
            {
                "id": mandate_id,
                "user_id": self.user_id,
                "strategy_run_id": run_id,
                "body": dict(mandate_body),
                "status": "signed",
                "signed_via": "app_tap",
            }
        )
        return NewRun(run_id, limits_id, mandate_id)

    async def set_run_status(self, run_id: UUID, *, status: str, reason: str | None) -> bool:
        for run in self._t.runs:
            if run["id"] == run_id and run["user_id"] == self.user_id:
                run["status"] = status
                run["pause_reason"] = reason
                return True
        return False

    async def enqueue_rule_backtest(self, *, version_id: UUID, dedupe_key: str) -> bool:
        if any(j["dedupe_key"] == dedupe_key for j in self._t.jobs):
            return False
        self._t.jobs.append(
            {
                "queue": "backtest",
                "kind": "rule_backtest",
                "payload": {"version_id": str(version_id)},
                "user_id": self.user_id,
                "dedupe_key": dedupe_key,
            }
        )
        return True

    # --- limits
    async def account_limits(self) -> RiskLimitRow | None:
        return self._t.account.get(self.user_id)

    async def guard_rows(self, day: date) -> list[GuardRow]:
        return list(self._t.guards.get(self.user_id, []))

    async def run_rows(self) -> list[RunRow]:
        return list(self._t.run_rows.get(self.user_id, []))

    async def missed_cards(self) -> Mapping[UUID, int]:
        return dict(self._t.missed.get(self.user_id, {}))

    async def usage_today(self, day_start: datetime) -> UsageToday:
        return self._t.usage.get(self.user_id, UsageToday())

    async def user_kill_engaged(self) -> bool:
        return self.user_id in self._t.user_kill

    # --- agent
    async def agent_current(self) -> AgentRow | None:
        a = self._t.agents.get(self.user_id)
        if a is None:
            return None
        m = a["mandate"]
        return AgentRow(
            id=a["id"],
            status=a["status"],
            event_types=a["event_types"],
            instruments=a["instruments"],
            paused_until=None,
            pause_reason=None,
            paper_started_at=a["created"],
            mandate=None
            if m is None
            else MandateRow(m["id"], m["version"], m["body"], "signed", m["signed_at"], m["exp"]),
        )

    async def sign_agent_mandate(
        self,
        *,
        event_types: Sequence[str],
        instruments: Sequence[str],
        limits: RunLimits,
        mandate_body: Mapping[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> NewAgent:
        prior = self._t.agents.get(self.user_id)
        agent_id = prior["id"] if prior else uuid4()
        version = (prior["mandate"]["version"] + 1) if prior and prior["mandate"] else 1
        mandate_id, limits_id = uuid4(), uuid4()
        self._t.limit_rows.append(
            {"id": limits_id, "user_id": self.user_id, "scope": "agent", "limits": limits}
        )
        mandate = {
            "id": mandate_id,
            "version": version,
            "body": dict(mandate_body),
            "signed_at": now,
            "exp": expires_at,
        }
        self._t.mandates.append({"user_id": self.user_id, "agent_id": agent_id, **mandate})
        self._t.agents[self.user_id] = {
            "id": agent_id,
            "status": "paper",
            "event_types": list(event_types),
            "instruments": list(instruments),
            "mandate": mandate,
            "created": now,
        }
        return NewAgent(agent_id, limits_id, mandate_id, version)

    async def next_event(
        self, kinds: Sequence[str], instruments: Sequence[str], now: datetime
    ) -> tuple[str, datetime] | None:
        return self._t.next_events.get(self.user_id)

    async def event_card_for(self, event_id: UUID) -> EventCardRow | None:
        row = self._t.event_cards.get(event_id)
        return row

    async def agent_activity(self, limit: int) -> list[ActivityRow]:
        return list(self._t.activity.get(self.user_id, []))[:limit]

    async def recent_event_cards(self, limit: int) -> list[tuple[UUID, str, datetime]]:
        return list(self._t.recent_cards.get(self.user_id, []))[:limit]

    # --- habit profile
    async def habit_counts(self) -> Mapping[str, int]:
        out: dict[str, int] = {}
        for t in self._t.tags:
            if t["user_id"] == self.user_id and t["cleared_at"] is None:
                out[t["pattern"]] = out.get(t["pattern"], 0) + 1
        return out

    async def clear_habit_profile(self, now: datetime) -> Mapping[str, int]:
        out: dict[str, int] = {}
        for t in self._t.tags:
            if t["user_id"] == self.user_id and t["cleared_at"] is None:
                t["cleared_at"] = now
                out[t["pattern"]] = out.get(t["pattern"], 0) + 1
        return out

    # --- nudges (T12)
    async def nudge_history(self, since: datetime) -> list[PastTrade]:
        rows = self._t.history.get(self.user_id, [])
        kept = [t for t in rows if t.closed_at is None or t.closed_at >= since]
        return sorted(kept, key=lambda t: t.opened_at)

    async def nudge_tags(self) -> Mapping[str, frozenset[UUID]]:
        out: dict[str, set[UUID]] = {}
        for t in self._t.tags:
            if t["user_id"] == self.user_id and t["cleared_at"] is None and "position_id" in t:
                out.setdefault(t["pattern"], set()).add(t["position_id"])
        return {k: frozenset(v) for k, v in out.items()}

    def _tag_where(self, match: Any, patterns: Sequence[str], now: datetime) -> int:
        made = 0
        for trade in self._t.history.get(self.user_id, []):
            if trade.closed_at is not None or not match(trade):
                continue
            for pattern in patterns:
                if any(
                    t.get("position_id") == trade.position_id and t["pattern"] == pattern
                    for t in self._t.tags
                ):
                    continue
                self._t.tags.append(
                    {
                        "user_id": self.user_id,
                        "position_id": trade.position_id,
                        "pattern": pattern,
                        "tagged_at": now,
                        "cleared_at": None,
                    }
                )
                made += 1
        return made

    async def tag_open_position(
        self, instrument_id: UUID, patterns: Sequence[str], now: datetime
    ) -> int:
        symbol = next(
            (b.symbol for _, b in self._t.cards.values() if b.instrument_id == instrument_id), None
        )
        return self._tag_where(lambda t: t.symbol == symbol, patterns, now)

    async def tag_open_position_by_symbol(
        self, symbol: str, patterns: Sequence[str], now: datetime
    ) -> int:
        return self._tag_where(lambda t: t.symbol == symbol, patterns, now)

    async def nudge_fewer(self) -> frozenset[str]:
        return frozenset(p for (u, p), on in self._t.fewer.items() if u == self.user_id and on)

    async def set_nudge_fewer(self, pattern: str, fewer: bool, now: datetime) -> None:
        self._t.fewer[(self.user_id, pattern)] = fewer

    async def card_brief(self, card_id: UUID) -> CardBrief | None:
        found = self._t.cards.get(card_id)
        if found is None or found[0] != self.user_id:
            return None
        return found[1]

    async def record_nudge_choice(
        self,
        *,
        card_id: UUID,
        pattern: str,
        action: str,
        wording_source: str,
        cost: Sequence[Mapping[str, Any]],
        now: datetime,
    ) -> None:
        self._t.nudge_events.append(
            {
                "user_id": self.user_id,
                "card_id": card_id,
                "pattern": pattern,
                "action": action,
                "wording_source": wording_source,
                "cost": [dict(c) for c in cost],
                "created_at": now,
            }
        )

    async def nudge_hold_since(self, card_id: UUID, since: datetime) -> datetime | None:
        times = [
            e["created_at"]
            for e in self._t.nudge_events
            if e["user_id"] == self.user_id
            and e["card_id"] == card_id
            and e["action"] == "wait_30"
            and e["created_at"] > since
        ]
        return max(times) if times else None
