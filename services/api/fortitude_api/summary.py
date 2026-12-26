"""The end-of-day summary (C3), in his own numbers.

Built by a job at 20:00 IST from his own records; every sentence is a fixed
template with figures from code. No direction, no price target, no tip. The
push carries the sentence and a link to ``/summary/<date>``; the page shows the
same figures because both read the one stored body.

Dedupe: one per trader per trading day (primary key on the table, plus the
alert's dedupe key). A day with no trades, no open positions and no alerts
gets none. If 20:00 falls inside his quiet hours the summary is stored and
shown in the alerts centre but not pushed (spec 06), unlike other alerts,
which are held.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from fortitude_api import alerts, copy
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.store import UserTx
from fortitude_api.store_reporting import ClosedTrade, DayActivity
from fortitude_core.audit import Actor, Subject
from fortitude_core.money import Paise, format_paise
from fortitude_core.timeutil import IST, trading_day_bounds

__all__ = ["build_body", "build_daily_summary", "get_summary", "push_text", "run_for_everyone"]


def _word(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _trade(t: ClosedTrade) -> dict[str, Any]:
    return {
        "order_id": t.order_id,
        "instrument": t.instrument,
        "direction": t.direction,
        "closed_at": t.closed_at.astimezone(IST).isoformat(),
        "net_paise": t.net_paise,
        "fees_paise": t.fees_paise + t.gst_paise,
        "funding_paise": t.funding_paise,
        "net": format_paise(Paise(t.net_paise)),
    }


def build_body(day: date, activity: DayActivity) -> dict[str, Any]:
    net = sum(t.net_paise for t in activity.closed)
    unprotected = sum(1 for p in activity.open_positions if not p.protected)
    return {
        "trading_day": day.isoformat(),
        "closed_count": len(activity.closed),
        "net_paise": net,
        "net": format_paise(Paise(net)),
        "trades": [_trade(t) for t in activity.closed],
        "open": [
            {
                "instrument": p.instrument,
                "side": p.side,
                "contracts": p.contracts,
                "protected": p.protected,
                "unrealised_paise": p.unrealised_paise,
            }
            for p in activity.open_positions
        ],
        "open_count": len(activity.open_positions),
        "unprotected_count": unprotected,
        "stopouts": activity.stopouts,
        "alerts": activity.alerts,
    }


def push_text(body: Mapping[str, Any]) -> str:
    n_open = int(body["open_count"])
    if n_open == 0:
        tail = copy.SUMMARY_NO_OPEN
    elif int(body["unprotected_count"]) == 0:
        tail = copy.SUMMARY_OPEN_PROTECTED.format(
            n=n_open, word=_word(n_open, "position", "positions")
        )
    else:
        tail = copy.SUMMARY_OPEN_UNPROTECTED.format(
            n=n_open,
            word=_word(n_open, "position", "positions"),
            u=body["unprotected_count"],
        )
    closed = int(body["closed_count"])
    return copy.SUMMARY_PUSH.format(
        closed=closed,
        closed_word=_word(closed, "trade", "trades"),
        net=format_paise(Paise(int(body["net_paise"])), whole=True),
        tail=tail,
    )


async def build_daily_summary(ctx: Ctx, tx: UserTx, day: date) -> UUID | None:
    """Build, store and announce one day's summary. None if nothing to say or already built."""
    start, end = trading_day_bounds(day)
    now = ctx.now()
    window_end = min(now, end)
    activity = await tx.day_activity(start, window_end, day)
    if not activity.closed and not activity.open_positions and not activity.alerts:
        return None
    body = build_body(day, activity)
    if not await tx.insert_summary(day, body, now):
        return None
    await tx.audit(
        actor=Actor("system", "api"),
        action="summary.built",
        subject=Subject("daily_summary", day.isoformat()),
        inputs={"trading_day": day.isoformat(), "closed": body["closed_count"]},
        payload=body,
        user_id=tx.user_id,
    )
    alert_id = await alerts.raise_alert(
        ctx,
        tx,
        kind="daily_summary",
        title=copy.SUMMARY_PUSH_TITLE,
        body=push_text(body),
        deep_link=f"/summary/{day.isoformat()}",
        payload={"trading_day": day.isoformat()},
        dedupe_key=f"daily_summary:{day.isoformat()}",
        if_quiet="skip_push",
    )
    await tx.emit("daily_summary_sent", screen_id="S29", props={"trading_day": day.isoformat()})
    return alert_id


async def get_summary(ctx: Ctx, tx: UserTx, day: date) -> dict[str, Any]:
    row = await tx.get_summary(day)
    if row is None:
        raise ServiceError(404, copy.SUMMARY_NOT_FOUND, code="not_found")
    await tx.emit("daily_summary_opened", screen_id="S29", props={"trading_day": day.isoformat()})
    return {"trading_day": day.isoformat(), **row.body}


async def run_for_everyone(ctx: Ctx, day: date) -> int:
    """The 20:00 job: one pass over active traders. Safe to run twice."""
    async with ctx.store.system() as stx:
        ids = await stx.active_user_ids()
    built = 0
    for uid in ids:
        async with ctx.store.user(uid) as tx:
            if await build_daily_summary(ctx, tx, day) is not None:
                built += 1
    return built


def previous_day(day: date) -> date:
    return day - timedelta(days=1)
