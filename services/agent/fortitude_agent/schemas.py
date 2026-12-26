"""The cards this module speaks: ``mandate.v1``, ``agent_proposal.v1`` and the model replies.

Rule 4: a reply that fails its schema is not shown. Every model here is
``extra="forbid"``, so a reply carrying a field we never asked for (size,
leverage, a rupee figure, a widened limit) fails as a whole.

``agent_proposal.v1`` has **no money field**. ``test_agent_proposal_has_no_money``
walks the generated JSON Schema and fails if any property is named like one.
Stop distance and target are price distances in the instrument's own units, not
money; code turns them into rupees.

Assumption: these live in this service for now. Promoting them to
``packages/schemas/json`` (and regenerating the TS) is a small follow-up that
touches a tree other modules are editing; see docs/schema-requests/module-9.md.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from fortitude_agent.domain import BETA_INSTRUMENTS, EVENT_TYPES

Symbol = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{3,12}$")]
ShortText = Annotated[str, StringConstraints(min_length=1, max_length=160, strip_whitespace=True)]
LineText = Annotated[str, StringConstraints(min_length=1, max_length=140, strip_whitespace=True)]

_STRICT = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------------------
# mandate.v1
# ---------------------------------------------------------------------------
class MandateBody(BaseModel):
    """What he signs. Narrowing is free; widening needs a new signature (A2)."""

    model_config = _STRICT

    schema_name: Literal["mandate.v1"] = "mandate.v1"
    instruments: tuple[Symbol, ...] = Field(min_length=1, max_length=len(BETA_INSTRUMENTS))
    event_types: tuple[Literal["FOMC", "CPI", "JOBS", "EIA", "OPEC", "RBI", "EARNINGS"], ...] = (
        Field(min_length=1, max_length=len(EVENT_TYPES))
    )
    budget_paise: int = Field(gt=0)
    loss_per_trade_bps: int = Field(default=200, gt=0, le=10_000)  # of budget
    daily_loss_bps: int = Field(default=500, gt=0, le=10_000)
    total_loss_bps: int = Field(default=1500, gt=0, le=10_000)
    max_leverage: Decimal = Field(default=Decimal("5"), gt=0, le=Decimal("5"))
    max_open_positions: int = Field(default=3, ge=1, le=10)
    max_trades_per_day: int = Field(default=5, ge=1, le=20)
    approval: Literal["confirm_each", "automatic"] = "confirm_each"

    @model_validator(mode="after")
    def _check(self) -> MandateBody:
        unknown = [s for s in self.instruments if s not in BETA_INSTRUMENTS]
        if unknown:
            raise ValueError(f"not a beta instrument: {', '.join(unknown)}")
        if len(set(self.instruments)) != len(self.instruments):
            raise ValueError("duplicate instrument")
        if len(set(self.event_types)) != len(self.event_types):
            raise ValueError("duplicate event type")
        if (
            self.loss_per_trade_bps > self.daily_loss_bps
            or self.daily_loss_bps > self.total_loss_bps
        ):
            raise ValueError("loss per trade <= daily loss <= total loss must hold")
        return self


# ---------------------------------------------------------------------------
# agent_proposal.v1
# ---------------------------------------------------------------------------
class Invalidation(BaseModel):
    """The condition that would prove the proposal wrong. Code checks it."""

    model_config = _STRICT

    kind: Literal["price_cross", "time", "event_result"]
    # price_cross
    level: Decimal | None = Field(default=None, gt=0)
    direction: Literal["below", "above"] | None = None
    # time
    minutes_after_event: int | None = Field(default=None, ge=1, le=7 * 24 * 60)
    # event_result
    result: Literal["above_forecast", "below_forecast", "in_line"] | None = None

    @model_validator(mode="after")
    def _by_kind(self) -> Invalidation:
        if self.kind == "price_cross":
            if self.level is None or self.direction is None:
                raise ValueError("price_cross needs level and direction")
            if self.minutes_after_event is not None or self.result is not None:
                raise ValueError("price_cross takes only level and direction")
        elif self.kind == "time":
            if self.minutes_after_event is None:
                raise ValueError("time needs minutes_after_event")
            if self.level is not None or self.direction is not None or self.result is not None:
                raise ValueError("time takes only minutes_after_event")
        else:
            if self.result is None:
                raise ValueError("event_result needs result")
            if (
                self.level is not None
                or self.direction is not None
                or self.minutes_after_event is not None
            ):
                raise ValueError("event_result takes only result")
        return self


class AgentProposal(BaseModel):
    """``agent_proposal.v1``. No size, no leverage, no rupee field. Ever."""

    model_config = _STRICT

    schema_name: Literal["agent_proposal.v1"] = "agent_proposal.v1"
    kind: Literal["hedge", "trade", "nothing"]
    instrument: Symbol | None = None
    side: Literal["long", "short"] | None = None
    stop_distance: Decimal | None = Field(default=None, gt=0)
    target_distance: Decimal | None = Field(default=None, gt=0)
    thesis: ShortText | None = None
    case_for: LineText | None = None
    case_against: LineText | None = None
    invalidation: Invalidation | None = None

    @model_validator(mode="after")
    def _complete(self) -> AgentProposal:
        if self.kind == "nothing":
            filled = [
                self.instrument,
                self.side,
                self.stop_distance,
                self.target_distance,
                self.invalidation,
            ]
            if any(v is not None for v in filled):
                raise ValueError("'nothing' carries no instrument, side, stop or invalidation")
            return self
        missing = [
            name
            for name, value in (
                ("instrument", self.instrument),
                ("side", self.side),
                ("stop_distance", self.stop_distance),
                ("thesis", self.thesis),
                ("case_for", self.case_for),
                ("case_against", self.case_against),
                ("invalidation", self.invalidation),
            )
            if value is None
        ]
        if missing:
            # No stop or no invalidation is not a proposal (rule 2: no position without a stop).
            raise ValueError(f"proposal is missing {', '.join(missing)}")
        return self


# ---------------------------------------------------------------------------
# What the model returns
# ---------------------------------------------------------------------------
class Outcome(BaseModel):
    model_config = _STRICT

    label: Annotated[str, StringConstraints(min_length=1, max_length=80, strip_whitespace=True)]
    description: Annotated[
        str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)
    ]
    # Used only to pick which code-computed rupee impact sits beside this outcome.
    scenario: Literal["rise", "fall", "range"]


class EventCardDecision(BaseModel):
    """Event-card reply: 2-3 outcomes in words, then one proposal (maybe 'nothing')."""

    model_config = _STRICT

    outcomes: tuple[Outcome, ...] = Field(min_length=2, max_length=3)
    proposal: AgentProposal

    @model_validator(mode="after")
    def _both_sides(self) -> EventCardDecision:
        if len({o.scenario for o in self.outcomes}) < 2:
            raise ValueError("outcomes must cover more than one side")
        return self


class TriggerDecision(BaseModel):
    """Re-check reply: propose, withdraw an open card, or do nothing."""

    model_config = _STRICT

    action: Literal["propose", "withdraw", "nothing"]
    proposal: AgentProposal | None = None
    withdraw_card_id: Annotated[str, StringConstraints(max_length=64)] | None = None

    @model_validator(mode="after")
    def _shape(self) -> TriggerDecision:
        if self.action == "propose" and (self.proposal is None or self.proposal.kind == "nothing"):
            raise ValueError("propose needs a proposal")
        if self.action != "propose" and self.proposal is not None:
            raise ValueError("only propose carries a proposal")
        if (self.action == "withdraw") != (self.withdraw_card_id is not None):
            raise ValueError("withdraw_card_id goes with withdraw, and only with it")
        return self


def json_schema(model: type[BaseModel]) -> dict[str, Any]:
    return model.model_json_schema()
