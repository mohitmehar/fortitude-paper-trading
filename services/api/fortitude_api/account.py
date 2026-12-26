"""Settings (Y3, Y4, C4) and the paper account (G6).

Each change saves at once and writes an audit row on the same transaction.
"""

from __future__ import annotations

import csv
import io
import math
from datetime import time
from typing import Any
from uuid import UUID

from fortitude_api import copy, limits_write
from fortitude_api.auth import Authed
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import FillExportRow, UserTx
from fortitude_api.wallet import ResetBlocked
from fortitude_core.audit import Accessor, Actor, Resource, Subject
from fortitude_core.money import Paise, format_paise

__all__ = [
    "access_log",
    "export_fills_csv",
    "parse_quiet_time",
    "reset_paper_account",
    "revoke_session",
    "set_quiet_hours",
    "settings_payload",
]


def _actor(tx: UserTx) -> Actor:
    return Actor("user", str(tx.user_id))


# ---------------------------------------------------------------------------
# Paper account
# ---------------------------------------------------------------------------


def _valid_amount(ctx: Ctx, paise: int) -> bool:
    cfg = ctx.config
    return (
        cfg.paper_min_start_paise <= paise <= cfg.paper_max_start_paise
        and paise % cfg.paper_step_paise == 0
    )


async def reset_paper_account(
    ctx: Ctx,
    tx: UserTx,
    *,
    amount_rupees: int | None,
    confirm: bool,
    confirm_positions: bool,
) -> dict[str, Any]:
    """Reset the balance and positions, with a confirm step.

    Call 1 (``confirm`` false) previews: what closes and for how much. Call 2
    (``confirm`` true) runs it; if positions are open it also needs
    ``confirm_positions``, the second confirm that lists them.
    """
    await require_gate_complete(ctx, tx)
    account = await tx.get_paper_account()
    if account is None:
        raise ServiceError(409, copy.NO_ACCOUNT, code="no_account")
    new_paise = account.starting_paise if amount_rupees is None else amount_rupees * 100
    if not _valid_amount(ctx, new_paise):
        raise ServiceError(422, copy.BAD_AMOUNT, code="bad_amount")

    preview = await ctx.wallet.preview_reset(tx.user_id)
    if preview.blocked == "stale_price":
        raise ServiceError(
            409,
            copy.RESET_STALE.format(seconds=preview.price_age_seconds or 0),
            code="stale_price",
        )
    if preview.blocked:
        raise ServiceError(409, copy.RESET_PAUSED, code="paused")

    open_positions = [{"label": p.label, "result_paise": p.result_paise} for p in preview.positions]
    if not confirm or (open_positions and not confirm_positions):
        return {
            "needs_confirm": True,
            "needs_position_confirm": bool(open_positions),
            "message": copy.RESET_CONFIRM,
            "new_paise": new_paise,
            "open_positions": open_positions,
            "result_paise": preview.result_paise,
            # What his per-trade limit becomes on the new amount (same percentage).
            "per_trade_after_paise": limits_write.per_trade_after_reset(
                await tx.account_limits(), new_paise
            ),
        }

    now = ctx.now()
    try:
        result = await ctx.wallet.reset_wallet(tx.user_id, new_paise)
    except ResetBlocked as error:
        if error.reason == "stale_price":
            raise ServiceError(
                409,
                copy.RESET_STALE.format(seconds=error.price_age_seconds or 0),
                code="stale_price",
            ) from None
        raise ServiceError(409, copy.RESET_PAUSED, code="paused") from None
    updated = await tx.reset_paper_account(
        new_paise=new_paise, positions_closed=result.positions_closed, now=now
    )
    # Limits he tightened keep their percentages, on the new amount.
    await limits_write.rebase_for_reset(tx, new_paise, now)
    detail = {
        "old_paise": account.starting_paise,
        "new_paise": new_paise,
        "positions_closed": result.positions_closed,
    }
    await tx.audit(
        actor=_actor(tx),
        action="paper_account.reset",
        subject=Subject("paper_account", str(tx.user_id)),
        inputs=detail,
        payload={**detail, "result_paise": result.result_paise},
        user_id=tx.user_id,
    )
    await tx.emit(
        "paper_account_reset",
        screen_id="S32",
        props={
            "old": account.starting_paise,
            "new": new_paise,
            "positions_closed": result.positions_closed,
        },
    )
    return {
        "needs_confirm": False,
        "starting_paise": updated.starting_paise,
        "default_risk_paise": ctx.config.risk_for(updated.starting_paise),
        "reset_count": updated.reset_count,
        "positions_closed": result.positions_closed,
        "result_paise": result.result_paise,
    }


# ---------------------------------------------------------------------------
# Quiet hours
# ---------------------------------------------------------------------------


def parse_quiet_time(ctx: Ctx, raw: str) -> time:
    try:
        hour_s, minute_s = raw.split(":")
        value = time(int(hour_s), int(minute_s))
    except ValueError:
        raise ServiceError(422, copy.QUIET_BAD, code="bad_time") from None
    if value.minute % ctx.config.quiet_step_minutes != 0:
        raise ServiceError(422, copy.QUIET_BAD, code="bad_time")
    return value


async def set_quiet_hours(ctx: Ctx, tx: UserTx, start_raw: str, end_raw: str) -> dict[str, str]:
    """May cross midnight (Assumption), so any two distinct times are valid."""
    start, end = parse_quiet_time(ctx, start_raw), parse_quiet_time(ctx, end_raw)
    if start == end:
        raise ServiceError(422, copy.QUIET_BAD, code="bad_time")
    before = await tx.get_prefs()
    await tx.upsert_prefs(
        decide_modes=None, home_variant=None, quiet_start=start, quiet_end=end, now=ctx.now()
    )
    old = None if before is None else f"{before.quiet_start:%H:%M}-{before.quiet_end:%H:%M}"
    new = f"{start:%H:%M}-{end:%H:%M}"
    await tx.audit(
        actor=_actor(tx),
        action="settings.changed",
        subject=Subject("user_preferences", str(tx.user_id)),
        inputs={"field": "quiet_hours", "old": old, "new": new},
        payload={"field": "quiet_hours", "old": old, "new": new},
        user_id=tx.user_id,
    )
    await tx.emit("quiet_hours_changed", screen_id="S32", props={"old": old, "new": new})
    await tx.emit(
        "settings_changed", screen_id="S32", props={"field": "quiet_hours", "old": old, "new": new}
    )
    return {"start": f"{start:%H:%M}", "end": f"{end:%H:%M}"}


# ---------------------------------------------------------------------------
# Sessions, access log, export, and the settings page
# ---------------------------------------------------------------------------


async def revoke_session(ctx: Ctx, authed: Authed, session_id: UUID) -> bool:
    """Sign out one device; the others stay signed in."""
    async with ctx.store.user(authed.user.id) as tx:
        ended = await tx.revoke_session(session_id, ctx.now())
        if ended:
            await tx.audit(
                actor=_actor(tx),
                action="session.revoked",
                subject=Subject("session", str(session_id)),
                inputs={"session_id": str(session_id), "why": "signed_out_device"},
                payload={"session_id": str(session_id), "why": "signed_out_device"},
                user_id=authed.user.id,
            )
    return ended


async def access_log(ctx: Ctx, tx: UserTx, limit: int = 100) -> list[dict[str, str]]:
    """S32: every time someone other than him read his data, and why."""
    rows = await tx.list_access_log(min(max(limit, 1), 500))
    return [
        {
            "at": r.ts.isoformat(),
            "who": r.accessor_kind,
            "what": r.resource_kind,
            "why": r.purpose,
        }
        for r in rows
    ]


async def settings_payload(ctx: Ctx, authed: Authed, tx: UserTx) -> dict[str, Any]:
    now = ctx.now()
    prefs = await tx.get_prefs()
    account = await tx.get_paper_account()
    sessions = await tx.list_sessions(now)
    devices = await tx.list_push()
    return {
        "paper_account": None
        if account is None
        else {
            "starting_paise": account.starting_paise,
            "starting_label": format_paise(Paise(account.starting_paise), whole=True),
            "default_risk_paise": ctx.config.risk_for(account.starting_paise),
            "reset_count": account.reset_count,
            "allowed": {
                "min_paise": ctx.config.paper_min_start_paise,
                "max_paise": ctx.config.paper_max_start_paise,
                "step_paise": ctx.config.paper_step_paise,
            },
        },
        "decide": prefs.decide_modes[0] if prefs and prefs.decide_modes else None,
        "quiet_hours": None
        if prefs is None
        else {"start": f"{prefs.quiet_start:%H:%M}", "end": f"{prefs.quiet_end:%H:%M}"},
        "sessions": [
            {
                "id": str(s.id),
                "device": (s.user_agent or "Unknown device")[:80],
                "signed_in_at": s.created_at.isoformat(),
                "current": s.id == authed.session.id,
            }
            for s in sessions
        ],
        "devices": [
            {"id": str(d.id), "device": (d.user_agent or "Unknown device")[:80]} for d in devices
        ],
        "terms_version": ctx.config.terms_version,
    }


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_EXPORT_HEADER = (
    "order_id",
    "filled_at",
    "instrument",
    "direction",
    "contracts",
    "price_usd",
    "fee_inr",
    "liquidity",
    "account_type",
)


def _safe_cell(value: str) -> str:
    """A cell that starts like a formula gets a leading apostrophe (spreadsheet safety)."""
    return "'" + value if value.startswith(_FORMULA_START) else value


def _inr(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    whole, frac = divmod(abs(paise), 100)
    return f"{sign}{whole}.{frac:02d}"


def build_fills_csv(rows: list[FillExportRow]) -> bytes:
    """UTF-8 with a byte-order mark (Assumption), rupees from whole paise."""
    from fortitude_core.timeutil import IST

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(_EXPORT_HEADER)
    for r in rows:
        writer.writerow(
            [
                _safe_cell(str(r.order_id)),
                r.ts.astimezone(IST).isoformat(),
                _safe_cell(r.instrument),
                r.side,
                r.contracts,
                r.price,
                _inr(r.fee_paise),
                r.liquidity,
                "paper",
            ]
        )
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")


async def export_fills_csv(ctx: Ctx, tx: UserTx) -> bytes:
    """His own fills as a file. The download is logged in his access log."""
    await require_gate_complete(ctx, tx)
    wait = ctx.limiters.exports.take(str(tx.user_id))
    if wait:
        raise ServiceError(
            429,
            copy.RATE_LIMITED.format(minutes=max(1, math.ceil(wait / 60))),
            code="rate_limited",
            retry_after=wait,
        )
    rows = await tx.fills_for_export(5001)
    if len(rows) > 5000:
        raise ServiceError(422, "Pick a shorter range (up to 5,000 rows).", code="too_large")
    await tx.log_access(
        user_id=tx.user_id,
        accessor=Accessor("user", str(tx.user_id)),
        resource=Resource("export", "fills"),
        purpose="You downloaded your fills as a file",
    )
    await tx.emit("export_downloaded", screen_id="S32", props={"kind": "fills", "rows": len(rows)})
    return build_fills_csv(rows)
