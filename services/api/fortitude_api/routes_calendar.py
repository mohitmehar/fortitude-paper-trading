"""HTTP routes for the curated calendar (T6). Thin: parse, call, shape.

``GET /v1/calendar`` is any signed-in trader's. The ``/v1/admin/calendar``
routes are the curator's; each write and its audit row share one admin
transaction (rule 6), and the database refuses a write from any other role
(0034).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from fortitude_api import curated_calendar
from fortitude_api.routes import AdminDep, CtxDep, CurrentDep

__all__ = ["calendar_router"]

calendar_router = APIRouter(prefix="/v1")

Kind = Literal["FOMC", "CPI", "JOBS", "CLAIMS", "EIA", "OPEC", "RBI", "earnings"]


class EventBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Kind
    title: str = Field(min_length=1, max_length=120)
    instruments: list[str] = Field(min_length=1, max_length=8)
    starts_at: datetime  # must carry an offset; a naive time is refused
    importance: Literal["high", "medium", "low"] = "medium"
    source_url: str | None = Field(default=None, max_length=500)
    source_note: str = Field(min_length=3, max_length=300)


FromQ = Annotated[datetime | None, Query(alias="from")]
ToQ = Annotated[datetime | None, Query(alias="to")]
InstrumentQ = Annotated[str | None, Query(max_length=32)]


@calendar_router.get("/calendar")
async def get_calendar(
    authed: CurrentDep,
    ctx: CtxDep,
    start: FromQ = None,
    end: ToQ = None,
    instrument: InstrumentQ = None,
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await curated_calendar.read_calendar(
            tx, ctx.now(), start=start, end=end, instrument=instrument
        )


@calendar_router.get("/admin/calendar")
async def admin_list_calendar(
    authed: AdminDep,
    ctx: CtxDep,
    start: FromQ = None,
    end: ToQ = None,
    instrument: InstrumentQ = None,
    include_removed: bool = False,
) -> dict[str, Any]:
    async with ctx.store.admin(authed.user.id, "Reviewed the event calendar") as tx:
        return await curated_calendar.read_calendar(
            tx,
            ctx.now(),
            start=start,
            end=end,
            instrument=instrument,
            admin=True,
            include_removed=include_removed,
        )


@calendar_router.post("/admin/calendar", status_code=201)
async def admin_add_event(body: EventBody, authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    fields = curated_calendar.fields_from(body.model_dump())
    async with ctx.store.admin(authed.user.id, "Added a calendar event") as tx:
        row = await curated_calendar.add_event(tx, authed.user.id, fields, ctx.now())
    return curated_calendar.event_view(row, admin=True)


@calendar_router.put("/admin/calendar/{event_id}")
async def admin_change_event(
    event_id: UUID, body: EventBody, authed: AdminDep, ctx: CtxDep
) -> dict[str, Any]:
    fields = curated_calendar.fields_from(body.model_dump())
    async with ctx.store.admin(authed.user.id, "Changed a calendar event") as tx:
        row = await curated_calendar.change_event(tx, authed.user.id, event_id, fields, ctx.now())
    return curated_calendar.event_view(row, admin=True)


@calendar_router.delete("/admin/calendar/{event_id}")
async def admin_remove_event(event_id: UUID, authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.admin(authed.user.id, "Removed a calendar event") as tx:
        row = await curated_calendar.remove_event(tx, authed.user.id, event_id, ctx.now())
    return curated_calendar.event_view(row, admin=True)
