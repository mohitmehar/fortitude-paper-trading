"""In-memory implementations of every port, for tests and the offline evals.

Nothing here talks to a network or a database. They hold what the Postgres
adapters would, and they are the reason the whole loop runs in CI with a
recorded model reply.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from fortitude_agent.domain import (
    CalendarEvent,
    EventTrade,
    InstrumentSpec,
    OpenCard,
    PastMove,
    Position,
    PriceTick,
    UntrustedItem,
    WalletFigure,
)
from fortitude_agent.mandate import MandateUsage
from fortitude_agent.ports import ActionRecord, CallRecord, RiskDecision


@dataclass(slots=True)
class FixedClock:
    at: datetime

    def now(self) -> datetime:
        return self.at

    def advance(self, **kw: int) -> None:
        self.at += timedelta(**kw)


@dataclass(slots=True)
class FakeMarket:
    clock: FixedClock
    prices: dict[str, Decimal] = field(default_factory=dict)
    ages: dict[str, int] = field(default_factory=dict)  # seconds old; default 1
    before: dict[str, Decimal] = field(default_factory=dict)  # price 15 min ago
    specs: dict[str, InstrumentSpec] = field(default_factory=dict)
    moves: dict[str, list[PastMove]] = field(default_factory=dict)
    us_open: bool = True

    def latest_prices(self, symbols: list[str]) -> dict[str, PriceTick]:
        return {
            s: PriceTick(
                s, self.prices[s], self.clock.now() - timedelta(seconds=self.ages.get(s, 1))
            )
            for s in symbols
            if s in self.prices
        }

    def instrument_spec(self, symbol: str) -> InstrumentSpec:
        return self.specs[symbol]

    def price_15m_ago(self, symbol: str) -> Decimal | None:
        return self.before.get(symbol, self.prices.get(symbol))

    def past_moves(self, event_kind: str, symbol: str, limit: int) -> list[PastMove]:
        return self.moves.get(symbol, [])[-limit:]

    def us_market_open(self) -> bool:
        return self.us_open


@dataclass(slots=True)
class FakeAccount:
    held: list[Position] = field(default_factory=list)
    owners: dict[str, Literal["free", "agent", "manual", "strategy_run"]] = field(
        default_factory=dict
    )
    usage_value: MandateUsage = field(default_factory=lambda: MandateUsage(0, 0, 0, 0, 0))
    trades: list[EventTrade] = field(default_factory=list)
    paused: dict[str, datetime] = field(default_factory=dict)

    def positions(self, user_id: str) -> list[Position]:
        return list(self.held)

    def usage(self, agent_id: str) -> MandateUsage:
        until = self.paused.get(agent_id)
        return replace(self.usage_value, paused_until=until) if until else self.usage_value

    def own_event_trades(
        self, user_id: str, event_kind: str, symbols: list[str]
    ) -> list[EventTrade]:
        return [t for t in self.trades if t.instrument in symbols]

    def instrument_owner(
        self, user_id: str, symbol: str
    ) -> Literal["free", "agent", "manual", "strategy_run"]:
        return self.owners.get(symbol, "free")


@dataclass(slots=True)
class FakeWorld:
    events: dict[str, CalendarEvent] = field(default_factory=dict)
    news: list[UntrustedItem] = field(default_factory=list)
    wallet: list[WalletFigure] = field(default_factory=list)

    def upcoming_events(
        self, kinds: list[str], start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        return sorted(
            (e for e in self.events.values() if e.kind in kinds and start <= e.ts < end),
            key=lambda e: e.ts,
        )

    def get_event(self, event_id: str) -> CalendarEvent | None:
        return self.events.get(event_id)

    def headlines(self, symbols: list[str], limit: int) -> list[UntrustedItem]:
        return self.news[:limit]

    def wallet_figures(self) -> list[WalletFigure]:
        return self.wallet


@dataclass(slots=True)
class RuleGate:
    """Stands in for the engine's risk checks. Blocks when told to; remembers what it saw."""

    block_with: str | None = None
    seen: list[dict[str, Any]] = field(default_factory=list)

    def check(self, row: dict[str, Any], phase: Literal["card_build"]) -> RiskDecision:
        self.seen.append(row)
        if self.block_with is not None:
            return RiskDecision(False, self.block_with)
        return RiskDecision(True)


@dataclass(slots=True)
class MemoryCards:
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    withdrawn: dict[str, str] = field(default_factory=dict)
    status_override: dict[str, str] = field(default_factory=dict)

    def insert_proposed(self, row: dict[str, Any]) -> str:
        if row.get("status") != "proposed":
            raise ValueError("the agent may only insert status 'proposed'")
        card_id = f"card-{len(self.rows) + 1}"
        self.rows[card_id] = row
        return card_id

    def open_cards(self, agent_id: str) -> list[OpenCard]:
        out: list[OpenCard] = []
        for cid, row in self.rows.items():
            if cid in self.withdrawn:
                continue
            body = row["body"]
            if "reference_price" not in body:
                continue
            ref = Decimal(body["reference_price"])
            stop = body.get("stop_price")
            out.append(
                OpenCard(
                    card_id=cid,
                    instrument=row["instrument"],
                    side=row["side"],
                    status=self.status_override.get(cid, row["status"]),
                    created_at=row["expires_at"] - timedelta(minutes=10),
                    expires_at=row["expires_at"],
                    entry_price=ref,
                    stop_distance=abs(ref - Decimal(stop)) if stop else Decimal(0),
                    invalidation={k: str(v) for k, v in row.get("invalidation", {}).items()},
                    reduce_only=bool(body.get("reduce_only")),
                )
            )
        return out

    def withdraw(self, card_id: str, reason: str) -> None:
        self.withdrawn[card_id] = reason


@dataclass(slots=True)
class MemoryRuns:
    claimed: set[str] = field(default_factory=set)
    runs: dict[str, dict[str, Any]] = field(default_factory=dict)
    actions: list[ActionRecord] = field(default_factory=list)
    calls: list[tuple[str, tuple[str, ...], datetime]] = field(default_factory=list)
    digests: dict[str, bytes] = field(default_factory=dict)
    event_cards: dict[str, dict[str, Any]] = field(default_factory=dict)
    paused: dict[str, tuple[datetime, str]] = field(default_factory=dict)
    account: FakeAccount | None = None

    def claim_slot(self, slot_key: str) -> bool:
        if slot_key in self.claimed:
            return False
        self.claimed.add(slot_key)
        return True

    def open_run(
        self,
        agent_id: str,
        user_id: str,
        trigger: str,
        started_at: datetime,
        slot_key: str | None = None,
    ) -> str:
        run_id = f"run-{len(self.runs) + 1}"
        self.runs[run_id] = {"agent_id": agent_id, "trigger": trigger, "started_at": started_at}
        return run_id

    def finish_run(
        self,
        run_id: str,
        outcome: str,
        facts_digest: bytes | None,
        ai_call_id: str | None,
        finished_at: datetime,
    ) -> None:
        self.runs[run_id].update(outcome=outcome, digest=facts_digest, ai_call_id=ai_call_id)
        if facts_digest is not None:
            self.digests[self.runs[run_id]["agent_id"]] = facts_digest

    def add_action(self, action: ActionRecord) -> None:
        self.actions.append(action)

    def model_calls_today(self, agent_id: str, day: date) -> int:
        return sum(1 for a, _, at in self.calls if a == agent_id and at.date() == day)

    def last_call_at(self, agent_id: str, symbol: str) -> datetime | None:
        times = [at for a, syms, at in self.calls if a == agent_id and symbol in syms]
        return max(times) if times else None

    def note_call(self, agent_id: str, symbols: list[str], at: datetime) -> None:
        self.calls.append((agent_id, tuple(symbols), at))

    def last_digest(self, agent_id: str) -> bytes | None:
        return self.digests.get(agent_id)

    def pause_agent(self, agent_id: str, until: datetime, reason: str) -> None:
        self.paused[agent_id] = (until, reason)
        if self.account is not None:
            self.account.paused[agent_id] = until

    def save_event_card(self, run_id: str, card: dict[str, Any]) -> None:
        self.event_cards[run_id] = card


@dataclass(slots=True)
class ListEvents:
    emitted: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def emit(self, name: str, payload: dict[str, Any]) -> None:
        self.emitted.append((name, payload))

    def names(self) -> list[str]:
        return [n for n, _ in self.emitted]


@dataclass(slots=True)
class ListAlerts:
    sent: dict[str, tuple[str, str | None, str]] = field(default_factory=dict)

    def notify(self, kind: str, user_id: str | None, key: str, text: str) -> None:
        self.sent.setdefault(key, (kind, user_id, text))

    def kinds(self) -> list[str]:
        return [k for k, _, _ in self.sent.values()]


@dataclass(slots=True)
class MemoryRecorder:
    calls: list[CallRecord] = field(default_factory=list)

    def record(self, call: CallRecord) -> str:
        self.calls.append(call)
        return f"call-{len(self.calls)}"


@dataclass(slots=True)
class MemoryLedger:
    by_day: dict[tuple[str, date], int] = field(default_factory=dict)

    def spent_on(self, user_id: str, day: date) -> int:
        return self.by_day.get((user_id, day), 0)

    def spent_between(self, user_id: str, first: date, last: date) -> int:
        return sum(v for (u, d), v in self.by_day.items() if u == user_id and first <= d <= last)

    def add(self, user_id: str, day: date, paise: int) -> None:
        self.by_day[(user_id, day)] = self.by_day.get((user_id, day), 0) + paise
