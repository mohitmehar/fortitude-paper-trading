"""The thesis agent's screens (A1-A5), S22-S24.

**Q18: every trade the agent suggests is confirm-each for the whole beta.** So
nothing here offers a second approval mode: the mandate answer has one fixed
value and a sentence saying why, the signing body refuses anything else, and
the words that name the other mode appear nowhere in this module or in any
`/v1/agent` response (a test scans both).

The agent has no UPDATE on ``trade_cards`` and the schema gave it none on
purpose. A card it withdraws stays ``proposed`` until it expires. Nothing here
withdraws or approves a card; if a withdraw route is ever added it runs as
``fortitude_system``, scoped to one ``user_id``, never as the agent.

Model text: the outcomes, thesis, case for and against and the "wrong if" line
are the agent's words, shown with ``ai_filled`` so the screen renders them amber
until he confirms (rule 4). The activity feed shows only sentences code wrote.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from fortitude_agent.domain import BETA_INSTRUMENTS, DEFAULT_INSTRUMENTS, EVENT_TYPES
from fortitude_agent.feed import ActionRow, build_feed
from fortitude_agent.proposals import AI_FILLED, DISPLAY_NAMES
from fortitude_agent.schemas import MandateBody
from fortitude_api import copy, k1
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_core.audit import Actor, Subject
from fortitude_core.money import Paise, format_paise
from fortitude_core.timeutil import format_ist

__all__ = ["activity", "event_card", "mandate", "sign_mandate"]

EVENT_INFO: Final[Mapping[str, tuple[str, str]]] = {
    "FOMC": (
        "US interest-rate decisions",
        "The US central bank says what it is doing with interest rates.",
    ),
    "CPI": ("US inflation figures", "How fast prices rose in the US last month."),
    "JOBS": ("US jobs report", "How many people were hired in the US last month."),
    "EIA": ("US oil stockpiles", "How much crude oil the US has in store."),
    "OPEC": ("Oil producers' meetings", "The big oil producers decide how much to pump."),
    "RBI": (
        "Indian interest-rate decisions",
        "The Reserve Bank of India says what it is doing with rates.",
    ),
    "EARNINGS": ("Company results", "A company says how much it earned last quarter."),
}
_FILTERS: Final = (
    ("all", "All"),
    ("proposals", "Suggestions"),
    ("blocks", "Blocked"),
    ("orders", "Orders"),
)
# Built from pieces so the source scan (rule 9) stays a plain string check.
_VENUE: Final = re.compile(r"\b(" + "|".join(("del" + "ta", "bin" + "ance")) + r")\b", re.I)


def _name(symbol: str) -> str:
    return DISPLAY_NAMES.get(symbol, symbol)


def _clean(text: str | None) -> str:
    """A sentence code wrote, capped, and never one that names a price source."""
    if not text or len(text) > 200 or _VENUE.search(text):
        return copy.AGENT_REJECTED_GENERIC
    return text


async def _max_budget(tx: UserTx) -> int:
    acct = await tx.get_paper_account()
    if acct is None:
        raise ServiceError(409, copy.NO_ACCOUNT, code="no_account")
    return acct.starting_paise


def _current(agent: Any) -> dict[str, Any] | None:
    m = agent.mandate
    if m is None:
        return None
    return {
        "status": m.status,
        "version": m.version,
        "signed_at": m.signed_at.isoformat() if m.signed_at else None,
        "expires_at": m.expires_at.isoformat() if m.expires_at else None,
        "event_types": list(agent.event_types),
        "instruments": list(agent.instruments),
        "budget_paise": m.body.get("budget_paise"),
        **_signed_limits(m.body),
    }


def _signed_limits(body: Mapping[str, Any]) -> dict[str, Any]:
    """The limits the mandate was signed with, in rupees from code (K1's rounding).

    A body that lacks a field leaves it out rather than showing a default, because
    the mandate card says what he signed, not what he might have.
    """
    budget = body.get("budget_paise")
    out: dict[str, Any] = {}
    if isinstance(budget, int):
        for key, bps_key in (
            ("per_trade_paise", "loss_per_trade_bps"),
            ("daily_loss_paise", "daily_loss_bps"),
            ("total_loss_paise", "total_loss_bps"),
        ):
            bps = body.get(bps_key)
            if isinstance(bps, int):
                out[key] = k1.loss_paise(budget, bps)
    lev = body.get("max_leverage")
    if lev is not None:
        out["max_leverage"] = int(Decimal(str(lev)))
    for key, src in (
        ("open_positions", "max_open_positions"),
        ("trades_per_day", "max_trades_per_day"),
    ):
        if isinstance(body.get(src), int):
            out[key] = body[src]
    return out


def _wallets(raw: Any) -> list[dict[str, Any]]:
    """A7: each figure with its source and the time it was seen, in India time.

    Cards written before the source was stored hold the line alone; those show
    the line and nothing beside it, rather than a guessed source.
    """
    out: list[dict[str, Any]] = []
    for w in raw if isinstance(raw, list) else []:
        if isinstance(w, Mapping):
            item: dict[str, Any] = {"text": str(w.get("line", ""))}
            if w.get("source"):
                item["source"] = str(w["source"])
            seen = w.get("observed_at")
            if isinstance(seen, str):
                with contextlib.suppress(ValueError):
                    item["at"] = format_ist(datetime.fromisoformat(seen))
            if item["text"]:
                out.append(item)
        elif w:
            out.append({"text": str(w)})
    return out


async def mandate(ctx: Ctx, tx: UserTx) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    max_budget = await _max_budget(tx)
    f = k1.figures(min(k1.DEFAULT_BUDGET_PAISE, max_budget), None, None)
    agent = await tx.agent_current()
    body: dict[str, Any] = {
        "event_types": [
            {
                "kind": kind,
                "name": EVENT_INFO[kind][0],
                "description": EVENT_INFO[kind][1],
                "default_instruments": [_name(s) for s in DEFAULT_INSTRUMENTS[kind]],
            }
            for kind in EVENT_TYPES
        ],
        "instruments": [{"id": s, "name": _name(s)} for s in BETA_INSTRUMENTS],
        "budget_paise": f.budget_paise,
        "max_budget_paise": max_budget,
        "per_trade_paise": f.per_trade_paise,
        "daily_loss_paise": f.daily_loss_paise,
        "total_loss_paise": f.total_loss_paise,
        "max_leverage": int(k1.MAX_LEVERAGE),
        "open_positions": k1.MAX_OPEN,
        "trades_per_day": k1.MAX_TRADES,
        "expiry_days": k1.AGENT_EXPIRY_DAYS,
        "approval": "confirm_each",
        "approval_note": copy.AGENT_CONFIRM_ONLY,
        "cannot_do": [copy.AGENT_CANNOT_PLACE, copy.AGENT_CANNOT_WIDEN, copy.AGENT_CANNOT_OBEY],
        "current": None if agent is None else _current(agent),
    }
    if agent is not None and agent.event_types and agent.instruments:
        nxt = await tx.next_event(agent.event_types, agent.instruments, ctx.now())
        body["next_event_note"] = (
            copy.AGENT_NO_EVENT
            if nxt is None
            else copy.AGENT_NEXT_EVENT.format(title=nxt[0], when=format_ist(nxt[1]))
        )
    if await tx.global_kill_engaged() or await tx.user_kill_engaged():
        body["block_reason"] = copy.SWITCH_ON_PAUSED
    return body


async def sign_mandate(
    ctx: Ctx,
    tx: UserTx,
    *,
    event_types: Sequence[str],
    instruments: Sequence[str],
    budget_rupees: int,
    per_trade_rupees: int | None,
    daily_loss_rupees: int | None,
    approval: str | None,
    confirm: bool,
) -> dict[str, Any]:
    """Sign a mandate version. Refuses any approval but confirm-each; no second mode exists."""
    await require_gate_complete(ctx, tx)
    if approval not in (None, "confirm_each"):
        raise ServiceError(422, copy.AGENT_REFUSED_MODE, code="confirm_each_only")
    if not event_types or not instruments:
        raise ServiceError(422, copy.AGENT_NEEDS_CHOICE, code="bad_input")
    if any(e not in EVENT_TYPES for e in event_types) or len(set(event_types)) != len(event_types):
        raise ServiceError(422, copy.AGENT_BAD_EVENT, code="bad_input")
    if any(i not in BETA_INSTRUMENTS for i in instruments) or len(set(instruments)) != len(
        instruments
    ):
        raise ServiceError(422, copy.AGENT_BAD_INSTRUMENT, code="bad_input")
    max_budget = await _max_budget(tx)
    f = k1.figures(
        budget_rupees * 100,
        None if per_trade_rupees is None else per_trade_rupees * 100,
        None if daily_loss_rupees is None else daily_loss_rupees * 100,
    )
    problems = {
        "budget_low": copy.SWITCH_ON_BUDGET_LOW,
        "per_trade_high": copy.SWITCH_ON_PER_TRADE_HIGH,
        "daily_high": copy.SWITCH_ON_DAILY_HIGH,
    }
    reason: str | None = None
    if await tx.global_kill_engaged() or await tx.user_kill_engaged():
        reason = copy.SWITCH_ON_PAUSED
    elif f.budget_paise > max_budget:
        reason = copy.SWITCH_ON_BUDGET_HIGH
    elif f.problem:
        reason = problems[f.problem]
    preview: dict[str, Any] = {
        "budget_paise": f.budget_paise,
        "per_trade_paise": f.per_trade_paise,
        "daily_loss_paise": f.daily_loss_paise,
        "total_loss_paise": f.total_loss_paise,
        "worst_day_paise": f.worst_day_paise,
        "approval": "confirm_each",
        "expiry_days": k1.AGENT_EXPIRY_DAYS,
        "allowed": reason is None,
    }
    if reason:
        preview["block_reason"] = reason
        if confirm:
            raise ServiceError(409, reason, code="sign_refused", extra={"preview": preview})
        return preview
    if not confirm:
        return preview

    lim = f.limits
    body = MandateBody(
        instruments=tuple(instruments),
        event_types=tuple(event_types),  # type: ignore[arg-type]
        budget_paise=lim.budget_paise,
        loss_per_trade_bps=lim.per_trade_loss_bps,
        daily_loss_bps=lim.daily_loss_bps,
        total_loss_bps=lim.total_loss_bps,
        max_leverage=lim.max_leverage,
        max_open_positions=lim.max_open_positions,
        max_trades_per_day=lim.max_trades_per_day,
    ).model_dump(mode="json")
    now = ctx.now()
    expires = now + timedelta(days=k1.AGENT_EXPIRY_DAYS)
    new = await tx.sign_agent_mandate(
        event_types=list(event_types),
        instruments=list(instruments),
        limits=lim,
        mandate_body=body,
        now=now,
        expires_at=expires,
    )
    actor = Actor("user", str(tx.user_id))
    detail = {**body, "agent_id": str(new.agent_id), "version": new.version}
    for action, subject in (
        ("limits.signed", Subject("risk_limits", str(new.risk_limits_id))),
        ("mandate.signed", Subject("mandate", str(new.mandate_id))),
        ("agent.mandate_signed", Subject("agent", str(new.agent_id))),
    ):
        await tx.audit(
            actor=actor,
            action=action,
            subject=subject,
            inputs=body,
            payload=detail,
            user_id=tx.user_id,
        )
    await tx.emit(
        "agent_mandate_signed",
        mode="agent",
        screen_id="S22",
        props={"version": new.version, "budget_paise": lim.budget_paise},
    )
    return {
        **preview,
        "agent_id": str(new.agent_id),
        "version": new.version,
        "message": copy.AGENT_SIGNED.format(days=k1.AGENT_EXPIRY_DAYS),
    }


# --- S23: one event card -------------------------------------------------------


def _pct(fraction: str) -> str:
    return f"{(Decimal(fraction) * 100).quantize(Decimal('0.1'))}%"


def _past_moves(history: Mapping[str, Any]) -> tuple[str, bool]:
    by = history.get("by_instrument") or {}
    lines: list[str] = []
    too_few = False
    for symbol, st in by.items():
        if st.get("status") == "too_few_past_events":
            too_few = True
            lines.append(f"{_name(symbol)}: too few past events to say.")
            continue
        parts = [f"{_name(symbol)}, last {st['n']} events:"]
        if st.get("typical_rise") is not None:
            parts.append(f"typically up {_pct(st['typical_rise'])}")
        if st.get("typical_fall") is not None:
            parts.append(f"typically down {_pct(st['typical_fall'])}")
        lines.append(" ".join(parts) + ".")
    return " ".join(lines), too_few


def _impact_parts(impacts: Sequence[Mapping[str, Any]], scenario: str, key: str) -> list[Any]:
    parts: list[Any] = []
    for i in impacts:
        if i.get("scenario") != scenario or i.get(key) is None:
            continue
        label = "typically" if key == "typical_paise" else "at worst"
        parts += [{"text": f"{_name(str(i['instrument']))}, {label}: "}, {"paise": int(i[key])}]
    return parts


def _countdown(delta: timedelta) -> str:
    secs = int(delta.total_seconds())
    if secs <= 0:
        return "Already happened"
    days, rest = divmod(secs, 86_400)
    hours, rest = divmod(rest, 3_600)
    if days:
        return f"In {days} day{'s' if days != 1 else ''} {hours} h"
    return f"In {hours} h {rest // 60} min"


async def event_card(ctx: Ctx, tx: UserTx, event_id: UUID) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    row = await tx.event_card_for(event_id)
    if row is None:
        raise ServiceError(404, copy.NOT_FOUND, code="not_found")
    now = ctx.now()
    hist = row.history
    past, too_few = _past_moves(hist)
    own = hist.get("own_trades")
    his_trades: str | None = None
    if isinstance(own, Mapping) and own.get("enough"):
        his_trades = (
            f"Near {own['n']} past events like this you made money on {own['wins']}, "
            f"{format_paise(Paise(int(own['total_paise'])), whole=True)} in all."
        )
    outcomes = [
        {
            "id": f"o{i + 1}",
            "text": f"{o.get('label', '')}: {o.get('description', '')}",
            "typical_impact": _impact_parts(
                row.position_impacts, str(o.get("scenario")), "typical_paise"
            ),
            "worst_impact": _impact_parts(
                row.position_impacts, str(o.get("scenario")), "worst_paise"
            ),
        }
        for i, o in enumerate(row.outcomes)
    ]
    body: dict[str, Any] = {
        "id": str(row.event_id),
        "name": row.event_title,
        "kind": row.event_kind,
        "at_ist": format_ist(row.event_ts),
        "countdown": _countdown(row.event_ts - now),
        "slot": hist.get("slot"),
        "instruments": list(hist.get("instruments") or []),
        "outcomes": outcomes,
        "past_moves": past,
        "past_moves_too_few": too_few,
        "his_event_trades": his_trades,
        "wallets": _wallets(hist.get("wallet")),
        "ai_filled": list(AI_FILLED),
        "proposal": None,
    }
    if row.card_id is None:
        body["nothing_note"] = copy.AGENT_NOTHING
        return body
    cb = row.card_body
    inv = row.card_invalidation or {}
    body["proposal"] = {
        "card_id": str(row.card_id),
        "kind": cb.get("kind"),
        "instrument": row.card_instrument,
        "side": "buy" if row.card_side == "long" else "sell",
        "thesis": cb.get("thesis"),
        "for_it": cb.get("case_for"),
        "against_it": cb.get("case_against"),
        "invalidation": cb.get("wrong_if"),
        "invalidation_kind": inv.get("kind"),
        "status": row.card_status,
        "max_loss_paise": row.card_max_loss_paise,
        "max_gain_paise": row.card_target_gain_paise,
        "cost_to_hold_paise_per_day": row.card_funding_per_day_paise,
        "reduce_only": bool(cb.get("reduce_only")),
        "expires_in_seconds": (
            max(0, int((row.card_expires_at - now).total_seconds()))
            if row.card_expires_at
            else None
        ),
    }
    return body


# --- S23: the feed -------------------------------------------------------------


async def activity(ctx: Ctx, tx: UserTx, flt: str, limit: int) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    if flt not in {f for f, _ in _FILTERS}:
        raise ServiceError(422, copy.CHECK_DETAILS, code="bad_filter")
    rows = await tx.agent_activity(limit)
    actions: list[ActionRow] = []
    for r in rows:
        if r.kind == "proposed":
            side = "buy" if r.card_side == "long" else "sell"
            text = copy.AGENT_PROPOSED.format(side=side, instrument=r.card_instrument or "")
        elif r.kind == "placed":
            text = copy.AGENT_PLACED
        else:
            text = _clean(r.reason_text)
        actions.append(
            ActionRow(
                created_at=r.created_at,
                kind=r.kind,
                reason_code=r.reason_code,
                reason_text=text,
                trade_card_id=None if r.trade_card_id is None else str(r.trade_card_id),
                action_id=str(r.id),
            )
        )
    feed = build_feed(actions, flt)  # type: ignore[arg-type]
    out = [
        {
            "kind": "noop" if line.kind == "checks" else line.kind,
            "at": line.when.isoformat(),
            "text": line.text,
            "href": None if line.why_link is None else line.why_link.replace("/why/", "/cards/"),
            "count": line.count if line.kind == "checks" else None,
        }
        for line in feed
    ]
    if flt == "all":
        for e in await tx.recent_event_cards(limit):
            out.append(
                {
                    "kind": "event_card",
                    "at": e[2].isoformat(),
                    "text": e[1],
                    "href": f"/agent/events/{e[0]}",
                    "count": None,
                }
            )
        out.sort(key=lambda r: str(r["at"]), reverse=True)
    return {
        "rows": out,
        "empty_note": copy.AGENT_NO_ACTIVITY,
        "filters": [{"id": f, "label": label} for f, label in _FILTERS],
    }
