"""The trades CSV (C4). Extends Module 3's fills export; it does not copy it.

The cell-escaping, the rupee formatting, the byte-order mark and the rate
limiter are all ``account``'s. What is new is one row per **closed trade** and a
date range. Rule 12: a CSV is a response, so it carries only his own trade
figures: no ids of sessions, no keys, no other trader's anything.
"""

from __future__ import annotations

import csv
import io
import math
from datetime import date, datetime
from typing import Any, Literal

from fortitude_api import copy
from fortitude_api.account import _inr, _safe_cell, build_fills_csv
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_api.store_reporting import ClosedTrade
from fortitude_core.audit import Accessor, Resource
from fortitude_core.timeutil import IST

__all__ = ["MAX_ROWS", "TRADES_HEADER", "build_trades_csv", "export", "export_page"]

MAX_ROWS = 5000  # Assumption (spec 06)

TRADES_HEADER = (
    "trade_id",
    "order_id",
    "instrument",
    "direction",
    "opened_at",
    "closed_at",
    "entry_price_usd",
    "exit_price_usd",
    "contracts",
    "leverage",
    "fees_inr",
    "gst_inr",
    "funding_inr",
    "gross_result_inr",
    "net_result_inr",
    "exit_reason",
    "mode",
    "strategy_name",
    "account_type",
)


def build_trades_csv(rows: list[ClosedTrade]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(TRADES_HEADER)
    for t in rows:
        writer.writerow(
            [
                str(t.trade_id),
                _safe_cell(t.order_id),
                _safe_cell(t.instrument),
                t.direction,
                t.opened_at.astimezone(IST).isoformat(),
                t.closed_at.astimezone(IST).isoformat(),
                t.entry_price,
                t.exit_price or "",
                t.contracts,
                t.leverage,
                _inr(t.fees_paise),
                _inr(t.gst_paise),
                _inr(t.funding_paise),
                _inr(t.gross_paise),
                _inr(t.net_paise),
                t.exit_reason or "",
                t.mode,
                _safe_cell(t.strategy_name or ""),
                "paper",
            ]
        )
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")


def _bounds(start: date | None, end: date | None) -> tuple[datetime | None, datetime | None]:
    if start and end and start > end:
        raise ServiceError(422, copy.EXPORT_BAD_RANGE, code="bad_range")
    lo = datetime(start.year, start.month, start.day, tzinfo=IST) if start else None
    hi = None
    if end:
        hi = datetime(end.year, end.month, end.day, tzinfo=IST).replace(
            hour=23, minute=59, second=59
        )
    return lo, hi


async def export_page(ctx: Ctx, tx: UserTx) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    still_open = await tx.open_position_count()
    return {
        "tax_note": copy.EXPORT_TAX_NOTE,
        "open_note": copy.EXPORT_STILL_OPEN.format(n=still_open) if still_open else None,
    }


async def export(
    ctx: Ctx,
    tx: UserTx,
    *,
    start: date | None,
    end: date | None,
    kind: Literal["trades", "fills"],
) -> bytes:
    await require_gate_complete(ctx, tx)
    wait = ctx.limiters.exports.take(str(tx.user_id))
    if wait:
        raise ServiceError(
            429,
            copy.RATE_LIMITED.format(minutes=max(1, math.ceil(wait / 60))),
            code="rate_limited",
            retry_after=wait,
        )
    lo, hi = _bounds(start, end)
    if kind == "fills":
        fills = await tx.fills_for_export_between(lo, hi, MAX_ROWS + 1)
        count, data = len(fills), None
        if count <= MAX_ROWS:
            data = build_fills_csv(fills)
    else:
        trades = await tx.closed_trades(lo, hi, MAX_ROWS + 1)
        count, data = len(trades), None
        if count == 0:
            raise ServiceError(422, copy.EXPORT_NONE, code="empty")
        if count <= MAX_ROWS:
            data = build_trades_csv(trades)
    if data is None:
        raise ServiceError(422, copy.EXPORT_TOO_BIG, code="too_large")
    await tx.log_access(
        user_id=tx.user_id,
        accessor=Accessor("user", str(tx.user_id)),
        resource=Resource("export", kind),
        purpose=f"You downloaded your {kind} as a file",
    )
    await tx.emit("export_downloaded", screen_id="S32", props={"kind": kind, "rows": count})
    return data
