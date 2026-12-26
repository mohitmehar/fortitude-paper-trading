"""HTTP routes for feedback (Z4) and for tightening a limit (K1). Thin.

- ``POST /v1/feedback``: a signed-in trader's note. Stored, never sent on.
- ``GET /v1/admin/feedback``: the team's read, newest first, paged.
- ``PUT /v1/limits``: make one account limit tighter. A looser value is
  refused with one sentence (422) and the refusal is logged.

Writes need a session and the CSRF header (``CurrentDep``). No model call
anywhere here.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from fortitude_api import feedback, limits_write
from fortitude_api.context import ServiceError
from fortitude_api.routes import AdminDep, CtxDep, CurrentDep

__all__ = ["feedback_router"]

feedback_router = APIRouter(prefix="/v1")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FeedbackBody(_Strict):
    message: Annotated[str, Field(min_length=1, max_length=2000)]
    #: The screen he came from, e.g. "positions". Optional.
    screen: Annotated[str | None, Field(default=None, max_length=40)] = None
    #: The path he came from, e.g. "/positions". Optional; never a full URL.
    path: Annotated[
        str | None, Field(default=None, max_length=200, pattern=r"^/[A-Za-z0-9/_\-.]*$")
    ] = None
    contact_ok: bool = False


class FeedbackSent(BaseModel):
    id: str
    sent_at: str
    message: str


class FeedbackItem(BaseModel):
    id: str
    user_id: str
    message: str
    screen: str | None
    path: str | None
    contact_ok: bool
    #: Only when he said we may contact him.
    name: str | None
    email: str | None
    created_at: str


class FeedbackPage(BaseModel):
    items: list[FeedbackItem]
    total: int
    next_offset: int | None


class TightenBody(_Strict):
    limit: limits_write.LimitKey
    #: Integer paise for ``per_trade`` and ``day``; a count for ``open`` and ``trades``.
    value: Annotated[int, Field(ge=0, le=100_000_000)]


class Tightened(BaseModel):
    limit: limits_write.LimitKey
    name: str
    #: Integer paise when ``money``, else a count.
    old: int
    new: int
    money: bool
    version: int
    signed_at: str
    message: str


@feedback_router.post("/feedback", status_code=201, response_model=FeedbackSent)
async def post_feedback(body: FeedbackBody, authed: CurrentDep, ctx: CtxDep) -> FeedbackSent:
    async with ctx.store.user(authed.user.id) as tx:
        out = await feedback.send(
            ctx,
            tx,
            message=body.message,
            screen=body.screen,
            path=body.path,
            contact_ok=body.contact_ok,
        )
    return FeedbackSent(**out)


@feedback_router.get("/admin/feedback", response_model=FeedbackPage)
async def admin_feedback(
    authed: AdminDep,
    ctx: CtxDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> FeedbackPage:
    async with ctx.store.admin(authed.user.id, "Read traders' feedback") as tx:
        out = await feedback.admin_list(tx, authed.user.id, limit=limit, offset=offset)
    return FeedbackPage(**out)


@feedback_router.put("/limits", response_model=Tightened)
async def put_limits(body: TightenBody, authed: CurrentDep, ctx: CtxDep) -> Tightened:
    async with ctx.store.user(authed.user.id) as tx:
        out = await limits_write.tighten(ctx, tx, body.limit, body.value)
    # Raised outside the transaction, so the `limits.refused` row is kept.
    if isinstance(out, limits_write.Refusal):
        raise ServiceError(422, out.message, code=out.code)
    return Tightened(**out)
