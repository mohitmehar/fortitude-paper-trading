"""The alerts centre (N1, N2), S29-S30.

An alert is a row in his own table, written in the same transaction as the
thing it is about (rule 6), and optionally pushed to his phone.

**Rule 15.** Push and any chat channel carry an alert, a link and the STOP word.
Nothing else. They never approve a card, sign a mandate or widen one. That is
held in three places: the payload builders below can only produce those three
fields; a deep link must be a plain page path; and ``pushguard`` refuses any
state-changing request that says it came from a push or chat channel.

Quiet hours (N2) are his wall-clock window in Asia/Kolkata, 23:00 to 07:00 by
default. An alert that arrives inside them is **held**, not dropped: it is
stored at once, so the alerts centre shows it, and the push goes out when the
window ends. A critical alert ignores quiet hours.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import timedelta
from typing import Any, Final, Literal
from uuid import UUID

from fortitude_api import copy
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.store import PushSub, UserTx
from fortitude_core.audit import Actor, Subject
from fortitude_core.timeutil import IST, in_quiet_hours

__all__ = [
    "RUN_ALERT_KINDS",
    "STOP_WORD",
    "chat_text",
    "flush_held",
    "in_quiet_hours",
    "list_alerts",
    "open_alert",
    "push_payload",
    "push_unsent_critical",
    "push_unsent_runs",
    "raise_alert",
    "valid_deep_link",
]

STOP_WORD: Final = "STOP"

# A deep link opens a page. It is never an endpoint that changes anything.
_LINK = re.compile(
    r"^(?:/home|/alerts|/(?:alerts|cards|positions|summary)/[A-Za-z0-9_.\-]+"
    r"|/orders/[A-Za-z0-9_.\-]+/why|/automate/review/[A-Za-z0-9\-]+)$"
)
QuietPolicy = Literal["hold", "skip_push"]

#: What the engine raises for a switched-on strategy or rule: it asks, or it closed a trade.
RUN_ALERT_KINDS: Final = ("strategy_signal", "strategy_exit")
#: As long as the shortest question stays open. (Assumption)
RUN_ALERT_FRESH: Final = timedelta(minutes=10)


def valid_deep_link(link: str | None) -> bool:
    if link is None:
        return True
    return bool(_LINK.match(link)) and ".." not in link and len(link) <= 200


def push_payload(*, title: str, body: str, deep_link: str | None) -> dict[str, str]:
    """The only shape that goes to a phone: title, body and a page link."""
    if not valid_deep_link(deep_link):
        raise ValueError("a push link must be a plain page path")
    out = {"title": title, "body": body}
    if deep_link:
        out["deep_link"] = deep_link
    return out


def chat_text(*, title: str, body: str, link: str | None) -> str:
    """A chat channel's message: the alert, a link, and how to stop."""
    parts = [title, body]
    if link:
        parts.append(link)
    parts.append(f"Reply {STOP_WORD} to pause everything.")
    return "\n".join(p for p in parts if p)


async def _send_all(ctx: Ctx, tx: UserTx, payload: Mapping[str, str]) -> int:
    sent = 0
    now = ctx.now()
    subs: list[PushSub] = await tx.list_push()
    for sub in subs:
        result = await ctx.push.send(
            endpoint=sub.endpoint,
            p256dh=sub.p256dh,
            auth=sub.auth,
            payload=dict(payload),
        )
        if result.outcome == "gone":
            await tx.delete_push(sub.id)
        elif result.ok:
            await tx.record_push_result(sub.id, ok=True, now=now)
            sent += 1
        else:
            await tx.record_push_result(sub.id, ok=False, now=now)
    return sent


async def raise_alert(
    ctx: Ctx,
    tx: UserTx,
    *,
    kind: str,
    title: str,
    body: str,
    deep_link: str | None = None,
    payload: Mapping[str, Any] | None = None,
    dedupe_key: str | None = None,
    critical: bool = False,
    ignores_quiet_hours: bool = False,
    if_quiet: QuietPolicy = "hold",
) -> UUID | None:
    """Store an alert and push it unless quiet hours say wait. None if it was a repeat."""
    if not valid_deep_link(deep_link):
        raise ValueError("an alert link must be a plain page path")
    if dedupe_key and await tx.find_alert_by_dedupe(dedupe_key):
        return None
    now = ctx.now()
    ignores = critical or ignores_quiet_hours
    prefs = await tx.get_prefs()
    quiet = (
        not ignores
        and prefs is not None
        and in_quiet_hours(now, prefs.quiet_start, prefs.quiet_end)
    )
    stored: dict[str, Any] = dict(payload or {})
    if dedupe_key:
        stored["dedupe_key"] = dedupe_key
    held = quiet and if_quiet == "hold"
    alert_id = await tx.insert_alert(
        kind=kind,
        severity="critical" if critical else "normal",
        ignores_quiet_hours=ignores,
        title=title,
        body=body,
        deep_link=deep_link,
        payload=stored,
        held=held,
        now=now,
    )
    await tx.audit(
        actor=Actor("system", "api"),
        action="alert.raised",
        subject=Subject("alert", str(alert_id)),
        inputs={"alert_id": str(alert_id), "kind": kind, "held": held, "quiet": quiet},
        payload={"alert_id": str(alert_id), "kind": kind},
        user_id=tx.user_id,
    )
    if not quiet:
        sent = await _send_all(ctx, tx, push_payload(title=title, body=body, deep_link=deep_link))
        if sent:
            await tx.release_alert(alert_id, pushed_at=now)
    return alert_id


async def flush_held(ctx: Ctx, tx: UserTx) -> int:
    """Send what quiet hours held, once the window has ended. Returns the count."""
    now = ctx.now()
    prefs = await tx.get_prefs()
    if prefs is not None and in_quiet_hours(now, prefs.quiet_start, prefs.quiet_end):
        return 0
    released = 0
    for alert in await tx.held_alerts():
        sent = await _send_all(
            ctx, tx, push_payload(title=alert.title, body=alert.body, deep_link=alert.deep_link)
        )
        await tx.release_alert(alert.id, pushed_at=now if sent else None)
        await tx.audit(
            actor=Actor("system", "api"),
            action="alert.released",
            subject=Subject("alert", str(alert.id)),
            inputs={"alert_id": str(alert.id), "pushed": bool(sent)},
            payload={"alert_id": str(alert.id)},
            user_id=tx.user_id,
        )
        released += 1
    return released


async def push_unsent_critical(ctx: Ctx, tx: UserTx) -> int:
    """Push the alerts an admin stored for him (the kill switch). They ignore
    quiet hours, so there is nothing to hold."""
    sent_alerts = 0
    for alert in await tx.list_alerts(20):
        if alert.severity != "critical" or alert.push_sent_at is not None:
            continue
        sent = await _send_all(
            ctx, tx, push_payload(title=alert.title, body=alert.body, deep_link=alert.deep_link)
        )
        if sent:
            await tx.release_alert(alert.id, pushed_at=ctx.now())
            sent_alerts += 1
    return sent_alerts


async def push_unsent_runs(ctx: Ctx, tx: UserTx) -> int:
    """Push what a switched-on run asked or did (ADR 0015).

    The engine writes these alerts and has no push sender, so the worker sends
    them moments later. One held for quiet hours is the 07:00 sweep's, and one
    older than ``RUN_ALERT_FRESH`` is not worth waking a phone for.
    """
    now = ctx.now()
    pushed = 0
    for alert in await tx.list_alerts(20):
        if (
            alert.kind not in RUN_ALERT_KINDS
            or alert.held
            or alert.push_sent_at is not None
            or alert.read_at is not None
            or now - alert.created_at > RUN_ALERT_FRESH
        ):
            continue
        sent = await _send_all(
            ctx, tx, push_payload(title=alert.title, body=alert.body, deep_link=alert.deep_link)
        )
        if sent:
            await tx.release_alert(alert.id, pushed_at=now)
            pushed += 1
    return pushed


def _view(a: Any) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "kind": a.kind,
        "severity": a.severity,
        "title": a.title,
        "body": a.body,
        "link": a.deep_link,
        "at": a.created_at.astimezone(IST).isoformat(),
        "read": a.read_at is not None,
        "held": a.held,
    }


async def list_alerts(ctx: Ctx, tx: UserTx, limit: int) -> dict[str, Any]:
    await flush_held(ctx, tx)
    rows = await tx.list_alerts(limit)
    held = sum(1 for r in rows if r.held)
    return {
        "alerts": [_view(r) for r in rows],
        "unread": await tx.unread_alert_count(),
        "held_note": copy.ALERTS_HELD.format(n=held) if held else None,
        "paused": await tx.global_kill_engaged(),
    }


async def open_alert(ctx: Ctx, tx: UserTx, alert_id: UUID) -> dict[str, Any]:
    """Tapping an alert opens the exact card (or order, or summary) it points at."""
    alert = await tx.get_alert(alert_id)
    if alert is None:
        raise ServiceError(404, copy.NOT_FOUND, code="not_found")
    if alert.read_at is None and await tx.mark_alert_read(alert_id, ctx.now()):
        await tx.audit(
            actor=Actor("user", str(tx.user_id)),
            action="alert.read",
            subject=Subject("alert", str(alert_id)),
            inputs={"alert_id": str(alert_id)},
            payload={"alert_id": str(alert_id)},
            user_id=tx.user_id,
        )
        await tx.emit("alert_opened", screen_id="S30", props={"kind": alert.kind})
    return {**_view(alert), "open": alert.deep_link}
