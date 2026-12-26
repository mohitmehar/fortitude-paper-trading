"""The trader-screen reads and writes: marketplace, rules, limits, agent, habit profile.

Rows and the extra methods on the user transaction. Kept apart from ``store.py``
so Module 3's file keeps its shape. Everything runs as ``fortitude_app`` under
forced RLS; the Postgres side also names ``user_id`` in each query, so a policy
mistake would still find nothing (rule 7).

Money is integer paise and USD is ``Decimal`` (R10). Nothing here returns
``ai_calls.output`` or any other stored model text except the agent's own cards,
which carry the amber flags the screens need.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

__all__ = [
    "ActivityRow",
    "AgentRow",
    "BacktestRow",
    "CatalogueRow",
    "EventCardRow",
    "GuardRow",
    "InstrumentRef",
    "MandateRow",
    "NewAgent",
    "NewRuleVersion",
    "NewRun",
    "RiskLimitRow",
    "RuleRow",
    "RuleSummaryRow",
    "RuleVersionRow",
    "RunLimits",
    "RunRow",
    "RunSignal",
    "UsageToday",
    "UserTrader",
]


@dataclass(frozen=True, slots=True)
class CatalogueRow:
    id: UUID
    slug: str
    version: int
    name: str
    one_liner: str
    spec: Mapping[str, Any]
    status: str
    gate_status: str
    gate_checked_at: datetime | None
    gate_result: Mapping[str, Any] | None
    backtest_summary: Mapping[str, Any]
    paper_started_at: datetime | None
    source_url: str | None
    source_idea: str | None
    #: Listed on its backtest alone by the owner's beta switch (migration 0039, ADR 0011).
    beta_unchecked: bool = False


@dataclass(frozen=True, slots=True)
class InstrumentRef:
    id: UUID
    symbol: str
    display_name: str


@dataclass(frozen=True, slots=True)
class RunLimits:
    """The limits a signature writes. Every ``*_bps`` is of the budget."""

    budget_paise: int
    per_trade_loss_bps: int
    daily_loss_bps: int
    total_loss_bps: int
    max_leverage: Decimal
    max_open_positions: int
    max_trades_per_day: int


@dataclass(frozen=True, slots=True)
class NewRun:
    run_id: UUID
    risk_limits_id: UUID
    mandate_id: UUID


@dataclass(frozen=True, slots=True)
class NewAgent:
    agent_id: UUID
    risk_limits_id: UUID
    mandate_id: UUID
    version: int


@dataclass(frozen=True, slots=True)
class RiskLimitRow:
    scope: str
    budget_paise: int
    per_trade_loss_bps: int
    daily_loss_bps: int
    total_loss_bps: int
    account_daily_loss_bps: int
    max_leverage: Decimal
    max_open_positions: int
    max_trades_per_day: int
    cooldown_after_stop_min: int
    max_stopouts_per_day: int
    signed_at: datetime | None


@dataclass(frozen=True, slots=True)
class UsageToday:
    """What today has used of his limits, as the engine's risk context counts it.

    Signed sums of realised results (a gain is positive), and the two counts.
    limits.get_limits turns the sums into losses the way the engine does.
    """

    realised_today_paise: int = 0  # his own (manual) positions closed today
    account_realised_today_paise: int = 0  # every owner's, closed today
    realised_total_paise: int = 0  # every closed position, ever
    open_positions: int = 0
    entries_today: int = 0


@dataclass(frozen=True, slots=True)
class GuardRow:
    instrument: str
    last_stop_at: datetime | None
    stopouts_today: int


@dataclass(frozen=True, slots=True)
class RunSignal:
    """The last thing a run decided, or the entry waiting for him (ADR 0015)."""

    id: UUID
    kind: str  # entry | exit
    side: str  # long | short
    status: str
    note: str | None
    decided_at: datetime
    wait_until: datetime | None


@dataclass(frozen=True, slots=True)
class RunRow:
    id: UUID
    kind: str  # strategy | rules | agent
    name: str
    instrument: str
    approval: str
    confirmed_trades: int
    started_at: datetime
    status: str
    pause_reason: str | None
    paused_until: datetime | None
    expires_at: datetime | None = None
    timeframe: str = "1d"
    checked_at: datetime | None = None
    problem: str | None = None
    last_signal: RunSignal | None = None
    waiting: RunSignal | None = None
    #: Switched off or past its end date, and only here because its trade is still open.
    ended: bool = False


@dataclass(frozen=True, slots=True)
class RuleRow:
    id: UUID
    name: str
    origin: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RuleVersionRow:
    id: UUID
    version: int
    spec: Mapping[str, Any]
    risk_per_case: Mapping[str, Any]
    diff: Sequence[Mapping[str, Any]] | None
    created_by: str
    created_at: datetime
    running: bool


@dataclass(frozen=True, slots=True)
class RuleSummaryRow:
    """One of his own rules with its newest version, for the list above S20.

    ``robustness`` is that version's stored gate result, or empty when it has
    never been backtested. The status sentence is worked out from it by code in
    ``rules``, so the list and S21 cannot disagree about whether a rule may run.
    """

    id: UUID
    name: str
    origin: str
    created_at: datetime
    version: int
    version_id: UUID
    spec: Mapping[str, Any]
    running: bool
    robustness: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class NewRuleVersion:
    strategy_id: UUID
    version_id: UUID
    version: int


@dataclass(frozen=True, slots=True)
class BacktestRow:
    id: UUID
    strategy_version_id: UUID
    metrics: Mapping[str, Any]
    robustness: Mapping[str, Any]
    data_from: datetime
    data_to: datetime
    finished_at: datetime | None
    skipped_signals: int | None
    engine_version: str


@dataclass(frozen=True, slots=True)
class MandateRow:
    id: UUID
    version: int
    body: Mapping[str, Any]
    status: str
    signed_at: datetime | None
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class AgentRow:
    id: UUID
    status: str
    event_types: Sequence[str]
    instruments: Sequence[str]
    paused_until: datetime | None
    pause_reason: str | None
    paper_started_at: datetime
    mandate: MandateRow | None


@dataclass(frozen=True, slots=True)
class EventCardRow:
    id: UUID
    agent_run_id: UUID
    event_id: UUID
    outcomes: Sequence[Mapping[str, Any]]
    position_impacts: Sequence[Mapping[str, Any]]
    history: Mapping[str, Any]
    created_at: datetime
    event_ts: datetime
    event_kind: str
    event_title: str
    # The proposal's trade card, if the run made one.
    card_id: UUID | None = None
    card_side: str | None = None
    card_status: str | None = None
    card_instrument: str | None = None
    card_body: Mapping[str, Any] = field(default_factory=dict)
    card_invalidation: Mapping[str, Any] | None = None
    card_max_loss_paise: int | None = None
    card_target_gain_paise: int | None = None
    card_funding_per_day_paise: int | None = None
    card_expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ActivityRow:
    id: UUID
    kind: str
    reason_code: str
    reason_text: str | None
    created_at: datetime
    trade_card_id: UUID | None
    card_side: str | None = None
    card_instrument: str | None = None


class UserTrader(Protocol):
    user_id: UUID

    # --- marketplace (M1-M3)
    async def catalogue_latest(self) -> list[CatalogueRow]: ...
    async def catalogue_get(self, slug: str) -> CatalogueRow | None: ...
    async def instrument_by_symbol(self, symbol: str) -> InstrumentRef | None: ...
    async def instrument_owner(self, instrument_id: UUID) -> str | None:
        """The owner kind holding this instrument for him on paper, if any."""
        ...

    async def run_on_instrument(self, instrument_id: UUID) -> bool:
        """Is one of his strategy runs already running or paused on this instrument?"""
        ...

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
        """One run, one limits row, one signed mandate; all or none."""
        ...

    # --- rules (S20, S21)
    async def rule_list(self) -> list[RuleSummaryRow]: ...
    async def rule_get(self, rule_id: UUID) -> RuleRow | None: ...
    async def rule_versions(self, rule_id: UUID) -> list[RuleVersionRow]: ...
    async def rule_backtest(self, version_id: UUID) -> BacktestRow | None: ...
    async def rule_name_taken(self, name: str) -> bool:
        """``strategies`` is unique on (user_id, name), so the api asks first."""
        ...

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
        """Write one confirmed version, and its ``strategies`` row when it is version 1.

        Also records the composer session in ``rule_drafts`` as ``confirmed``:
        his typed words and the validated spec, never a model reply (rule 3).
        All of it on one transaction with the audit row the caller writes.
        """
        ...

    async def rule_run(self, rule_id: UUID) -> RunRow | None:
        """His live or paused paper run for this rule, if there is one."""
        ...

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
        """The same three rows ``create_strategy_run`` writes, for one of his own rules."""
        ...

    async def set_run_status(self, run_id: UUID, *, status: str, reason: str | None) -> bool:
        """Pause, restart or switch off one run. Stops and open positions are untouched."""
        ...

    async def run_get(self, run_id: UUID) -> RunRow | None:
        """One of his strategy or rule runs that is running or paused."""
        ...

    async def enqueue_rule_backtest(self, *, version_id: UUID, dedupe_key: str) -> bool:
        """Ask the worker for a backtest. ``False`` means it was already asked for."""
        ...

    # --- limits (S27)
    async def account_limits(self) -> RiskLimitRow | None: ...
    async def guard_rows(self, day: date) -> list[GuardRow]: ...
    async def run_rows(self) -> list[RunRow]: ...
    async def missed_cards(self) -> Mapping[UUID, int]: ...
    async def usage_today(self, day_start: datetime) -> UsageToday: ...
    async def user_kill_engaged(self) -> bool: ...

    # --- agent (S22-S24)
    async def agent_current(self) -> AgentRow | None: ...
    async def sign_agent_mandate(
        self,
        *,
        event_types: Sequence[str],
        instruments: Sequence[str],
        limits: RunLimits,
        mandate_body: Mapping[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> NewAgent: ...
    async def next_event(
        self, kinds: Sequence[str], instruments: Sequence[str], now: datetime
    ) -> tuple[str, datetime] | None: ...
    async def event_card_for(self, event_id: UUID) -> EventCardRow | None: ...
    async def agent_activity(self, limit: int) -> list[ActivityRow]: ...
    async def recent_event_cards(self, limit: int) -> list[tuple[UUID, str, datetime]]:
        """``(event id, title, created_at)``, newest first."""
        ...

    # --- habit profile (S32)
    async def habit_counts(self) -> Mapping[str, int]: ...
    async def clear_habit_profile(self, now: datetime) -> Mapping[str, int]:
        """Stamp ``cleared_at`` on every live tag. Returns the counts it cleared."""
        ...
