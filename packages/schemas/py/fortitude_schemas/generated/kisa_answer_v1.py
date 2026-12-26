# Generated from packages/schemas/json/kisa_answer.v1.json by `make gen-schemas`. Do not edit.

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, ConfigDict, Field


class Status(Enum):
    answered = "answered"
    declined = "declined"
    abstained = "abstained"


class Reason(Enum):
    """
    Why it was declined or abstained; empty when answered.
    """

    field_ = ""
    tip_request = "tip_request"
    action_request = "action_request"
    empty = "empty"
    too_long = "too_long"
    cost_cap = "cost_cap"
    model_unavailable = "model_unavailable"
    invalid_reply = "invalid_reply"
    no_facts = "no_facts"


class Sentence(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    text: str = Field(..., max_length=600, min_length=1)
    facts: list[str]


class Fact(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    id: str
    tool: str
    label: str
    value: str
    href: str | None = None


class Link(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    href: str = Field(..., pattern="^/[A-Za-z0-9/_-]*$")
    label: str


class KisaAnswer(BaseModel):
    """
    What POST /v1/kisa/ask returns. Every sentence was assembled by code: fixed wording for a decline or an abstention, or the model's plain words with each figure substituted from a code-computed fact. Every figure in a sentence appears in one of the cited facts. Kisa reads only: nothing here places, changes or closes anything.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    status: Status
    reason: Reason = Field(
        ..., description="Why it was declined or abstained; empty when answered."
    )
    sentences: list[Sentence] = Field(..., max_length=4)
    facts: list[Fact] = Field(
        ...,
        description="The code-computed facts the sentences cite, so a screen can show where each figure came from.",
    )
    links: list[Link] = Field(..., max_length=4)
    tools_used: list[str]
    note: str
    asked_at: str
