# Generated from packages/schemas/json/rules_spec.v1.json by `make gen-schemas`. Do not edit.

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, ConfigDict, Field, RootModel
from typing import Literal


class Timeframe(Enum):
    """
    The bar the rules read. Daily by default. Anything with a clock, a session, or a window under a day needs 1h or 15m; the engine refuses a mismatch rather than guess.
    """

    field_1d = "1d"
    field_1h = "1h"
    field_15m = "15m"


class RulesDecimal(RootModel[str]):
    root: str = Field(..., pattern="^-?[0-9]+(\\.[0-9]+)?$")


class RulesSource(BaseModel):
    """
    Shown on the card as 'Replicates: ...'. An idea and a link, never code.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    idea: str = Field(..., max_length=200, min_length=1)
    url: str = Field(..., pattern="^https://")


class Direction(Enum):
    long = "long"
    short = "short"


class Stop(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    pct_from_entry: RulesDecimal


class Target(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    pct_from_entry: RulesDecimal


class TimeExit(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    after_days: int | None = Field(None, ge=1, le=30)
    after_hours: int | None = Field(
        None, description="Whole hours held; needs an intraday timeframe.", ge=1, le=720
    )


class Op(Enum):
    field__ = "<="
    field___1 = ">="


class RulesCondition1(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["price_change"]
    window_hours: int = Field(..., ge=1, le=720)
    op: Op
    pct: RulesDecimal


class Kind(Enum):
    sma = "sma"
    ema = "ema"


class Op1(Enum):
    above = "above"
    below = "below"
    crosses_above = "crosses_above"
    crosses_below = "crosses_below"


class RulesCondition2(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["ma"]
    kind: Kind
    period: int = Field(..., ge=2, le=200)
    op: Op1


class Op2(Enum):
    field_ = "<"
    field__1 = ">"
    crosses_above = "crosses_above"
    crosses_below = "crosses_below"


class RulesCondition3(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["rsi"]
    period: int = Field(..., ge=2, le=50)
    op: Op2
    level: int = Field(..., ge=1, le=99)


class Op3(Enum):
    breaks_high = "breaks_high"
    breaks_low = "breaks_low"


class RulesCondition4(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["range_break"]
    days: int = Field(..., ge=2, le=100)
    op: Op3


class Op4(Enum):
    at = "at"
    after = "after"
    before = "before"


class Tz(Enum):
    utc = "UTC"
    asia_kolkata = "Asia/Kolkata"
    america_new_york = "America/New_York"


class RulesCondition5(BaseModel):
    """
    The clock at the moment a bar closes (when the decision is made). 'at' is that exact moment, which must be a bar boundary; 'after' is at or past it, 'before' is earlier than it. Intraday timeframes only.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["time_of_day"]
    op: Op4
    time: str = Field(..., pattern="^([01][0-9]|2[0-3]):[0-5][0-9]$")
    tz: Tz


class Day(Enum):
    mon = "mon"
    tue = "tue"
    wed = "wed"
    thu = "thu"
    fri = "fri"
    sat = "sat"
    sun = "sun"


class RulesCondition6(BaseModel):
    """
    The weekday of the moment a bar closes, which is the day the next bar (and so the fill) begins on.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["weekday"]
    days: list[Day] = Field(..., min_length=1)
    tz: Tz


class State(Enum):
    opens = "opens"
    closes = "closes"
    is_open = "is_open"
    is_shut = "is_shut"


class RulesCondition7(BaseModel):
    """
    The US cash session, on New York's clock and the exchange calendar, whatever the instrument: a tokenised stock trades all night but its underlying does not. 'opens' and 'closes' are the exact moment (a bar boundary); 'is_open' and 'is_shut' describe the moment the next bar begins. Intraday timeframes only, and 15m for 'opens' (09:30 is not an hour boundary).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["us_session"]
    state: State


class Op5(Enum):
    crosses_above = "crosses_above"
    crosses_below = "crosses_below"


class RulesCondition8(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["price_level"]
    op: Op5
    price: RulesDecimal


class RulesCondition(
    RootModel[
        RulesCondition1
        | RulesCondition2
        | RulesCondition3
        | RulesCondition4
        | RulesCondition5
        | RulesCondition6
        | RulesCondition7
        | RulesCondition8
    ]
):
    root: (
        RulesCondition1
        | RulesCondition2
        | RulesCondition3
        | RulesCondition4
        | RulesCondition5
        | RulesCondition6
        | RulesCondition7
        | RulesCondition8
    )


class RulesConditionList(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    all_of: list[RulesCondition] = Field(..., max_length=3, min_length=1)


class RulesCase(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    id: str = Field(..., pattern="^[a-z][a-z0-9_]{0,30}$")
    label: str = Field(..., max_length=120, min_length=1)
    direction: Direction
    entry: RulesConditionList
    stop: Stop
    target: Target | None = None
    time_exit: TimeExit | None = None
    signal_exit: RulesConditionList | None = None


class FortitudeRulesSpec(BaseModel):
    """
    A strategy written in Fortitude's own rule vocabulary (Module 8 grammar, the subset the backtester runs: daily, hourly and 15-minute bars): cases of AND-joined conditions with a required stop. Every number that touches money is a decimal string, never a JSON number. Written by a person; the assistant never emits code. Sits beside strategy_spec.v1, which still describes the pre-pivot perps vocabulary.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    name: str = Field(..., max_length=120, min_length=1)
    version: int = Field(..., ge=1)
    instrument: str = Field(
        ...,
        description="One instrument per strategy, by Fortitude's internal key (for example GOLD, NASDAQ100, SP500).",
        min_length=1,
    )
    timeframe: Timeframe = Field(
        ...,
        description="The bar the rules read. Daily by default. Anything with a clock, a session, or a window under a day needs 1h or 15m; the engine refuses a mismatch rather than guess.",
    )
    cases: list[RulesCase] = Field(..., max_length=5, min_length=1)
    source: RulesSource | None = None
