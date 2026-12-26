"""Admin health, AI cost, the kill switch and the bake-off readout (Z1, Z2, Z3, Z5), S33-S34.

Every function opens an admin transaction with a stated purpose, so the
connection itself refuses an empty one, and writes ``access_log`` rows through
``log_access`` for each trader whose data the page touched: S32 shows him that
list. Every admin *action* writes its ``audit_events`` row on the same
transaction as the change (rule 6).

Nothing here shows free text a trader typed: no rule words, no order notes.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Final
from uuid import UUID

import structlog

from fortitude_api import alerts, copy
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.store import AdminTx
from fortitude_api.store_reporting import AiCostRow, BakeoffRow, HealthInputs
from fortitude_core.audit import Actor, Subject
from fortitude_core.money import Paise, format_paise
from fortitude_core.timeutil import trading_day

__all__ = [
    "BAKEOFF_SQL",
    "MODES",
    "ai_cost",
    "bakeoff",
    "engage_kill",
    "evaluate_health",
    "health",
    "release_kill",
    "set_fix_hours",
]

BAKEOFF_SQL: Final = (Path(__file__).parent / "queries" / "bakeoff.sql").read_text(encoding="utf-8")
MODES: Final = ("manual", "chart", "rules", "agent", "strategy")
CELLS: Final = ("charts", "news", "research", "link", "strategy", "all")

# Spec 06, "Rules and numbers". Seconds.
PRICE_GREEN, PRICE_RED = 10, 30
RECONCILE_RED = 30
HEARTBEAT_RED = 120
ALERT_QUEUE_RED = 60

log = structlog.get_logger("fortitude_api.admin_reports")
Status = str  # "green" | "amber" | "red" | "unknown"


def _admin(admin_id: UUID) -> Actor:
    return Actor("admin", str(admin_id))


async def _log(tx: AdminTx, _admin_id: UUID, ids: Sequence[UUID], purpose: str, what: str) -> None:
    await tx.log_access_for(ids, purpose, what)


def _age(now: datetime, then: datetime | None) -> int | None:
    return None if then is None else max(0, int((now - then).total_seconds()))


# ---------------------------------------------------------------------------
# Health (Z1)
# ---------------------------------------------------------------------------


def _row(key: str, label: str, status: Status, value: str, **extra: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "status": status, "value": value, **extra}


def evaluate_health(inputs: HealthInputs, now: datetime) -> dict[str, Any]:
    """Red marks any value outside its bar. A source that does not exist is
    "unknown", never green."""
    rows: list[dict[str, Any]] = []
    rows.append(
        _row(
            "unprotected",
            "Unprotected positions",
            "green" if inputs.unprotected_positions == 0 else "red",
            str(inputs.unprotected_positions),
        )
    )
    beats = inputs.heartbeats
    if beats is None:
        for key, label in (("engine", "Engine"), ("worker", "Worker"), ("reconcile", "Reconciler")):
            rows.append(_row(key, label, "unknown", "no data"))
    else:
        for key, label in (("engine", "Engine"), ("worker", "Worker")):
            age = _age(now, beats.get(key))
            if age is None:
                rows.append(_row(key, label, "red", "no heartbeat"))
            else:
                rows.append(
                    _row(key, label, "green" if age <= HEARTBEAT_RED else "red", f"{age} s ago")
                )
        age = _age(now, beats.get("reconciler"))
        rows.append(
            _row(
                "reconcile",
                "Last reconcile",
                "red" if age is None or age > RECONCILE_RED else "green",
                "no heartbeat" if age is None else f"{age} s ago",
            )
        )
        for name in sorted(k for k in beats if k.startswith("feed:")):
            fage = _age(now, beats[name]) or 0
            state = "green" if fage < PRICE_GREEN else ("red" if fage > PRICE_RED else "amber")
            rows.append(
                _row(name, f"Price age {name[5:]}", state, f"{fage} s", paused=fage > PRICE_RED)
            )
    waiting = _age(now, inputs.oldest_waiting_alert_at)
    rows.append(
        _row(
            "alert_queue",
            "Oldest waiting alert",
            "green" if waiting is None or waiting < ALERT_QUEUE_RED else "red",
            "none waiting" if waiting is None else f"{waiting} s",
        )
    )
    rows.append(
        _row(
            "devices_failing",
            "Devices failing to receive alerts",
            "green" if inputs.devices_failing == 0 else "amber",
            str(inputs.devices_failing),
        )
    )
    if inputs.causes_missing is None:
        rows.append(_row("causes", "Orders with no recorded cause", "unknown", "no data"))
    else:
        rows.append(
            _row(
                "causes",
                "Orders with no recorded cause",
                "green" if inputs.causes_missing == 0 else "red",
                str(inputs.causes_missing),
            )
        )
    return {
        "refresh_seconds": 10,
        "ok": all(r["status"] in ("green", "amber") for r in rows),
        "signals": rows,
        "fidelity_alerts": None if inputs.fidelity_alerts is None else list(inputs.fidelity_alerts),
        "traders": [
            {
                "id": str(t.user_id),
                "name": t.name,
                "last_active": t.last_active.isoformat() if t.last_active else None,
                "open_positions": t.open_positions,
                "all_protected": t.unprotected == 0,
                "missed_cards": t.missed_cards,
            }
            for t in inputs.traders
        ],
        "traders_note": None if inputs.traders else copy.ADMIN_NO_ACTIVITY,
    }


async def health(ctx: Ctx, admin_id: UUID) -> dict[str, Any]:
    now = ctx.now()
    purpose = "Viewed the admin health panel"
    async with ctx.store.admin(admin_id, purpose) as tx:
        inputs = await tx.health_inputs(now)
        await _log(tx, admin_id, [t.user_id for t in inputs.traders], purpose, "health")
    return evaluate_health(inputs, now)


# ---------------------------------------------------------------------------
# AI cost (Z1, D4)
# ---------------------------------------------------------------------------


def _rupees(paise: int) -> str:
    return format_paise(Paise(paise), whole=True)


def build_ai_cost(
    rows: Sequence[AiCostRow], cap_paise: int, target_paise: int, active: int
) -> dict[str, Any]:
    by_user: dict[UUID, dict[str, Any]] = {}
    for r in rows:
        u = by_user.setdefault(
            r.user_id,
            {
                "user_id": str(r.user_id),
                "name": r.name,
                "today_paise": 0,
                "week_paise": 0,
                "total_paise": 0,
                "tasks": {},
            },
        )
        u["today_paise"] += r.today_paise
        u["week_paise"] += r.week_paise
        u["total_paise"] += r.total_paise
        u["tasks"][r.task] = {
            "today_paise": r.today_paise,
            "week_paise": r.week_paise,
            "total_paise": r.total_paise,
            "calls": r.calls,
        }
    traders = []
    for u in by_user.values():
        used = u["today_paise"]
        # Amber at 80% of the daily cap, red at 100%.
        status = (
            "red" if used >= cap_paise else ("amber" if used * 10 >= cap_paise * 8 else "green")
        )
        traders.append(
            {
                **u,
                "status": status,
                "today": _rupees(used),
                "week": _rupees(u["week_paise"]),
                "total": _rupees(u["total_paise"]),
                "cap_note": f"At cap: {_rupees(used)} of {_rupees(cap_paise)}"
                if status == "red"
                else None,
            }
        )
    traders.sort(key=lambda t: -t["today_paise"])
    week_total = sum(t["week_paise"] for t in traders)
    per_active = (
        None
        if active == 0
        else int((Decimal(week_total) / Decimal(active)).to_integral_value(ROUND_HALF_UP))
    )
    return {
        "traders": traders,
        "daily_cap_paise": cap_paise,
        "totals": {
            "week_paise": week_total,
            "active_traders": active,
            "per_active_trader_week_paise": per_active,
            "per_active_trader_week": None if per_active is None else _rupees(per_active),
            "bar_paise": target_paise,
            "within_bar": None if per_active is None else per_active < target_paise,
        },
    }


async def ai_cost(ctx: Ctx, admin_id: UUID) -> dict[str, Any]:
    now = ctx.now()
    today = trading_day(now)
    week_start = today - timedelta(days=6)
    purpose = "Viewed AI cost per trader"
    settings = ctx.config.settings
    async with ctx.store.admin(admin_id, purpose) as tx:
        rows = await tx.ai_cost_rows(today, week_start)
        active = await tx.active_trader_count(
            datetime.combine(week_start, datetime.min.time(), tzinfo=now.tzinfo), now
        )
        await _log(tx, admin_id, sorted({r.user_id for r in rows}, key=str), purpose, "ai_cost")
    return build_ai_cost(
        rows, settings.ai_daily_cost_cap_paise, settings.ai_weekly_budget_target_paise, active
    )


# ---------------------------------------------------------------------------
# Kill switch (Z1)
# ---------------------------------------------------------------------------


async def engage_kill(ctx: Ctx, admin_id: UUID, reason: str | None) -> dict[str, Any]:
    """One tap. The switch row, the audit row and every trader's alert commit together."""
    now = ctx.now()
    async with ctx.store.admin(admin_id, "Engaged the global kill switch") as tx:
        if not await tx.engage_kill(reason=reason, now=now):
            raise ServiceError(409, copy.KILL_ALREADY, code="already_engaged")
        await tx.audit(
            actor=_admin(admin_id),
            action="kill.engaged",
            subject=Subject("kill_switch", "global"),
            inputs={"scope": "global", "reason": reason or ""},
            payload={"scope": "global", "reason": reason or ""},
            user_id=None,
        )
        trader_ids = await tx.alert_every_trader(
            kind="trading_paused",
            title=copy.TRADING_PAUSED_BANNER,
            body=copy.TRADING_PAUSED,
            deep_link="/home",
            payload={"critical": True},
            now=now,
        )
    await _push_critical(ctx, trader_ids)
    return {"engaged": True, "traders_alerted": len(trader_ids), "engine_confirmed": None}


async def release_kill(ctx: Ctx, admin_id: UUID, reason: str) -> dict[str, Any]:
    """Release needs a reason. Nothing restarts by itself."""
    if not reason.strip():
        raise ServiceError(422, copy.KILL_REASON_NEEDED, code="reason_required")
    now = ctx.now()
    async with ctx.store.admin(admin_id, "Released the global kill switch") as tx:
        if not await tx.release_kill(reason=reason.strip(), now=now):
            raise ServiceError(409, copy.KILL_NOT_ENGAGED, code="not_engaged")
        await tx.audit(
            actor=_admin(admin_id),
            action="kill.released",
            subject=Subject("kill_switch", "global"),
            inputs={"scope": "global", "reason": reason.strip()},
            payload={"scope": "global", "reason": reason.strip()},
            user_id=None,
        )
        trader_ids = await tx.alert_every_trader(
            kind="trading_resumed",
            title=copy.TRADING_RESUMED_TITLE,
            body=copy.TRADING_RESUMED,
            deep_link="/home",
            payload={"critical": True},
            now=now,
        )
    await _push_critical(ctx, trader_ids)
    return {"engaged": False, "traders_alerted": len(trader_ids)}


async def _push_critical(ctx: Ctx, trader_ids: Sequence[UUID]) -> None:
    """The alerts are already stored. Push them now: they ignore quiet hours.
    A failed push never undoes the switch."""
    for uid in trader_ids:
        try:
            async with ctx.store.user(uid) as utx:
                await alerts.push_unsent_critical(ctx, utx)
        except Exception:  # best effort, but never silent
            log.warning("kill_push_failed", user_id=str(uid))


async def kill_status(ctx: Ctx, admin_id: UUID) -> dict[str, Any]:
    async with ctx.store.admin(admin_id, "Viewed the global kill switch") as tx:
        s = await tx.kill_state()
    return {
        "engaged": s.engaged,
        "reason": s.reason,
        "engaged_at": s.engaged_at.isoformat() if s.engaged_at else None,
    }


# ---------------------------------------------------------------------------
# Bake-off (Z2, Z3)
# ---------------------------------------------------------------------------

# Bars, spec 06.
BAR_REPEAT = 4
BAR_COMPLETION = Decimal("0.60")
BAR_CLARITY = Decimal("4")
BAR_MISSED = Decimal("0.30")
BAR_COST_PAISE = 10_000
BAR_FIX_HOURS = Decimal("8")
MIN_TRADERS = 3  # Assumption: fewer than this and a rate is hidden


def _ratio(num: int, den: int) -> Decimal | None:
    return None if den == 0 else Decimal(num) / Decimal(den)


def _fmt(d: Decimal | None, places: str = "0.01") -> str | None:
    return None if d is None else str(d.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def _cell(r: BakeoffRow, weeks: Decimal) -> dict[str, Any]:
    small = r.traders < MIN_TRADERS
    hide = copy.BAKEOFF_SMALL

    def rate(value: str | None) -> str | None:
        return hide if small and r.starting_point != "all" else value

    completion = _ratio(r.completed, r.started)
    missed = _ratio(r.cards_expired, r.cards_shown)
    clarity = Decimal(r.clarity_avg) if r.clarity_avg is not None else None
    cost = (
        None
        if r.active_traders == 0
        else Decimal(r.ai_cost_paise) / Decimal(r.active_traders) / weeks
    )
    return {
        "starting_point": r.starting_point,
        "traders": r.traders,
        "repeat_use": r.repeat_traders,
        "completion": rate(_fmt(completion)),
        "clarity": rate(_fmt(clarity)),
        "missed_approvals": rate(_fmt(missed)),
        "safety_incidents": r.safety_incidents,
        "ai_cost_per_active_trader_week_paise": _fmt(cost, "1")
        if r.starting_point == "all"
        else None,
        "_completion": completion,
        "_clarity": clarity,
        "_missed": missed,
        "_cost": cost,
    }


def build_bakeoff(rows: Sequence[BakeoffRow], start: datetime, end: datetime) -> dict[str, Any]:
    weeks = max(Decimal(1), Decimal((end - start).total_seconds()) / Decimal(7 * 86400))
    by_mode: dict[str, list[BakeoffRow]] = {m: [] for m in MODES}
    for r in rows:
        by_mode.setdefault(r.mode, []).append(r)
    untagged = 0
    out_rows: list[dict[str, Any]] = []
    for mode in MODES:
        cells = {r.starting_point: _cell(r, weeks) for r in by_mode.get(mode, [])}
        allr = next((r for r in by_mode.get(mode, []) if r.starting_point == "all"), None)
        untagged += allr.untagged_events if allr else 0
        if allr is None or (allr.started == 0 and allr.cards_shown == 0 and allr.clarity_n == 0):
            out_rows.append(
                {"mode": mode, "no_data": copy.BAKEOFF_NO_DATA, "cells": {}, "bars": None}
            )
            continue
        a = cells["all"]
        hours = Decimal(allr.fix_hours) if allr.fix_hours is not None else None
        bars = {
            "repeat_use": allr.repeat_traders >= BAR_REPEAT,
            "completion": None if a["_completion"] is None else a["_completion"] >= BAR_COMPLETION,
            "clarity": None if a["_clarity"] is None else a["_clarity"] >= BAR_CLARITY,
            "missed_approvals": None if a["_missed"] is None else a["_missed"] < BAR_MISSED,
            "safety": allr.safety_incidents == 0,
            "cost": None if a["_cost"] is None else a["_cost"] < BAR_COST_PAISE,
            "hours_to_fix": None if hours is None else hours < BAR_FIX_HOURS,
        }
        failed = sum(1 for v in bars.values() if v is False)
        out_rows.append(
            {
                "mode": mode,
                "cells": {
                    k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
                    for k, v in cells.items()
                },
                "bars": bars,
                "failed_bars": failed,
                # Nothing is dropped in the beta: the flag is information.
                "flagged": failed >= 2 or allr.safety_incidents > 0,
                "hours_note": None if hours is not None else copy.BAKEOFF_HOURS_MISSING,
            }
        )
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "weeks": _fmt(weeks),
        "rows": out_rows,
        "warning": f"{untagged} events without a starting point" if untagged else None,
    }


# Assumption (spec 06): the default range is 24 Nov to 7 Dec. D1 moved the
# bake-off later; the caller passes the range, so this is only the fallback.
DEFAULT_FROM: Final = date(2026, 11, 24)
DEFAULT_TO: Final = date(2026, 12, 7)


async def bakeoff(ctx: Ctx, admin_id: UUID, start: datetime, end: datetime) -> dict[str, Any]:
    purpose = "Viewed the bake-off readout"
    async with ctx.store.admin(admin_id, purpose) as tx:
        rows = await tx.bakeoff_rows(start, end)  # exactly one statement
        users = await tx.list_users()
        await _log(tx, admin_id, [u.id for u in users if u.role == "user"], purpose, "bakeoff")
    return build_bakeoff(rows, start, end)


async def set_fix_hours(ctx: Ctx, admin_id: UUID, mode: str, hours: Decimal) -> dict[str, Any]:
    if mode not in MODES or hours < 0:
        raise ServiceError(422, copy.CHECK_DETAILS, code="bad_input")
    now = ctx.now()
    async with ctx.store.admin(admin_id, "Entered hours to fix") as tx:
        await tx.set_fix_hours(mode, str(hours), now)
        await tx.audit(
            actor=_admin(admin_id),
            action="admin.fix_hours",
            subject=Subject("bakeoff_fix_hours", mode),
            inputs={"mode": mode, "hours": str(hours)},
            payload={"mode": mode, "hours": str(hours)},
            user_id=None,
        )
    return {"mode": mode, "hours": str(hours)}


def bakeoff_csv(table: dict[str, Any]) -> bytes:
    """The table as a file. Values are numbers and fixed words, nothing typed by a trader."""
    import csv
    import io

    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(
        [
            "mode",
            "starting_point",
            "traders",
            "repeat_use",
            "completion",
            "clarity",
            "missed_approvals",
            "safety_incidents",
            "cost_paise_per_active_trader_week",
        ]
    )
    for row in table["rows"]:
        for key in (*CELLS,):
            c = row["cells"].get(key)
            if c is None:
                continue
            w.writerow(
                [
                    row["mode"],
                    key,
                    c["traders"],
                    c["repeat_use"],
                    c["completion"],
                    c["clarity"],
                    c["missed_approvals"],
                    c["safety_incidents"],
                    c["ai_cost_per_active_trader_week_paise"],
                ]
            )
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")
