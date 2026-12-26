# Generated from packages/schemas/json/chat_intent.v1.json by `make gen-schemas`. Do not edit.

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, ConfigDict, Field


class Kind(Enum):
    """
    trade: open a trade now at the live price. limit: open a trade only when the price reaches a level he named. rule: something that should happen whenever a condition holds (an indicator, a percentage move, a time). backtest: how something would have done in the past. question: anything else.
    """

    trade = "trade"
    limit = "limit"
    rule = "rule"
    backtest = "backtest"
    question = "question"


class Instrument(Enum):
    """
    The market his words name, or null. crude is oil, qqqx the Nasdaq 100, spyx the S&P 500, nvdax Nvidia, tslax Tesla, aaplx Apple.
    """

    gold = "gold"
    silver = "silver"
    crude = "crude"
    qqqx = "qqqx"
    spyx = "spyx"
    nvdax = "nvdax"
    tslax = "tslax"
    aaplx = "aaplx"
    none_type_none = None


class Side(Enum):
    """
    buy for up, long or buy; sell for down, short or sell; null when he did not say.
    """

    buy = "buy"
    sell = "sell"
    none_type_none = None


class ChatIntent(BaseModel):
    """
    What the model may return when it reads one message typed in Chat trade: which kind of thing he asked for, and the few values his own words named. It is a label, never an order: the model has no order tool, every number on the card that follows is computed by code, and code checks each value here against his words before using it. A value code cannot find in his words is dropped; a value the model chose renders amber until he confirms it (rule 4). A reply that fails this schema is treated as a question.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    kind: Kind = Field(
        ...,
        description="trade: open a trade now at the live price. limit: open a trade only when the price reaches a level he named. rule: something that should happen whenever a condition holds (an indicator, a percentage move, a time). backtest: how something would have done in the past. question: anything else.",
    )
    instrument: Instrument = Field(
        ...,
        description="The market his words name, or null. crude is oil, qqqx the Nasdaq 100, spyx the S&P 500, nvdax Nvidia, tslax Tesla, aaplx Apple.",
    )
    side: Side = Field(
        ...,
        description="buy for up, long or buy; sell for down, short or sell; null when he did not say.",
    )
    rupees_at_risk: str | None = Field(
        ...,
        description="Whole rupees he said he would risk or lose, digits only, exactly as he wrote them; null when he did not say.",
        pattern="^[0-9]{1,7}$",
    )
    limit_price_rupees: str | None = Field(
        ...,
        description="The rupee price he named for the entry, digits only, exactly as he wrote it; null when he did not name one.",
        pattern="^[0-9]{1,9}(\\.[0-9]{1,2})?$",
    )
