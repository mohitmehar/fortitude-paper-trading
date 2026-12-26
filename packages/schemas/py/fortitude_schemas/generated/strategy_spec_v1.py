# Generated from packages/schemas/json/strategy_spec.v1.json by `make gen-schemas`. Do not edit.

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, ConfigDict, Field, RootModel
from typing import Literal


class Venue(Enum):
    """
    A strategy runs on one venue: fees, funding schedule, contract specs and available symbols all differ between them.
    """

    other = "OTHER"
    delta = "DELTA"
    mocha = "MOCHA"


class Direction(Enum):
    """
    Required, not defaulted. Perps are symmetric, so which side the strategy takes is part of describing it, and defaulting to long would be a silent assumption about real risk.
    """

    long = "long"
    short = "short"


class Timeframe(Enum):
    """
    Bar size the strategy is evaluated on. Perps trade continuously, so bars are anchored to the UTC epoch with no session breaks.
    """

    field_1m = "1m"
    field_5m = "5m"
    field_15m = "15m"
    field_30m = "30m"
    field_1h = "1h"
    field_4h = "4h"
    field_12h = "12h"
    field_1d = "1d"


class Symbol(RootModel[str]):
    root: str = Field(
        ..., description='The venue\'s own symbol, e.g. "BTCUSDT" or "B-XAU_USDT".', min_length=1
    )


class Universe1(BaseModel):
    """
    Which contracts the strategy watches. All must be perpetuals on the chosen venue.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["symbols"]
    symbols: list[Symbol] = Field(..., max_length=100, min_length=1)


class Universe2(BaseModel):
    """
    Which contracts the strategy watches. All must be perpetuals on the chosen venue.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["watchlist"]
    id: str = Field(..., min_length=1)


class UnderlyingClass(Enum):
    """
    Every active perp of this kind on the venue. COMMODITY, INDEX and FX are the TradFi perps.
    """

    crypto = "CRYPTO"
    commodity = "COMMODITY"
    index = "INDEX"
    fx = "FX"


class Universe3(BaseModel):
    """
    Which contracts the strategy watches. All must be perpetuals on the chosen venue.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["class"]
    underlying_class: UnderlyingClass = Field(
        ...,
        description="Every active perp of this kind on the venue. COMMODITY, INDEX and FX are the TradFi perps.",
    )
    top_by_volume: int | None = Field(
        None,
        description="Keep only the most traded, so an untradeable long tail is excluded.",
        ge=1,
        le=100,
    )


class Universe(RootModel[Universe1 | Universe2 | Universe3]):
    root: Universe1 | Universe2 | Universe3 = Field(
        ...,
        description="Which contracts the strategy watches. All must be perpetuals on the chosen venue.",
    )


class Price(Enum):
    """
    "mark" is the venue's reference price, which is what liquidation is assessed on; "index" is the underlying spot index.
    """

    open = "open"
    high = "high"
    low = "low"
    close = "close"
    mark = "mark"
    index = "index"


class Operand1(BaseModel):
    """
    One side of a comparison.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    price: Price = Field(
        ...,
        description='"mark" is the venue\'s reference price, which is what liquidation is assessed on; "index" is the underlying spot index.',
    )


class FieldModel(Enum):
    """
    Perp-specific series. "basis" is mark minus index, the premium the perp trades at.
    """

    volume = "volume"
    turnover = "turnover"
    open_interest = "open_interest"
    funding_rate = "funding_rate"
    basis = "basis"


class Operand2(BaseModel):
    """
    One side of a comparison.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    field: FieldModel = Field(
        ...,
        description='Perp-specific series. "basis" is mark minus index, the premium the perp trades at.',
    )


class Operand3(BaseModel):
    """
    One side of a comparison.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    const: float


class Indicator(Enum):
    sma = "sma"
    ema = "ema"


class Source(Enum):
    open = "open"
    high = "high"
    low = "low"
    close = "close"
    mark = "mark"


class IndicatorOperand1(BaseModel):
    """
    An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    indicator: Indicator
    period: int = Field(..., ge=1, le=1000)
    source: Source | None = "close"
    multiplier: float | None = Field(None, gt=0.0)


class IndicatorOperand2(BaseModel):
    """
    An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    indicator: Literal["sma_volume"]
    period: int = Field(..., ge=1, le=1000)
    multiplier: float | None = Field(
        1, description='"Twice the usual volume" is sma_volume period 20, multiplier 2.', gt=0.0
    )


class IndicatorOperand3(BaseModel):
    """
    An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    indicator: Literal["rsi"]
    period: int = Field(..., ge=2, le=1000)
    source: Source | None = "close"


class Output(Enum):
    macd = "macd"
    signal = "signal"
    histogram = "histogram"


class IndicatorOperand4(BaseModel):
    """
    An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    indicator: Literal["macd"]
    fast: int | None = Field(12, ge=1)
    slow: int | None = Field(26, ge=2)
    signal: int | None = Field(9, ge=1)
    output: Output
    source: Source | None = "close"


class Band(Enum):
    upper = "upper"
    middle = "middle"
    lower = "lower"


class IndicatorOperand5(BaseModel):
    """
    An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    indicator: Literal["bollinger"]
    period: int = Field(..., ge=2, le=1000)
    std_dev: float | None = Field(2, gt=0.0)
    band: Band
    source: Source | None = "close"


class IndicatorOperand6(BaseModel):
    """
    An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    indicator: Literal["atr"]
    period: int = Field(..., ge=1, le=1000)
    multiplier: float | None = Field(
        None,
        description="Volatility-scaled stops are the usual way to size a perp stop, so ATR is first class.",
        gt=0.0,
    )


class Anchor(Enum):
    """
    Perps have no exchange session, so VWAP anchors to the UTC day. The validator rejects it on 12h and 1d bars, where it would just restate the bar.
    """

    utc_day = "utc_day"


class IndicatorOperand7(BaseModel):
    """
    An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    indicator: Literal["vwap"]
    multiplier: float | None = Field(None, gt=0.0)
    anchor: Anchor | None = Field(
        "utc_day",
        description="Perps have no exchange session, so VWAP anchors to the UTC day. The validator rejects it on 12h and 1d bars, where it would just restate the bar.",
    )


class IndicatorOperand(
    RootModel[
        IndicatorOperand1
        | IndicatorOperand2
        | IndicatorOperand3
        | IndicatorOperand4
        | IndicatorOperand5
        | IndicatorOperand6
        | IndicatorOperand7
    ]
):
    root: (
        IndicatorOperand1
        | IndicatorOperand2
        | IndicatorOperand3
        | IndicatorOperand4
        | IndicatorOperand5
        | IndicatorOperand6
        | IndicatorOperand7
    ) = Field(
        ...,
        description="An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.",
    )


class Op(Enum):
    """
    A crossing compares this bar against the previous one, so it needs at least two bars of history.
    """

    field_ = ">"
    field__ = ">="
    field__1 = "<"
    field___1 = "<="
    field___2 = "=="
    crosses_above = "crosses_above"
    crosses_below = "crosses_below"


class ExitCondition1(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    take_profit_pct: float = Field(..., gt=0.0, le=1000.0)


class ExitCondition2(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    stop_loss_pct: float = Field(
        ...,
        description="Percent of the entry price, not of margin. At 10x a 5% stop costs half the margin.",
        gt=0.0,
        le=100.0,
    )


class ExitCondition3(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    stop_loss_atr: float = Field(
        ...,
        description="Stop placed this many ATRs from entry, so it widens in volatile conditions.",
        gt=0.0,
    )
    atr_period: int | None = Field(14, ge=1)


class ExitCondition4(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    trailing_stop_pct: float = Field(..., gt=0.0, le=100.0)


class ExitCondition5(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    max_holding_hours: float = Field(
        ...,
        description="Hours, not days: perps run continuously and funding is charged by the hour-block, so a holding limit in days is the wrong unit.",
        gt=0.0,
        le=87600.0,
    )


class ExitCondition6(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    max_holding_bars: int = Field(..., ge=1, le=100000)


class ExitCondition7(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    funding_exceeds_bps: float = Field(
        ...,
        description="Close when funding turns expensive against the position. Unique to perps, and often the difference between a profitable carry and a slow bleed.",
        gt=0.0,
    )


class MarginMode(Enum):
    """
    Only "isolated" is modelled. Cross margin shares collateral across positions, which the engine does not simulate, so the validator rejects it rather than producing a backtest that cannot liquidate correctly.
    """

    isolated = "isolated"
    cross = "cross"


class Position(BaseModel):
    """
    Leverage is the single biggest determinant of whether this strategy survives, so it is required and shown on the read-back card.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    leverage: float = Field(
        ...,
        description="The validator also checks this against the contract's own maximum on the venue.",
        ge=1.0,
        le=200.0,
    )
    margin_mode: MarginMode = Field(
        ...,
        description='Only "isolated" is modelled. Cross margin shares collateral across positions, which the engine does not simulate, so the validator rejects it rather than producing a backtest that cannot liquidate correctly.',
    )


class Sizing1(BaseModel):
    """
    How much to open. Amounts are in the venue's margin currency, usually USDT.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["fixed_margin"]
    margin: float = Field(
        ..., description="Margin committed per position. Notional is this times leverage.", gt=0.0
    )


class Sizing2(BaseModel):
    """
    How much to open. Amounts are in the venue's margin currency, usually USDT.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["fixed_notional"]
    notional: float = Field(..., gt=0.0)


class Sizing3(BaseModel):
    """
    How much to open. Amounts are in the venue's margin currency, usually USDT.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["percent_of_equity"]
    percent: float = Field(..., gt=0.0, le=100.0)


class Sizing4(BaseModel):
    """
    How much to open. Amounts are in the venue's margin currency, usually USDT.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["risk_per_trade"]
    percent: float = Field(
        ...,
        description="Size derived from the distance to the stop. The validator rejects this without a stop.",
        gt=0.0,
        le=100.0,
    )


class Sizing(RootModel[Sizing1 | Sizing2 | Sizing3 | Sizing4]):
    root: Sizing1 | Sizing2 | Sizing3 | Sizing4 = Field(
        ...,
        description="How much to open. Amounts are in the venue's margin currency, usually USDT.",
    )


class Fees1(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    maker_bps: float = Field(..., ge=-10.0, le=100.0)
    taker_bps: float = Field(..., ge=0.0, le=100.0)


class Fees(RootModel[Literal["venue_default"] | Fees1]):
    root: Literal["venue_default"] | Fees1


class Funding1(BaseModel):
    """
    How funding is treated in a run.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    fixed_rate_per_interval: float = Field(
        ...,
        description="A flat rate, for what-if runs. Positive means longs pay.",
        ge=-0.05,
        le=0.05,
    )


class Funding(RootModel[Literal["actual"] | Funding1 | Literal["ignore"]]):
    root: Literal["actual"] | Funding1 | Literal["ignore"] = Field(
        ..., description="How funding is treated in a run."
    )


class Assumption(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    field: str = Field(
        ...,
        description="Dotted path into this spec, e.g. entry.all[1].right - so the card can highlight the exact line.",
    )
    text: str = Field(..., description="Plain words, as shown on the card.", min_length=1)
    confirmed: bool = Field(
        ...,
        description="False until the trader accepts or changes it. No run may start while any assumption is false.",
    )


class Operand(RootModel[Operand1 | Operand2 | Operand3 | IndicatorOperand]):
    root: Operand1 | Operand2 | Operand3 | IndicatorOperand = Field(
        ..., description="One side of a comparison."
    )


class Comparison(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    left: Operand
    op: Op = Field(
        ...,
        description="A crossing compares this bar against the previous one, so it needs at least two bars of history.",
    )
    right: Operand


class Costs(BaseModel):
    """
    Every real cost. On a perp, funding usually outweighs fees for anything held beyond a few hours.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    fees: Fees
    slippage_bps: float = Field(
        ...,
        description="Basis points of adverse price movement assumed on every fill. 5 bps = 0.05%.",
        ge=0.0,
        le=1000.0,
    )
    funding: Funding


class FortitudeStrategySpec(BaseModel):
    """
    The structured form of a trader's perpetual-futures strategy. The assistant produces this; the read-back card renders exactly this; the backtester and the paper engine execute exactly this. The assistant never emits executable code.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    name: str = Field(
        ..., description="The trader's own name for the strategy.", max_length=120, min_length=1
    )
    version: int = Field(
        ..., description="Increments on every edit. Nothing is ever overwritten.", ge=1
    )
    venue: Venue = Field(
        ...,
        description="A strategy runs on one venue: fees, funding schedule, contract specs and available symbols all differ between them.",
    )
    universe: Universe
    timeframe: Timeframe
    direction: Direction = Field(
        ...,
        description="Required, not defaulted. Perps are symmetric, so which side the strategy takes is part of describing it, and defaulting to long would be a silent assumption about real risk.",
    )
    entry: ConditionGroup = Field(..., description="When to open a position.")
    exit: ExitGroup = Field(
        ...,
        description="When to close it. Evaluated on every bar while a position is open. Liquidation is always an implicit exit and need not be listed.",
    )
    position: Position
    sizing: Sizing
    costs: Costs
    assumptions: list[Assumption] | None = Field(
        [],
        description="Every gap the assistant filled on the trader's behalf. A spec with any unconfirmed assumption must not run - enforced by the validator, not by this schema.",
        validate_default=True,
    )
    notes: str | None = Field(
        None,
        description="Free text from the trader. Never interpreted by the engine.",
        max_length=2000,
    )


class ConditionGroup1(BaseModel):
    """
    Conditions combined with all (AND) or any (OR). Groups nest.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    all: list[Condition] = Field(..., max_length=20, min_length=1)


class ConditionGroup2(BaseModel):
    """
    Conditions combined with all (AND) or any (OR). Groups nest.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    any: list[Condition] = Field(..., max_length=20, min_length=1)


class ExitGroup(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    any: list[ExitCondition] = Field(
        ...,
        description="Whichever triggers first closes the position. Liquidation is always implicit and closes it regardless.",
        max_length=20,
        min_length=1,
    )


class ExitCondition8(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    rule: Condition


class ConditionGroup(RootModel[ConditionGroup1 | ConditionGroup2]):
    root: ConditionGroup1 | ConditionGroup2 = Field(
        ..., description="Conditions combined with all (AND) or any (OR). Groups nest."
    )


class ExitCondition(
    RootModel[
        ExitCondition1
        | ExitCondition2
        | ExitCondition3
        | ExitCondition4
        | ExitCondition5
        | ExitCondition6
        | ExitCondition7
        | ExitCondition8
    ]
):
    root: (
        ExitCondition1
        | ExitCondition2
        | ExitCondition3
        | ExitCondition4
        | ExitCondition5
        | ExitCondition6
        | ExitCondition7
        | ExitCondition8
    )


class Condition(RootModel[Comparison | ConditionGroup]):
    root: Comparison | ConditionGroup


FortitudeStrategySpec.model_rebuild()
ConditionGroup1.model_rebuild()
ConditionGroup2.model_rebuild()
ExitGroup.model_rebuild()
ExitCondition8.model_rebuild()
