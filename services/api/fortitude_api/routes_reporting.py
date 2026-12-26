"""HTTP routes for Module 6. Thin: parse, call a service function, shape the reply.

Everything here is a read, a download, an acknowledgement or an admin action.
Nothing approves a card, signs a mandate or widens one (rule 15): there is no
route for that in this file, and ``pushguard`` refuses any state-changing
request that says it came from a push or chat channel.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from fortitude_api import admin_reports, alerts, closed, copy, summary, trades, why
from fortitude_api.routes import AdminDep, CtxDep, CurrentDep

__all__ = ["reporting_router"]

reporting_router = APIRouter(prefix="/v1")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KillBody(Strict):
    reason: str | None = Field(default=None, max_length=300)


class ReleaseBody(Strict):
    reason: str = Field(min_length=1, max_length=300)


class ClarityBody(Strict):
    mode: Literal["manual", "chart", "rules", "agent", "strategy"]
    score: int = Field(ge=1, le=5)


class FixHoursBody(Strict):
    mode: Literal["manual", "chart", "rules", "agent", "strategy"]
    hours: Decimal = Field(ge=0, le=1000, max_digits=6, decimal_places=2)


# --- trader ------------------------------------------------------------------


@reporting_router.get("/orders/{order_ref}/why")
async def get_why(order_ref: str, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await why.open_why(ctx, tx, order_ref)


@reporting_router.get("/alerts")
async def get_alerts(
    authed: CurrentDep, ctx: CtxDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await alerts.list_alerts(ctx, tx, limit)


@reporting_router.get("/alerts/{alert_id}")
async def get_alert(alert_id: UUID, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await alerts.open_alert(ctx, tx, alert_id)


@reporting_router.get("/trading-status")
async def get_trading_status(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        paused = await tx.global_kill_engaged()
    return {
        "paused": paused,
        "banner": copy.TRADING_PAUSED_BANNER if paused else None,
        "message": copy.TRADING_PAUSED if paused else None,
    }


@reporting_router.get("/summary/{day}")
async def get_summary(day: date, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await summary.get_summary(ctx, tx, day)


@reporting_router.get("/trades/closed", response_model=closed.ClosedTradesOut)
async def get_closed_trades(
    authed: CurrentDep, ctx: CtxDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> closed.ClosedTradesOut:
    """His closed trades with each one's net result, and today's realised result."""
    async with ctx.store.user(authed.user.id) as tx:
        return await closed.closed_trades(ctx, tx, limit)


@reporting_router.get("/export")
async def get_export_page(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await trades.export_page(ctx, tx)


@reporting_router.get("/export/trades.csv")
async def get_trades_csv(
    authed: CurrentDep,
    ctx: CtxDep,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
    kind: Literal["trades", "fills"] = "trades",
) -> Response:
    async with ctx.store.user(authed.user.id) as tx:
        data = await trades.export(ctx, tx, start=start, end=end, kind=kind)
    return Response(
        data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="fortitude-{kind}.csv"'},
    )


@reporting_router.post("/clarity", status_code=204)
async def post_clarity(body: ClarityBody, authed: CurrentDep, ctx: CtxDep) -> Response:
    async with ctx.store.user(authed.user.id) as tx:
        await tx.emit(
            "clarity_answered",
            mode=body.mode,
            screen_id="S28",
            props={"mode": body.mode, "score": body.score},
        )
    return Response(status_code=204)


# --- admin -------------------------------------------------------------------


@reporting_router.get("/admin/health")
async def admin_health(authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin_reports.health(ctx, authed.user.id)


@reporting_router.get("/admin/ai-cost")
async def admin_ai_cost(authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin_reports.ai_cost(ctx, authed.user.id)


@reporting_router.get("/admin/kill")
async def admin_kill_status(authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin_reports.kill_status(ctx, authed.user.id)


@reporting_router.post("/admin/kill")
async def admin_kill(body: KillBody, authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin_reports.engage_kill(ctx, authed.user.id, body.reason)


@reporting_router.post("/admin/kill/release")
async def admin_kill_release(body: ReleaseBody, authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin_reports.release_kill(ctx, authed.user.id, body.reason)


def _range(start: date | None, end: date | None) -> tuple[datetime, datetime]:
    lo = start or admin_reports.DEFAULT_FROM
    hi = end or admin_reports.DEFAULT_TO
    return (
        datetime.combine(lo, time.min, tzinfo=UTC),
        datetime.combine(hi, time.max, tzinfo=UTC),
    )


@reporting_router.get("/admin/bakeoff")
async def admin_bakeoff(
    authed: AdminDep,
    ctx: CtxDep,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> dict[str, Any]:
    lo, hi = _range(start, end)
    return await admin_reports.bakeoff(ctx, authed.user.id, lo, hi)


@reporting_router.get("/admin/bakeoff.csv")
async def admin_bakeoff_csv(
    authed: AdminDep,
    ctx: CtxDep,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> Response:
    lo, hi = _range(start, end)
    table = await admin_reports.bakeoff(ctx, authed.user.id, lo, hi)
    return Response(
        admin_reports.bakeoff_csv(table),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="fortitude-bakeoff.csv"'},
    )


@reporting_router.put("/admin/bakeoff/fix-hours")
async def admin_fix_hours(body: FixHoursBody, authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin_reports.set_fix_hours(ctx, authed.user.id, body.mode, body.hours)
