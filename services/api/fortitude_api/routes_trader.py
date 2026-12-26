"""HTTP routes for the trader screens: marketplace, rules, limits, agent, habit profile.

Thin: parse, call a service function, shape the reply. The ones that change
something are the strategy switch-on, the agent's mandate and the habit clear.
Each needs a signed-in session and the CSRF header, and ``PushOriginGuard``
refuses a state-changing request that says it came from a push or chat channel
(rule 15), whatever the path.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from fortitude_api import (
    agent,
    chat_intent,
    habit,
    kisa,
    limits,
    research_port,
    rules,
    runs,
    strategies,
)
from fortitude_api.routes import CtxDep, CurrentDep

__all__ = ["trader_router"]

trader_router = APIRouter(prefix="/v1")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SwitchOnBody(Strict):
    budget_rupees: int = Field(ge=0, le=100_000_000)
    per_trade_rupees: int | None = Field(default=None, ge=0, le=100_000_000)
    daily_loss_rupees: int | None = Field(default=None, ge=0, le=100_000_000)
    approval: Literal["confirm_each", "automatic"] = "confirm_each"
    version: int | None = Field(default=None, ge=1)
    # The slide. Without it the answer is a preview and nothing is created.
    confirm: bool = False


class ReadbackBody(Strict):
    text: str = Field(max_length=2000)
    instrument: str | None = Field(default=None, max_length=20)
    acknowledged: bool = False


class AmberBody(Strict):
    """One amber value he settled: ``value`` absent means "that figure is right"."""

    case_id: str = Field(max_length=40)
    field: str = Field(max_length=40)
    value: str | None = Field(default=None, max_length=40)


class SaveRuleBody(ReadbackBody):
    # Spec 08: up to 5 cases, each with a handful of amber fields.
    confirm: list[AmberBody] = Field(default_factory=list, max_length=40)
    name: str | None = Field(default=None, max_length=80)
    session_id: str | None = Field(default=None, max_length=64)


class RuleBacktestBody(Strict):
    version: int | None = Field(default=None, ge=1)


class MandateBody(Strict):
    event_types: list[str] = Field(max_length=10)
    instruments: list[str] = Field(max_length=10)
    budget_rupees: int = Field(ge=0, le=100_000_000)
    per_trade_rupees: int | None = Field(default=None, ge=0, le=100_000_000)
    daily_loss_rupees: int | None = Field(default=None, ge=0, le=100_000_000)
    # Anything but "confirm_each" is refused with a sentence; there is no other mode.
    approval: str | None = Field(default=None, max_length=20)
    confirm: bool = False


# --- marketplace ---------------------------------------------------------------


@trader_router.get("/strategies")
async def get_strategies(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await strategies.list_strategies(ctx, tx)


@trader_router.get("/strategies/{slug}")
async def get_strategy(slug: str, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await strategies.card(ctx, tx, slug)


@trader_router.get("/strategies/{slug}/switch-on")
async def get_switch_on(slug: str, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await strategies.switch_on_defaults(ctx, tx, slug)


@trader_router.post("/strategies/{slug}/switch-on")
async def post_switch_on(
    slug: str, body: SwitchOnBody, authed: CurrentDep, ctx: CtxDep
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await strategies.switch_on(
            ctx,
            tx,
            slug,
            budget_rupees=body.budget_rupees,
            per_trade_rupees=body.per_trade_rupees,
            daily_loss_rupees=body.daily_loss_rupees,
            approval=body.approval,
            version=body.version,
            confirm=body.confirm,
        )


# --- rules ---------------------------------------------------------------------
#
# ``/rules/readback`` reads his words back without keeping anything; ``/rules``
# saves what he then confirmed, ``/rules/{id}/versions`` saves an edit of it.
# Both carry his typed words and the amber values he settled, because a draft is
# rebuilt by re-reading his words rather than by storing a parse (see
# ``rules``'s own module docstring and migration 0027).


def _choices(body: SaveRuleBody) -> list[rules.AmberChoice]:
    return [rules.AmberChoice(a.case_id, a.field, a.value) for a in body.confirm]


@trader_router.post("/rules/readback")
async def post_readback(body: ReadbackBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.readback(
            ctx, tx, text=body.text, instrument=body.instrument, acknowledged=body.acknowledged
        )


@trader_router.get("/rules")
async def get_rules(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.list_rules(ctx, tx)


@trader_router.post("/rules")
async def post_rule(body: SaveRuleBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.save_rule(
            ctx,
            tx,
            text=body.text,
            instrument=body.instrument,
            choices=_choices(body),
            acknowledged=body.acknowledged,
            name=body.name,
            session_id=body.session_id,
        )


@trader_router.get("/rules/{rule_id}")
async def get_rule(rule_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.get_rule(ctx, tx, rule_id)


@trader_router.post("/rules/{rule_id}/versions")
async def post_rule_version(
    rule_id: UUID, body: SaveRuleBody, authed: CurrentDep, ctx: CtxDep
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.add_rule_version(
            ctx,
            tx,
            rule_id,
            text=body.text,
            instrument=body.instrument,
            choices=_choices(body),
            acknowledged=body.acknowledged,
            session_id=body.session_id,
        )


@trader_router.post("/rules/{rule_id}/backtest")
async def post_rule_backtest(
    rule_id: UUID, body: RuleBacktestBody, authed: CurrentDep, ctx: CtxDep
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.request_backtest(ctx, tx, rule_id, version=body.version)


@trader_router.get("/rules/{rule_id}/switch-on")
async def get_rule_switch_on(rule_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.switch_on_defaults(ctx, tx, rule_id)


@trader_router.post("/rules/{rule_id}/switch-on")
async def post_rule_switch_on(
    rule_id: UUID, body: SwitchOnBody, authed: CurrentDep, ctx: CtxDep
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.switch_on(
            ctx,
            tx,
            rule_id,
            budget_rupees=body.budget_rupees,
            per_trade_rupees=body.per_trade_rupees,
            daily_loss_rupees=body.daily_loss_rupees,
            approval=body.approval,
            version=body.version,
            confirm=body.confirm,
        )


@trader_router.post("/rules/{rule_id}/pause")
async def post_rule_pause(rule_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.pause_rule(ctx, tx, rule_id)


@trader_router.post("/rules/{rule_id}/resume")
async def post_rule_resume(rule_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await rules.resume_rule(ctx, tx, rule_id)


# --- a run, whichever kind it is (ADR 0015) ------------------------------------


@trader_router.post("/runs/{run_id}/pause")
async def post_run_pause(run_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await runs.pause(ctx, tx, run_id)


@trader_router.post("/runs/{run_id}/resume")
async def post_run_resume(run_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await runs.resume(ctx, tx, run_id)


@trader_router.post("/runs/{run_id}/switch-off")
async def post_run_switch_off(run_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await runs.switch_off(ctx, tx, run_id)


# --- limits --------------------------------------------------------------------


@trader_router.get("/limits")
async def get_limits(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await limits.get_limits(ctx, tx)


# --- agent ---------------------------------------------------------------------


@trader_router.get("/agent/mandate")
async def get_agent_mandate(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await agent.mandate(ctx, tx)


@trader_router.post("/agent/mandate")
async def post_agent_mandate(body: MandateBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await agent.sign_mandate(
            ctx,
            tx,
            event_types=body.event_types,
            instruments=body.instruments,
            budget_rupees=body.budget_rupees,
            per_trade_rupees=body.per_trade_rupees,
            daily_loss_rupees=body.daily_loss_rupees,
            approval=body.approval,
            confirm=body.confirm,
        )


@trader_router.get("/agent/events/{event_id}")
async def get_agent_event(event_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await agent.event_card(ctx, tx, event_id)


@trader_router.get("/agent/activity")
async def get_agent_activity(
    authed: CurrentDep,
    ctx: CtxDep,
    filter: Annotated[str, Query(max_length=20)] = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await agent.activity(ctx, tx, filter, limit)


# --- habit profile -------------------------------------------------------------


@trader_router.post("/habit-profile/clear")
async def post_habit_clear(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await habit.clear_habit_profile(ctx, tx)


# --- news and research (S16, T9) -----------------------------------------------
#
# Reads only. The rows, the move since and the research panels are the worker's
# own views over what it stored. Nothing here says which way to trade.


@trader_router.get("/news")
async def get_news(
    authed: CurrentDep,
    ctx: CtxDep,
    instrument: Annotated[list[str] | None, Query(max_length=10)] = None,
) -> dict[str, Any]:
    return await ctx.news.news(instrument, ctx.now())


@trader_router.get("/research/{symbol}")
async def get_research(symbol: str, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    return await ctx.news.research(symbol, ctx.now())


class AskBody(Strict):
    question: str = Field(max_length=500)


@trader_router.post("/research/{symbol}/ask")
async def post_research_ask(
    symbol: str, body: AskBody, authed: CurrentDep, ctx: CtxDep
) -> dict[str, Any]:
    """'What happened around this move?' (D6). The model orders fact ids; code writes it."""
    async with ctx.store.user(authed.user.id) as tx:
        return await research_port.ask_research(ctx, tx, symbol, body.question)


# --- Ask Kisa ------------------------------------------------------------------
#
# Read-only. Kisa answers from code-computed facts about the product and his own
# account; she declines tips and requests to act, and nothing here can place,
# change or close anything. The answer is ``kisa_answer.v1``.


class KisaAskBody(Strict):
    question: str = Field(max_length=500)
    #: His own previous question, for a follow-up ("and silver?"). Optional, so a
    #: caller that sends only ``question`` is unchanged. Never Kisa's answer.
    previous_question: str | None = Field(default=None, max_length=500)


@trader_router.post("/kisa/ask")
async def post_kisa_ask(body: KisaAskBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await kisa.ask_kisa(ctx, tx, body.question, body.previous_question)


# --- Chat trade: what one typed message is ----------------------------------------
#
# Read-only, like Ask Kisa. The model labels his message (``chat_intent.v1``); code
# checks every value against his words and says what is amber. Nothing here builds
# a card or touches an order: the browser takes the label to the card preview and
# the slide, or to the rules reader with his own words.


class IntentScreen(Strict):
    """The screen he typed from, so "buy this" on the gold chart means gold."""

    instrument: str | None = Field(default=None, max_length=20)


class KisaIntentBody(Strict):
    text: str = Field(min_length=1, max_length=500)
    #: His own previous message, for "how would that have done?". Never Kisa's words.
    previous_text: str | None = Field(default=None, max_length=500)
    screen: IntentScreen | None = None


@trader_router.post("/kisa/intent")
async def post_kisa_intent(body: KisaIntentBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await chat_intent.post_intent(
            ctx,
            tx,
            body.text,
            body.previous_text,
            body.screen.instrument if body.screen else None,
        )
