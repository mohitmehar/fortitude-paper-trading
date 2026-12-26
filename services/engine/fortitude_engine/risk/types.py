"""What the risk engine is given, and what it answers with.

Pure data. :func:`fortitude_engine.risk.check` takes an :class:`IntentDraft`
and a :class:`RiskContext` and returns a :class:`RiskDecision` — no I/O, no
clock, no model. That is what lets every limit and every reason code be
table-tested, and it is why the same inputs always produce the same
``intent_digest``.

``RiskContext`` is deliberately wide. Every figure a check needs is passed in
rather than fetched, so a missing one is a missing argument at the call site and
not a silently-zero limit. R11's "a missing risk context blocks new entries" is
the other half of that: the context is ``None`` when the engine could not
assemble it, and :func:`check` fails closed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from fortitude_core.money import Paise
from fortitude_engine.contracts import (
    CROSS_RESERVE_BPS,
    DEFAULT_MARGIN_MODE,
    InstrumentSpec,
    MarginMode,
)

ZERO_PAISE: Final = Paise(0)
"""Zero, as a name. A dataclass default may not be a call (ruff RUF009), and
``Paise`` is a NewType, so this is the same int with the type attached."""

__all__ = [
    "CheckClass",
    "CheckResult",
    "GuardState",
    "InstrumentGate",
    "IntentDraft",
    "Limits",
    "Mandate",
    "OwnerKind",
    "Phase",
    "RiskContext",
    "RiskDecision",
]

Phase = Literal["card_build", "pre_send"]
OwnerKind = Literal["manual", "strategy_run", "agent"]

CheckClass = Literal["hard", "mandate"]
"""D2's two classes.

**hard** can never be approved: no stop, above 5x, the forced-close buffer,
account limits, revenge guards, stale price and market hours. **mandate** is a
guardrail breach or a per-strategy count, and in automatic mode becomes a
one-off confirm card naming the guardrail. Getting this list wrong is the
difference between a limit and a suggestion, so ``docs/DECISIONS.md`` D2 is the
only authority for it.
"""


@dataclass(frozen=True, slots=True)
class Limits:
    """One signed ``risk_limits`` row, as the engine reads it.

    Every figure is in basis points of ``budget_paise`` except the counts and
    the leverage cap. The database holds each default as a CHECK, so a row can
    only ever be at or tighter than these.
    """

    budget_paise: Paise
    scope: Literal["account", "strategy_run", "agent", "manual"] = "manual"
    scope_id: UUID | None = None
    version: int = 1
    per_trade_loss_bps: int = 200
    daily_loss_bps: int = 500
    total_loss_bps: int = 1500
    account_daily_loss_bps: int = 800
    max_leverage: Decimal = Decimal(5)
    max_open_positions: int = 3
    max_trades_per_day: int = 5
    cooldown_after_stop_min: int = 30
    max_stopouts_per_day: int = 2
    expires_at: datetime | None = None
    signed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class GuardState:
    """K2's cooldown and stop-out count, for one instrument on one trading day."""

    last_stop_at: datetime | None = None
    stopouts_today: int = 0


@dataclass(frozen=True, slots=True)
class Mandate:
    """A strategy's or agent's own guardrails, narrower than the signed limits.

    ``None`` on a field means the mandate says nothing about it. A breach of one
    of these is the only kind of block that can become a one-off confirm card
    (D2), which is why it is a separate object from :class:`Limits`.
    """

    instrument_ids: frozenset[UUID] | None = None
    max_size_contracts: int | None = None
    max_leverage: Decimal | None = None


@dataclass(frozen=True, slots=True)
class IntentDraft:
    """The order as code computed it, before anything is sent.

    ``marketable`` is the card builder's answer to "would this take liquidity
    right now?". D2 makes it load-bearing: check 5's 0.5% band applies to
    marketable orders only, and a resting limit or stop entry is exempt.
    """

    user_id: UUID
    instrument_id: UUID
    side: Literal["long", "short"]
    order_type: Literal["market", "limit", "stop_limit"]
    entry: Decimal
    stop: Decimal | None
    size_contracts: int
    leverage: Decimal
    max_loss_paise: Paise
    signal_key: str
    owner_kind: OwnerKind = "manual"
    owner_id: UUID | None = None
    target: Decimal | None = None
    hold_days: Decimal = Decimal(1)
    marketable: bool = True
    is_exit: bool = False
    trade_card_id: UUID | None = None
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE
    """What backs this position. Isolated unless the trader chose cross."""
    set_price: bool = False
    """The trader chose ``entry`` (typed it, or dragged it on the chart). The
    order engine then rests a limit at exactly this price and never re-prices it
    to the touch, which is what it does for every other entry."""


@dataclass(frozen=True, slots=True)
class StopMoveDraft:
    """A stop he wants to move on a position he holds, with both losses computed by code.

    ``side`` is the **position's** side. ``previous_loss_paise`` and
    ``new_loss_paise`` are :func:`fortitude_engine.risk.stoprisk.loss_at_stop_paise`
    at the old and the new stop on what is held (positive is a loss), the same
    figure the Positions screen shows; ``None`` when there is no FX figure.
    """

    user_id: UUID
    instrument_id: UUID
    side: Literal["long", "short"]
    previous_stop: Decimal | None
    new_stop: Decimal
    previous_loss_paise: Paise | None
    new_loss_paise: Paise | None
    trade_card_id: UUID | None = None

    @property
    def widens(self) -> bool:
        """Further from the price: down for a long, up for a short.

        No previous stop counts as widening, so the check fails closed.
        """
        if self.previous_stop is None:
            return True
        if self.side == "long":
            return self.new_stop < self.previous_stop
        return self.new_stop > self.previous_stop


@dataclass(frozen=True, slots=True)
class InstrumentGate:
    """Is this market open, and who is already trading this instrument.

    **Computed, never passed in** (RECONCILE item 6).
    :func:`fortitude_engine.risk.context.gate_for` derives ``market_open`` from
    ``fortitude_core.market_hours`` and the ``market_holidays`` table, and
    :func:`fortitude_engine.risk.context.load_instrument_owner` reads
    ``instrument_owners``. Both used to be ``RiskContext`` parameters with
    fail-**open** defaults — ``market_open: bool = True`` on the one check whose
    job is to stop a trade being placed into a shut market.

    ``market_open`` is the only field a check reads. ``closed_reason``,
    ``next_open_utc`` and ``detail`` are carried for the sentence the trader is
    shown ("US market shut. Price can jump at Monday's open.") and for the
    admin log, which needs to tell a holiday from a Saturday.
    """

    market_open: bool
    instrument_owner: tuple[OwnerKind, UUID | None] | None = None
    closed_reason: object | None = None
    next_open_utc: datetime | None = None
    next_close_utc: datetime | None = None
    detail: str | None = None

    @classmethod
    def shut(cls, *, detail: str) -> InstrumentGate:
        """Fail closed when the hours cannot be computed at all (rule 11)."""
        from fortitude_core.market_hours import ClosedReason

        return cls(market_open=False, closed_reason=ClosedReason.HOLIDAY, detail=detail)


@dataclass(frozen=True, slots=True)
class RiskContext:
    """Everything the eight checks read. Assembled by the engine, never guessed."""

    now: datetime
    spec: InstrumentSpec
    limits: Limits
    gate: InstrumentGate
    guard: GuardState = field(default_factory=GuardState)

    # prices
    mark: Decimal | None = None
    mark_age_seconds: int | None = None
    feed_state: Literal["live", "stale", "unknown"] = "live"
    fx_rate: Decimal | None = None
    funding_rate: Decimal = Decimal(0)

    # wallet
    equity_paise: Paise = ZERO_PAISE
    locked_margin_paise: Paise = ZERO_PAISE
    in_flight_margin_paise: Paise = ZERO_PAISE
    cross_reserve_bps: int = CROSS_RESERVE_BPS

    # losses, all positive numbers meaning "this much has been lost"
    realised_loss_today_paise: Paise = ZERO_PAISE
    unrealised_loss_paise: Paise = ZERO_PAISE
    total_loss_paise: Paise = ZERO_PAISE
    account_loss_today_paise: Paise = ZERO_PAISE
    account_equity_paise: Paise = ZERO_PAISE

    # counts
    open_positions: int = 0
    entries_today: int = 0

    # instrument, owner and gates
    position_is_foreign: bool = False
    duplicate_signal_order_id: str | None = None
    stopped: bool = False
    robustness_passed: bool = True
    mandate: Mandate | None = None

    @property
    def market_open(self) -> bool:
        """``gate.market_open``, so the checks read one name and not two."""
        return self.gate.market_open

    @property
    def instrument_owner(self) -> tuple[OwnerKind, UUID | None] | None:
        return self.gate.instrument_owner


@dataclass(frozen=True, slots=True)
class CheckResult:
    """One check's verdict, the numbers it used, and the sentence he is shown."""

    check: int
    name: str
    passed: bool
    reason_code: str | None = None
    check_class: CheckClass = "hard"
    message: str | None = None
    values: dict[str, str] = field(default_factory=dict)

    def as_json(self) -> dict[str, object]:
        """The shape stored in ``risk_checks.results``."""
        return {
            "check": self.check,
            "name": self.name,
            "passed": self.passed,
            "reason_code": self.reason_code,
            "class": self.check_class,
            "message": self.message,
            "values": dict(self.values),
        }


@dataclass(frozen=True, slots=True)
class RiskDecision:
    """Every check's result, one sentence, and whether he may approve it anyway."""

    passed: bool
    phase: Phase
    results: tuple[CheckResult, ...]
    intent_digest: bytes
    engine_version: str
    message: str | None = None
    approvable: bool = False
    sized_contracts: int | None = None
    max_loss_paise: Paise | None = None

    @property
    def blocking(self) -> tuple[CheckResult, ...]:
        return tuple(result for result in self.results if not result.passed)

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(r.reason_code for r in self.blocking if r.reason_code)

    def as_json(self) -> list[dict[str, object]]:
        return [result.as_json() for result in self.results]
