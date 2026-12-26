"""The first-run gate and the answers that build it (G3, G4, G5, G6).

``gate_state`` is the single place that says what he has left to do. Every app
route calls ``require_gate_complete`` before it does anything, so typing a URL
to a trading screen lands him on whichever step is missing.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fortitude_api import copy
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.routing import DECIDE_ANSWERS, home_route, starting_point_for
from fortitude_api.store import UserTx
from fortitude_core.audit import Actor, Subject

__all__ = [
    "GateStep",
    "accept_terms",
    "answer_decide",
    "first_name",
    "gate_state",
    "mark_notice_viewed",
    "me_payload",
    "require_gate_complete",
    "starting_point_of",
    "terms_card",
]

GateStep = Literal["notice", "terms", "decide", "done"]

_PAPER_ACCOUNT_SCREEN = "S05"


async def gate_state(ctx: Ctx, tx: UserTx) -> GateStep:
    if not await tx.has_consent("terms", ctx.config.terms_version):
        if await tx.event_count("notice_viewed") == 0:
            return "notice"
        return "terms"
    prefs = await tx.get_prefs()
    if prefs is None or not prefs.decide_modes:
        return "decide"
    return "done"


async def require_gate_complete(ctx: Ctx, tx: UserTx) -> None:
    step = await gate_state(ctx, tx)
    if step != "done":
        raise ServiceError(
            403,
            copy.TERMS_UPDATED if step == "terms" else copy.NO_ACCOUNT,
            code="gate",
            extra={"next_step": step},
        )


async def starting_point_of(tx: UserTx) -> str | None:
    """His first answer. It never changes; ``stated_preference`` is the current one."""
    props = await tx.first_event_props("decide_answered")
    value = props.get("starting_point") if props else None
    return value if isinstance(value, str) else None


def terms_card(ctx: Ctx) -> dict[str, Any]:
    return {"version": ctx.config.terms_version, "paragraphs": list(copy.TERMS_PARAGRAPHS)}


async def mark_notice_viewed(ctx: Ctx, tx: UserTx) -> None:
    if await tx.event_count("notice_viewed") == 0:
        await tx.emit("notice_viewed", screen_id="S02")


async def accept_terms(ctx: Ctx, tx: UserTx, version: str) -> bool:
    """One card, one tick, once per version. Returns True if newly recorded."""
    if version != ctx.config.terms_version:
        raise ServiceError(409, copy.TERMS_UPDATED, code="terms_version")
    now = ctx.now()
    added = await tx.add_consent("terms", version, now)
    if added:
        await tx.audit(
            actor=Actor("user", str(tx.user_id)),
            action="consent.accepted",
            subject=Subject("consent", f"terms:{version}"),
            inputs={"kind": "terms", "version": version},
            payload={"kind": "terms", "version": version, "at": now.isoformat()},
            user_id=tx.user_id,
        )
        await tx.emit("terms_accepted", screen_id="S03", props={"version": version})
    return added


async def answer_decide(ctx: Ctx, tx: UserTx, answer: str) -> dict[str, Any]:
    """Save his answer, set the home screen, open the paper account on the first one."""
    if answer not in DECIDE_ANSWERS:
        raise ServiceError(422, copy.CHECK_DETAILS, code="bad_answer")
    if not await tx.has_consent("terms", ctx.config.terms_version):
        raise ServiceError(403, copy.TERMS_UPDATED, code="gate", extra={"next_step": "terms"})

    now = ctx.now()
    before = await tx.get_prefs()
    old = before.decide_modes[0] if before and before.decide_modes else None
    route, fell_back = home_route(answer, ctx.config.unbuilt_screens)

    await tx.upsert_prefs(
        decide_modes=(answer,),
        home_variant=route["home"],
        quiet_start=None,
        quiet_end=None,
        now=now,
    )
    first = await tx.event_count("decide_answered") == 0
    kept = await starting_point_of(tx)
    point = answer if first or kept is None else kept
    await tx.emit(
        "decide_answered",
        screen_id="S04",
        starting_point=starting_point_for(point),
        props={"answer": answer, "starting_point": point},
    )
    if fell_back:
        await tx.emit("route_fallback", screen_id="S04", props={"answer": answer})
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action="preferences.changed",
        subject=Subject("user_preferences", str(tx.user_id)),
        inputs={"field": "decide_modes", "old": old, "new": answer},
        payload={"field": "decide_modes", "old": old, "new": answer},
        user_id=tx.user_id,
    )
    if old is not None and old != answer:
        await tx.emit(
            "settings_changed", props={"field": "decide_modes", "old": old, "new": answer}
        )

    created = False
    if await tx.get_paper_account() is None:
        created = await _open_paper_account(ctx, tx, now)
    return {"route": route, "paper_account_created": created}


async def _open_paper_account(ctx: Ctx, tx: UserTx, now: datetime) -> bool:
    start = ctx.config.paper_default_start_paise
    await ctx.wallet.open_wallet(tx.user_id, start)
    await tx.create_paper_account(start, now)
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action="paper_account.created",
        subject=Subject("paper_account", str(tx.user_id)),
        inputs={"starting_paise": start},
        payload={"starting_paise": start},
        user_id=tx.user_id,
    )
    props: dict[str, Any] = {"starting_paise": start}
    opened = await tx.first_event_props("invite_opened")
    raw = opened.get("opened_at") if opened else None
    if isinstance(raw, str):
        props["seconds_since_invite_opened"] = int(
            (now - datetime.fromisoformat(raw)).total_seconds()
        )
    await tx.emit("paper_account_created", screen_id=_PAPER_ACCOUNT_SCREEN, props=props)
    return True


def first_name(display_name: str | None) -> str | None:
    """The first word of the name he gave when he asked for access, for a greeting.

    Only the first word: home says "Good morning, Asha", and nothing else about
    him needs to travel. None when there is no usable name - never a guess from
    the email address.
    """
    words = (display_name or "").split()
    if not words:
        return None
    first = words[0]
    if "@" in first or len(first) > 30:
        return None
    return first


async def me_payload(ctx: Ctx, tx: UserTx, csrf: str) -> dict[str, Any]:
    user = await tx.get_user()
    assert user is not None
    step = await gate_state(ctx, tx)
    prefs = await tx.get_prefs()
    answer = prefs.decide_modes[0] if prefs and prefs.decide_modes else None
    route, _ = home_route(answer, ctx.config.unbuilt_screens)
    account = await tx.get_paper_account()
    subs = await tx.list_push()
    dismissed = await tx.last_event_at("push_dismissed")
    now = ctx.now()
    banner = not subs and (
        dismissed is None or (now - dismissed).days >= ctx.config.banner_dismiss_days
    )
    return {
        "id": str(user.id),
        "email": user.email,
        "first_name": first_name(user.display_name),
        "role": user.role,
        "next_step": step,
        "csrf": csrf,
        "decide": answer,
        "starting_point": await starting_point_of(tx),
        "route": route,
        "paper_account": None
        if account is None
        else {
            "starting_paise": account.starting_paise,
            "default_risk_paise": ctx.config.risk_for(account.starting_paise),
            "reset_count": account.reset_count,
        },
        "alerts_banner": copy.PUSH_BANNER if banner and step == "done" else None,
    }
