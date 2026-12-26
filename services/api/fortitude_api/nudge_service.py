"""The nudges' glue (T12): read his history, ask the detectors, record his choice.

``fortitude_api.nudges`` decides; this file only fetches what it needs from the
store and writes what he chose. Three things are written, all his alone:

- ``nudge_events`` - the nudge he was shown on a card and what he did about it
  (append-only, 0024). A ``wait_30`` row is also the hold: ``refuse_if_held``
  refuses that card at the order route until the hold has run out.
- ``trade_pattern_tags`` - the habit a trade showed, tagged when the entry goes
  through (and when an open stop is widened). These are the trades the cost
  lines count, and what the habit-profile clear stamps ``cleared_at`` on, so a
  clear resets the counts *and* the costs without touching a fill.
- ``nudge_preferences`` - "Fewer tips like this", per pattern (0035).

**Why the hold is on the card and not on the instrument.** Spec 04's default:
"Wait 30 minutes" holds only that card. A card expires in ten minutes anyway,
so in practice the hold means this card is never placed and the one he comes
back to is built fresh at the price of the moment - which is what the spec
asks for ("re-priced on return"). Holding every new entry on the instrument
would turn a soft nudge into a block, which spec 04 rules out.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from uuid import UUID

import structlog

from fortitude_api import copy
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.nudges import (
    ACTIONS,
    PATTERNS,
    Action,
    Draft,
    NudgeRules,
    NudgeView,
    Pattern,
    Source,
    detect,
    evaluate,
)
from fortitude_api.store import UserTx
from fortitude_api.store_nudges import CardBrief
from fortitude_core.audit import Actor, Subject
from fortitude_core.timeutil import to_ist

__all__ = [
    "choose",
    "draft_nudges",
    "patterns_for_card",
    "refuse_if_held",
    "set_fewer",
    "tag_entry",
    "tag_widened_stop",
]

log = structlog.get_logger(__name__)


def _clock(moment: datetime) -> str:
    """ "14:35 IST": a time later today on his clock."""
    return f"{to_ist(moment):%H:%M} IST"


def _rules(ctx: Ctx) -> NudgeRules:
    return NudgeRules.from_config(ctx.config)


async def _quiet(tx: UserTx) -> tuple[time, time] | None:
    """His own quiet hours if he set them; otherwise the configured default."""
    prefs = await tx.get_prefs()
    return None if prefs is None else (prefs.quiet_start, prefs.quiet_end)


async def draft_nudges(ctx: Ctx, tx: UserTx, draft: Draft) -> list[NudgeView]:
    """The nudges for this draft, from his own history and his own tags."""
    now = ctx.now()
    since = now - timedelta(days=ctx.config.nudge_history_days)
    history = await tx.nudge_history(since)
    tags = await tx.nudge_tags()
    fewer = await tx.nudge_fewer()
    return evaluate(draft, history, tags, fewer, now, _rules(ctx), await _quiet(tx))


def _draft_from_card(brief: CardBrief) -> Draft:
    # Anything that did not come from his own tap (rules, a strategy, the agent)
    # is covered by its mandate and gets no nudge (spec 04).
    source: Source = (
        "chart"
        if brief.source_kind == "chart"
        else "manual"
        if brief.source_kind == "manual"
        else "strategy"
    )
    return Draft(
        symbol=brief.symbol, side=brief.side, risk_paise=brief.max_loss_paise, source=source
    )


async def patterns_for_card(ctx: Ctx, tx: UserTx, brief: CardBrief) -> list[Pattern]:
    """Every pattern the card matches - all of them, not only the two shown.

    Read before the order goes out, so the entry it is about to make is not yet
    in his history.
    """
    now = ctx.now()
    since = now - timedelta(days=ctx.config.nudge_history_days)
    history = await tx.nudge_history(since)
    matches = detect(_draft_from_card(brief), history, now, _rules(ctx), await _quiet(tx))
    return [m.pattern for m in matches]


def _parse_pattern(raw: str) -> Pattern:
    for pattern in PATTERNS:
        if pattern == raw:
            return pattern
    raise ServiceError(422, copy.NUDGE_UNKNOWN_PATTERN, code="unknown_pattern")


def _parse_action(raw: str) -> Action:
    for action in ACTIONS:
        if action == raw:
            return action
    raise ServiceError(422, copy.NUDGE_UNKNOWN_PATTERN, code="unknown_action")


async def choose(
    ctx: Ctx, tx: UserTx, *, card_id: UUID, pattern_raw: str, action_raw: str
) -> tuple[Action, datetime | None, str]:
    """Record what he chose on one nudge. Returns the action, the hold's end, the sentence.

    The cost line stored with it is recomputed here by code from his trades,
    never taken from the request.
    """
    pattern = _parse_pattern(pattern_raw)
    action = _parse_action(action_raw)
    brief = await tx.card_brief(card_id)
    if brief is None:
        raise ServiceError(404, copy.NUDGE_UNKNOWN_CARD, code="unknown_card")
    now = ctx.now()
    shown = next(
        (v for v in await draft_nudges(ctx, tx, _draft_from_card(brief)) if v.pattern == pattern),
        None,
    )
    cost = [dict(p) for p in shown.cost.parts] if shown is not None and shown.cost else []
    await tx.record_nudge_choice(
        card_id=card_id,
        pattern=pattern,
        action=action,
        wording_source="fixed",
        cost=cost,
        now=now,
    )
    until = now + timedelta(minutes=ctx.config.nudge_hold_minutes) if action == "wait_30" else None
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action="nudge.chosen",
        subject=Subject("trade_card", str(card_id)),
        inputs={"pattern": pattern, "action": action},
        payload={"held_until": until.isoformat() if until else None, "has_cost": bool(cost)},
        user_id=tx.user_id,
    )
    await tx.emit(
        "nudge_chosen",
        props={"card_id": str(card_id), "nudge": pattern, "pattern": pattern, "action": action},
    )
    if action == "wait_30" and until is not None:
        message = copy.NUDGE_HELD.format(until=_clock(until))
    elif action == "cancel":
        message = copy.NUDGE_CANCELLED
    else:
        message = copy.NUDGE_WENT_AHEAD
    return action, until, message


async def refuse_if_held(ctx: Ctx, tx: UserTx, card_id: UUID) -> None:
    """The server half of "Wait 30 minutes": this card does not go out until it has run.

    Only ever called on the entry path. A cancel, a stop or a close is never
    held (rule 11).
    """
    now = ctx.now()
    hold = timedelta(minutes=ctx.config.nudge_hold_minutes)
    chosen = await tx.nudge_hold_since(card_id, now - hold)
    if chosen is None:
        return
    until = chosen + hold
    log.info("nudge.hold_refused", card_id=str(card_id), until=until.isoformat())
    raise ServiceError(
        409,
        copy.NUDGE_HOLD_REFUSAL.format(until=_clock(until)),
        code="nudge_hold",
        extra={"held_until": until.isoformat()},
    )


async def tag_entry(ctx: Ctx, user_id: UUID, brief: CardBrief, patterns: list[Pattern]) -> int:
    """Tag the position this entry opened (or added to) with what it matched.

    A failure here is logged and swallowed: the order has already gone through,
    and a missing habit tag must never turn a placed trade into an error. An
    entry that is resting and not filled has no position yet, so it is not
    tagged.
    """
    if not patterns:
        return 0
    try:
        async with ctx.store.user(user_id) as tx:
            return await tx.tag_open_position(brief.instrument_id, patterns, ctx.now())
    except Exception:
        log.warning("nudge.tag_failed", card_id=str(brief.card_id), patterns=patterns)
        return 0


async def tag_widened_stop(ctx: Ctx, user_id: UUID, symbol: str) -> int:
    """He moved an open stop away from the price: the position shows the habit."""
    try:
        async with ctx.store.user(user_id) as tx:
            return await tx.tag_open_position_by_symbol(symbol, ["widening_the_stop"], ctx.now())
    except Exception:
        log.warning("nudge.tag_failed", symbol=symbol, patterns=["widening_the_stop"])
        return 0


async def set_fewer(ctx: Ctx, tx: UserTx, pattern_raw: str, fewer: bool) -> str:
    pattern = _parse_pattern(pattern_raw)
    now = ctx.now()
    await tx.set_nudge_fewer(pattern, fewer, now)
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action="nudge.preference_changed",
        subject=Subject("nudge_preference", pattern),
        inputs={"pattern": pattern, "fewer": fewer},
        payload={"at": now.isoformat()},
        user_id=tx.user_id,
    )
    return copy.NUDGE_FEWER_ON if fewer else copy.NUDGE_FEWER_OFF
