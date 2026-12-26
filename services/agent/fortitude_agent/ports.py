"""The seams between this service and everything it does not own.

The agent reads through ports and writes through ports. Postgres adapters sit
behind them in ``store/`` (the only package allowed to touch the ``ai_calls``
and ``agent_actions`` repositories); the tests and the evals use the in-memory
ones. None of these ports returns model-written text to a prompt builder:
``RunStore`` hands back counts, digests and timestamps, never output.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Protocol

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


class Clock(Protocol):
    def now(self) -> datetime: ...


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------
class MarketView(Protocol):
    def latest_prices(self, symbols: list[str]) -> dict[str, PriceTick]: ...
    def instrument_spec(self, symbol: str) -> InstrumentSpec: ...
    def price_15m_ago(self, symbol: str) -> Decimal | None: ...
    def past_moves(self, event_kind: str, symbol: str, limit: int) -> list[PastMove]: ...
    def us_market_open(self) -> bool: ...


class AccountView(Protocol):
    def positions(self, user_id: str) -> list[Position]: ...
    def usage(self, agent_id: str) -> MandateUsage: ...
    def own_event_trades(
        self, user_id: str, event_kind: str, symbols: list[str]
    ) -> list[EventTrade]: ...
    def instrument_owner(
        self, user_id: str, symbol: str
    ) -> Literal["free", "agent", "manual", "strategy_run"]: ...


class WorldView(Protocol):
    def upcoming_events(
        self, kinds: list[str], start: datetime, end: datetime
    ) -> list[CalendarEvent]: ...
    def get_event(self, event_id: str) -> CalendarEvent | None: ...
    def headlines(self, symbols: list[str], limit: int) -> list[UntrustedItem]: ...
    def wallet_figures(self) -> list[WalletFigure]: ...


# ---------------------------------------------------------------------------
# Risk gate: the engine's risk checks, injected. There is no default.
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class RiskDecision:
    allowed: bool
    sentence: str = ""  # one plain sentence when blocked


class RiskGate(Protocol):
    def check(self, row: dict[str, Any], phase: Literal["card_build"]) -> RiskDecision: ...


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------
class CardStore(Protocol):
    """Writes ``trade_cards`` with status ``proposed`` and nothing else."""

    def insert_proposed(self, row: dict[str, Any]) -> str: ...
    def open_cards(self, agent_id: str) -> list[OpenCard]: ...
    def withdraw(self, card_id: str, reason: str) -> None: ...


@dataclass(frozen=True, slots=True)
class ActionRecord:
    agent_id: str
    user_id: str
    run_id: str
    kind: Literal["proposed", "rejected", "placed", "noop"]
    reason_code: str
    reason_text: str
    trade_card_id: str | None = None


class RunStore(Protocol):
    def claim_slot(self, slot_key: str) -> bool:
        """True the first time a key is seen. A restart replaying a slot gets False."""
        ...

    def open_run(
        self,
        agent_id: str,
        user_id: str,
        trigger: str,
        started_at: datetime,
        slot_key: str | None = None,
    ) -> str:
        """Start a run. ``slot_key`` is the key ``claim_slot`` just accepted, if any."""
        ...

    def finish_run(
        self,
        run_id: str,
        outcome: str,
        facts_digest: bytes | None,
        ai_call_id: str | None,
        finished_at: datetime,
    ) -> None: ...

    def add_action(self, action: ActionRecord) -> None: ...
    def model_calls_today(self, agent_id: str, day: date) -> int: ...
    def last_call_at(self, agent_id: str, symbol: str) -> datetime | None: ...
    def note_call(self, agent_id: str, symbols: list[str], at: datetime) -> None: ...
    def last_digest(self, agent_id: str) -> bytes | None: ...
    def pause_agent(self, agent_id: str, until: datetime, reason: str) -> None: ...
    def save_event_card(self, run_id: str, card: dict[str, Any]) -> None: ...


class EventSink(Protocol):
    def emit(self, name: str, payload: dict[str, Any]) -> None: ...


class AlertSink(Protocol):
    def notify(self, kind: str, user_id: str | None, key: str, text: str) -> None:
        """``key`` dedupes: the same key is shown once."""
        ...


# ---------------------------------------------------------------------------
# Gateway bookkeeping
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class CallRecord:
    user_id: str | None
    task: str
    prompt_version: str
    model: str
    tier: Literal["large", "small"]
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cost_usd: Decimal
    cost_paise: int
    latency_ms: int
    outcome: Literal["ok", "abstain", "invalid", "error", "capped"]
    schema_name: str
    request_digest: bytes
    output: dict[str, Any] | None = field(default=None)  # audit only; never read back


class CallRecorder(Protocol):
    def record(self, call: CallRecord) -> str: ...


class CostLedger(Protocol):
    """``ai_costs``: per user per UTC trading day."""

    def spent_on(self, user_id: str, day: date) -> int: ...
    def spent_between(self, user_id: str, first: date, last: date) -> int: ...
    def add(self, user_id: str, day: date, paise: int) -> None: ...


# ---------------------------------------------------------------------------
# The driver's seams
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class RosterReading:
    """Who to run: user ids and counts only, no agent data and no text."""

    user_ids: tuple[str, ...]  # users with at least one active agent
    paused_agents: int = 0  # agents paused (the cost cap does this)


class Roster(Protocol):
    def read(self) -> RosterReading:
        """The system-level read. Everything after it is scoped to one user."""
        ...
