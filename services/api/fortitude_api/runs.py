"""His switched-on strategies and rules: what each is doing, and turning one off (ADR 0015).

A marketplace strategy and one of his own rules are the same thing once they are
on, so both are paused, started again and switched off here. None of it touches
an open trade: its stop stays, and its own exit rule still closes it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final
from uuid import UUID

from fortitude_api import copy
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_api.store_trader import RunRow, RunSignal
from fortitude_core.audit import Actor, Subject
from fortitude_core.timeutil import to_ist

__all__ = ["pause", "resume", "status_fields", "switch_off"]

_CANDLE: Final = {"1d": "the daily candle", "1h": "an hourly candle", "15m": "a 15-minute candle"}


def _when(moment: datetime) -> str:
    return f"{to_ist(moment):%d %b, %H:%M} IST"


def signal_line(signal: RunSignal) -> str:
    """What it decided and what came of it, in one or two plain sentences."""
    if signal.kind == "exit":
        what = "Its exit rule was met."
        then = {"pending": "Closing the trade now.", "closed": "The trade was closed."}
    else:
        what = "Buy signal." if signal.side == "long" else "Sell signal."
        until = "" if signal.wait_until is None else f" until {_when(signal.wait_until)}"
        then = {
            "pending": "Checking it now.",
            "waiting": f"Waiting for you{until}.",
            "placed": "The trade was placed.",
        }
    return " ".join(p for p in (what, then.get(signal.status) or signal.note) if p)


def _check_line(row: RunRow, *, enabled: bool) -> str:
    if not enabled:
        return copy.RUNS_OFF
    if row.ended:
        return copy.RUN_ENDED_OPEN
    candle = _CANDLE.get(row.timeframe, "a candle")
    if row.checked_at is None:
        return copy.RUN_NEVER_CHECKED.format(candle=candle)
    if row.problem:
        return copy.RUN_PROBLEM.format(time=_when(row.checked_at), problem=row.problem)
    return copy.RUN_CHECKED.format(time=_when(row.checked_at), candle=candle)


def status_fields(row: RunRow, *, enabled: bool) -> dict[str, Any]:
    """What the Automate screen says about one run. Every sentence is made here."""
    automatic = row.approval == "automatic"
    on = row.status == "running" and not row.ended
    out: dict[str, Any] = {
        "mode_label": copy.RUN_MODE_AUTOMATIC if automatic else copy.RUN_MODE_ASK,
        "check_line": _check_line(row, enabled=enabled),
        "ends_at": row.expires_at.isoformat() if row.expires_at else None,
    }
    if row.ended:
        out["ended"] = True
    if row.last_signal is not None:
        out["last_signal"] = {
            "at": row.last_signal.decided_at.isoformat(),
            "line": signal_line(row.last_signal),
        }
    if row.waiting is not None and row.waiting.wait_until is not None and on:
        out["waiting"] = {
            "signal_id": str(row.waiting.id),
            "until": row.waiting.wait_until.isoformat(),
        }
    return out


async def _change(
    ctx: Ctx, tx: UserTx, run: RunRow, *, want: str, reason: str | None, verb: str, message: str
) -> dict[str, Any]:
    """One status change with its audit row and event, on the caller's transaction."""
    if not await tx.set_run_status(run.id, status=want, reason=reason):
        raise ServiceError(409, copy.RUN_NOT_RUNNING, code="not_running")
    prefix = "rule" if run.kind == "rules" else "strategy"
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action=f"{prefix}.{verb}",
        subject=Subject("strategy_run", str(run.id)),
        inputs={"run_id": str(run.id)},
        payload={
            "run_id": str(run.id),
            "status": want,
            "was": run.status,
            "at": ctx.now().isoformat(),
        },
        user_id=tx.user_id,
    )
    await tx.emit(
        f"{prefix}_run_{verb}",
        mode="rules" if run.kind == "rules" else "strategy",
        screen_id="S21" if run.kind == "rules" else "S19",
        props={"run_id": str(run.id), "status": want},
    )
    return {"run_id": str(run.id), "status": want, "message": message}


async def _get(ctx: Ctx, tx: UserTx, run_id: UUID) -> RunRow:
    await require_gate_complete(ctx, tx)
    run = await tx.run_get(run_id)
    if run is None:
        raise ServiceError(404, copy.RUN_NOT_FOUND, code="not_found")
    return run


async def pause(ctx: Ctx, tx: UserTx, run_id: UUID) -> dict[str, Any]:
    run = await _get(ctx, tx, run_id)
    if run.status != "running":
        raise ServiceError(409, copy.RUN_NOT_RUNNING, code="not_running")
    return await _change(
        ctx,
        tx,
        run,
        want="paused",
        reason=copy.RULES_PAUSE_REASON,
        verb="paused",
        message=copy.RULES_PAUSED,
    )


async def resume(ctx: Ctx, tx: UserTx, run_id: UUID) -> dict[str, Any]:
    run = await _get(ctx, tx, run_id)
    if run.status != "paused":
        raise ServiceError(409, copy.RUN_ALREADY_RUNNING, code="not_paused")
    if await tx.global_kill_engaged() or await tx.user_kill_engaged():
        raise ServiceError(409, copy.SWITCH_ON_PAUSED, code="trading_paused")
    automatic = run.approval == "automatic"
    return await _change(
        ctx,
        tx,
        run,
        want="running",
        reason=None,
        verb="resumed",
        message=copy.RUN_RESUMED_AUTOMATIC if automatic else copy.RUN_RESUMED,
    )


async def switch_off(ctx: Ctx, tx: UserTx, run_id: UUID) -> dict[str, Any]:
    """The end of this run. Allowed at any time, STOP or not: it only makes things stricter."""
    run = await _get(ctx, tx, run_id)
    return await _change(
        ctx,
        tx,
        run,
        want="stopped",
        reason=copy.RUN_STOPPED_REASON,
        verb="switched_off",
        message=copy.RUN_STOPPED,
    )
