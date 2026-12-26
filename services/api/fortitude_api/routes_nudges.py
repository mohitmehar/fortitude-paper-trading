"""HTTP routes for nudges against costly habits (T12).

Three routes, all thin:

- ``POST /v1/nudges`` - the nudges for a draft card or a dragged stop. A POST
  because the draft travels in the body (there may be no stored card yet) and
  because it writes the ``nudge_shown`` events. It changes nothing a trade
  depends on.
- ``POST /v1/nudges/choice`` - what he chose on one nudge: go ahead, wait 30
  minutes, cancel. "Wait 30 minutes" holds that card at ``POST /v1/orders``.
- ``PUT /v1/nudges/preferences/{pattern}`` - "Fewer tips like this".

Each needs a signed-in session and the CSRF header. Detection is in
``fortitude_api.nudges``; there is no model call anywhere on this path.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Path
from pydantic import BaseModel, ConfigDict, Field

from fortitude_api import nudge_service
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.nudges import Draft, NudgeView
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.routes import CtxDep, CurrentDep
from fortitude_api.trade import parse_card_id
from fortitude_engine.trading.models import TradeRefusal

__all__ = ["nudge_router"]

nudge_router = APIRouter(prefix="/v1")

Side = Literal["long", "short"]
ActionName = Literal["go_ahead", "wait_30", "cancel"]
PatternName = Literal[
    "revenge_trade",
    "sizing_up_after_a_loss",
    "widening_the_stop",
    "averaging_down",
    "overtrading",
    "late_night",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NudgeRequest(_Strict):
    symbol: Annotated[str, Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_.-]+$")]
    side: Side
    #: What this card risks, in paise (the "most you can lose" he set).
    risk_paise: Annotated[int, Field(ge=1, le=100_000_000)]
    source: Literal["manual", "chart", "strategy", "agent"] = "manual"
    #: The card this is for, when it has been built. Carried on the events.
    card_id: Annotated[str | None, Field(default=None, max_length=40)] = None
    #: A dragged stop's new price. Code compares it with the live stop.
    new_stop: Annotated[
        str | None, Field(default=None, max_length=24, pattern=r"^\d+(\.\d+)?$")
    ] = None
    #: The screen's own reading that the drag moves the stop away, used only
    #: when it sends no price. A soft nudge rests on it, never a block.
    widening_stop: bool = False


class NudgeCostText(_Strict):
    text: str


class NudgeCostPaise(_Strict):
    #: Integer paise as a string; rendered by ``<MoneyText/>``.
    paise: Annotated[str, Field(pattern=r"^-?\d+$")]


class NudgeOut(BaseModel):
    pattern: PatternName
    #: One sentence. Never a direction, a price or a target.
    text: str
    #: Two or three plain reasons, each one sentence.
    reasons: list[str]
    #: From his own trades, once 5 or more show the pattern; else absent.
    cost: list[NudgeCostText | NudgeCostPaise] | None = None
    source: Literal["ai", "fixed"]
    #: He asked for fewer of these; it shows only because it has a cost line.
    fewer: bool
    actions: list[ActionName]


class NudgesOut(BaseModel):
    nudges: list[NudgeOut]


class NudgeChoiceRequest(_Strict):
    card_id: Annotated[str, Field(min_length=1, max_length=40)]
    pattern: PatternName
    action: ActionName


class NudgeChoiceOut(BaseModel):
    action: ActionName
    #: Set for "wait_30": the card cannot be placed before this.
    held_until: datetime | None
    message: str


class NudgePreferenceRequest(_Strict):
    fewer: bool


class NudgePreferenceOut(BaseModel):
    pattern: PatternName
    fewer: bool
    message: str


def _out(view: NudgeView) -> NudgeOut:
    cost: list[NudgeCostText | NudgeCostPaise] | None = None
    if view.cost is not None:
        cost = [
            NudgeCostPaise(paise=part["paise"])
            if "paise" in part
            else NudgeCostText(text=part["text"])
            for part in view.cost.parts
        ]
    return NudgeOut(
        pattern=view.pattern,
        text=view.text,
        reasons=list(view.reasons),
        cost=cost,
        source=view.source,
        fewer=view.fewer,
        actions=["go_ahead", "wait_30", "cancel"],
    )


async def _widens(ctx: Ctx, user_id: UUID, body: NudgeRequest) -> bool:
    """Does the dragged stop move further from the price? Code's answer when it can give one.

    With a price, the live stop decides: lower for a long, higher for a short.
    Without one, or when the position cannot be read, the screen's flag stands.
    """
    if body.new_stop is None:
        return body.widening_stop
    try:
        new = Decimal(body.new_stop)
    except InvalidOperation:
        return body.widening_stop
    try:
        positions = await ctx.trading.positions(user_id)
    except (ServiceError, TradeRefusal):
        return body.widening_stop
    held = next((p for p in positions if p.symbol == body.symbol), None)
    if held is None or held.stop_price is None:
        return body.widening_stop
    return new < held.stop_price if held.side == "long" else new > held.stop_price


@nudge_router.post("/nudges", response_model=NudgesOut)
async def post_nudges(body: NudgeRequest, authed: CurrentDep, ctx: CtxDep) -> NudgesOut:
    uid = authed.user.id
    card_id = parse_card_id(body.card_id) if body.card_id is not None else None
    widening = await _widens(ctx, uid, body)
    draft = Draft(
        symbol=body.symbol,
        side=body.side,
        risk_paise=body.risk_paise,
        source=body.source,
        widening_stop=widening,
    )
    async with ctx.store.user(uid) as tx:
        await require_gate_complete(ctx, tx)
        views = await nudge_service.draft_nudges(ctx, tx, draft)
        for view in views:
            props: dict[str, object] = {
                "nudge": view.pattern,
                "pattern": view.pattern,
                "has_cost": view.cost is not None,
            }
            if card_id is not None:
                props["card_id"] = str(card_id)
            await tx.emit("nudge_shown", props=props)
    return NudgesOut(nudges=[_out(v) for v in views])


@nudge_router.post("/nudges/choice", response_model=NudgeChoiceOut)
async def post_nudge_choice(
    body: NudgeChoiceRequest, authed: CurrentDep, ctx: CtxDep
) -> NudgeChoiceOut:
    card_id = parse_card_id(body.card_id)
    async with ctx.store.user(authed.user.id) as tx:
        await require_gate_complete(ctx, tx)
        action, until, message = await nudge_service.choose(
            ctx, tx, card_id=card_id, pattern_raw=body.pattern, action_raw=body.action
        )
    return NudgeChoiceOut(action=action, held_until=until, message=message)


@nudge_router.put("/nudges/preferences/{pattern}", response_model=NudgePreferenceOut)
async def put_nudge_preference(
    pattern: Annotated[PatternName, Path()],
    body: NudgePreferenceRequest,
    authed: CurrentDep,
    ctx: CtxDep,
) -> NudgePreferenceOut:
    async with ctx.store.user(authed.user.id) as tx:
        await require_gate_complete(ctx, tx)
        message = await nudge_service.set_fewer(ctx, tx, pattern, body.fewer)
    return NudgePreferenceOut(pattern=pattern, fewer=body.fewer, message=message)
