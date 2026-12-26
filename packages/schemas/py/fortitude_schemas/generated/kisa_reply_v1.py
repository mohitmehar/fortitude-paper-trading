# Generated from packages/schemas/json/kisa_reply.v1.json by `make gen-schemas`. Do not edit.

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, ConfigDict, Field, RootModel


class Verdict(Enum):
    """
    decline_advice: he asked for a tip, a direction or a prediction. decline_action: he asked Kisa to place, change or close something. cannot_answer: the facts do not answer it.
    """

    answer = "answer"
    decline_advice = "decline_advice"
    decline_action = "decline_action"
    cannot_answer = "cannot_answer"


class Fact(RootModel[str]):
    root: str = Field(..., pattern="^f[0-9]{1,2}$")


class Sentence(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    text: str = Field(
        ...,
        description="Plain words. Figures only as {fN} placeholders naming a fact id.",
        max_length=240,
        min_length=1,
    )
    facts: list[Fact] = Field(..., max_length=6)


class Link(Enum):
    field_home = "/home"
    field_positions = "/positions"
    field_limits = "/limits"
    field_rules = "/rules"
    field_news = "/news"
    field_trade_ticket = "/trade/ticket"
    field_trade_card = "/trade/card"
    field_strategies = "/strategies"
    field_activity = "/activity"
    field_agent = "/agent"
    field_automate = "/automate"
    field_settings = "/settings"
    field_stop = "/stop"
    field_feedback = "/feedback"


class KisaModelReply(BaseModel):
    """
    What the model may return when it answers a question to Kisa: a verdict, up to four short sentences that cite code-computed facts by id, and up to three links from a fixed list. Every figure in an answer is a {fN} placeholder that code replaces with the fact's own value; the model writes no digit, no number word, no link of its own and no instruction to trade. A reply that fails this schema, or the code checks after it, is not shown (rule 4).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    verdict: Verdict = Field(
        ...,
        description="decline_advice: he asked for a tip, a direction or a prediction. decline_action: he asked Kisa to place, change or close something. cannot_answer: the facts do not answer it.",
    )
    sentences: list[Sentence] = Field(..., max_length=4)
    links: list[Link] = Field(..., max_length=3)
