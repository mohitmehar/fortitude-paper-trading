"""HTTP routes for Module 3. Thin: parse, call a service function, shape the reply."""

from __future__ import annotations

import hmac
import ipaddress
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from fortitude_api import account, admin, copy, pushsvc
from fortitude_api import auth as auth_svc
from fortitude_api import onboarding as onboarding_svc
from fortitude_api.auth import Authed
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.routing import DECIDE_ANSWERS

__all__ = ["router"]

router = APIRouter(prefix="/v1")

_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def get_ctx(request: Request) -> Ctx:
    ctx: Ctx = request.app.state.ctx
    return ctx


CtxDep = Annotated[Ctx, Depends(get_ctx)]


def client_ip(request: Request) -> str:
    """The caller's address. Behind the web proxy every socket peer is the proxy,
    so the real address arrives in a header, believed only beside the shared
    secret (ADR 0010). Anything else, or a malformed value, is the socket's."""
    socket_ip = request.client.host if request.client else "unknown"
    if not from_web_proxy(request):
        return socket_ip
    claimed = request.headers.get("x-fortitude-client-ip", "").strip()
    try:
        return str(ipaddress.ip_address(claimed))
    except ValueError:
        return socket_ip


def from_web_proxy(request: Request) -> bool:
    """Does this request carry the web server's shared secret (ADR 0010)?

    The web server refuses a cross-site write itself, by the browser's own
    ``Origin`` and ``Sec-Fetch-Site`` headers (``apps/web/lib/server/upstream.ts``),
    and says so with this secret. A write that carries it needs no CSRF value:
    the value the web server used to send was fetched with the request's own
    cookie, so it proved nothing a forged request could not also prove (system
    review, 27 Nov 2026, finding 2). Without the secret configured this is
    always false and the CSRF value is required, as before.
    """
    secret = request.app.state.ctx.config.proxy_token
    if not secret:
        return False
    sent = request.headers.get("x-fortitude-proxy-token", "")
    return hmac.compare_digest(sent.encode("utf-8"), secret)


def check_origin(request: Request, ctx: Ctx) -> None:
    """Pre-sign-in POSTs have no session to carry a CSRF value, so the browser's
    own Origin header is the check: if it is sent, it must be our app."""
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != ctx.config.settings.app_origin.rstrip("/"):
        raise ServiceError(403, copy.NOT_ALLOWED, code="bad_origin")


async def anon_post(request: Request, ctx: CtxDep) -> None:
    check_origin(request, ctx)


AnonPost = Annotated[None, Depends(anon_post)]


async def current(request: Request, ctx: CtxDep) -> Authed:
    cookie = request.cookies.get(ctx.config.settings.session_cookie_name)
    authed = await auth_svc.authenticate(ctx, cookie)
    if authed is None:
        raise ServiceError(401, copy.SIGN_IN_FIRST, code="signed_out")
    if request.method in _UNSAFE:
        given = request.headers.get(ctx.config.csrf_header_name, "")
        if not from_web_proxy(request) and not hmac.compare_digest(
            given.encode(), authed.csrf.encode()
        ):
            raise ServiceError(403, copy.NOT_ALLOWED, code="csrf")
        check_origin(request, ctx)
    return authed


CurrentDep = Annotated[Authed, Depends(current)]


async def admin_only(authed: CurrentDep) -> Authed:
    admin.require_admin(authed)
    return authed


AdminDep = Annotated[Authed, Depends(admin_only)]


async def service_error_handler(_request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, ServiceError)
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
    body: dict[str, Any] = {"error": {"code": error.code, "message": error.message, **error.extra}}
    return JSONResponse(body, status_code=error.status, headers=headers)


# ---------------------------------------------------------------------------
# Bodies
# ---------------------------------------------------------------------------


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AccessRequestBody(Strict):
    email: str = Field(max_length=320)
    mobile: str = Field(max_length=32)
    note: str | None = Field(default=None, max_length=1000)
    name: str | None = Field(default=None, max_length=120)


class InviteBody(Strict):
    invite: str = Field(max_length=200)


class RedeemBody(InviteBody):
    channel: Literal["email", "phone"]


class SendBody(Strict):
    identifier: str = Field(max_length=320)
    channel: Literal["email", "phone"]


class VerifyBody(Strict):
    identifier: str = Field(max_length=320)
    # Six digits, or the beta passcode when that is switched on (up to 64).
    code: str = Field(max_length=64)


class ConsentBody(Strict):
    kind: Literal["terms"]
    version: str = Field(max_length=80)
    accepted: Literal[True]


class PreferencesBody(Strict):
    decide: str = Field(max_length=20)


class QuietBody(Strict):
    start: str = Field(max_length=5)
    end: str = Field(max_length=5)


class ResetBody(Strict):
    amount_rupees: int | None = Field(default=None, ge=0, le=100_000_000)
    confirm: bool = False
    confirm_positions: bool = False


class PushKeys(Strict):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class PushBody(Strict):
    endpoint: str = Field(max_length=2000)
    keys: PushKeys


class PermissionBody(Strict):
    state: Literal["granted", "denied", "dismissed"]


# ---------------------------------------------------------------------------
# Public
# ---------------------------------------------------------------------------


@router.post("/access-requests", status_code=202)
async def post_access_request(
    body: AccessRequestBody, request: Request, ctx: CtxDep, _: AnonPost
) -> dict[str, object]:
    # `approved` is true in the open beta (ADR 0011): sign in with the passcode now.
    answer = await auth_svc.request_access(
        ctx,
        ip=client_ip(request),
        email=body.email,
        mobile=body.mobile,
        note=body.note,
        name=body.name,
    )
    return {"message": answer.message, "approved": answer.approved}


@router.post("/auth/invite/open")
async def post_invite_open(body: InviteBody, ctx: CtxDep, _: AnonPost) -> dict[str, object]:
    return await auth_svc.open_invite(ctx, body.invite)


@router.post("/auth/invite/redeem")
async def post_invite_redeem(
    body: RedeemBody, request: Request, ctx: CtxDep, _: AnonPost
) -> dict[str, str]:
    message = await auth_svc.redeem_invite(
        ctx, raw=body.invite, channel=body.channel, ip=client_ip(request)
    )
    return {"message": message}


@router.post("/auth/otp/send")
async def post_otp_send(
    body: SendBody, request: Request, ctx: CtxDep, _: AnonPost
) -> dict[str, str]:
    message = await auth_svc.send_code(
        ctx, identifier=body.identifier, channel=body.channel, ip=client_ip(request)
    )
    return {"message": message}


@router.post("/auth/otp/verify")
async def post_otp_verify(
    body: VerifyBody, request: Request, response: Response, ctx: CtxDep, _: AnonPost
) -> dict[str, str]:
    signed = await auth_svc.verify_code(
        ctx,
        identifier=body.identifier,
        code=body.code,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    cfg = ctx.config
    domain = cfg.settings.session_cookie_domain
    response.set_cookie(
        cfg.settings.session_cookie_name,
        signed.cookie,
        max_age=cfg.session_ttl_seconds,
        httponly=True,
        secure=cfg.is_prod,
        samesite="lax",
        domain=None if domain in ("", "localhost") else domain,
        path="/",
    )
    # The CSRF value is not a secret from the page: it must be readable by the
    # app to be sent back as a header.
    return {"next_step": signed.next_step, "csrf": signed.csrf}


@router.get("/terms")
async def get_terms(ctx: CtxDep) -> dict[str, Any]:
    return onboarding_svc.terms_card(ctx)


@router.get("/copy/notice")
async def get_notice(ctx: CtxDep) -> dict[str, Any]:
    # `beta_passcode` says only whether the sign-in screen should ask for the
    # beta passcode instead of an emailed code. The passcode never leaves the api.
    return {
        "notice": copy.NOTICE_TEXT,
        "real_money": copy.REAL_MONEY,
        "beta_passcode": ctx.config.beta_passcode_on,
    }


@router.get("/copy/decide")
async def get_decide_copy() -> dict[str, Any]:
    return {"reassurance": copy.DECIDE_REASSURANCE, "answers": list(DECIDE_ANSWERS)}


# ---------------------------------------------------------------------------
# Signed in
# ---------------------------------------------------------------------------


@router.post("/auth/logout", status_code=204)
async def post_logout(authed: CurrentDep, ctx: CtxDep, response: Response) -> Response:
    await auth_svc.logout(ctx, authed)
    response.delete_cookie(ctx.config.settings.session_cookie_name, path="/")
    response.status_code = 204
    return response


@router.get("/me")
async def get_me(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await onboarding_svc.me_payload(ctx, tx, authed.csrf)


@router.post("/me/notice-viewed", status_code=204)
async def post_notice_viewed(authed: CurrentDep, ctx: CtxDep) -> Response:
    async with ctx.store.user(authed.user.id) as tx:
        await onboarding_svc.mark_notice_viewed(ctx, tx)
    return Response(status_code=204)


@router.post("/consents")
async def post_consent(body: ConsentBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        await onboarding_svc.accept_terms(ctx, tx, body.version)
        return {"accepted": True, "next_step": await onboarding_svc.gate_state(ctx, tx)}


@router.put("/me/preferences")
async def put_preferences(body: PreferencesBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await onboarding_svc.answer_decide(ctx, tx, body.decide)


@router.put("/me/quiet-hours")
async def put_quiet_hours(body: QuietBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, str]:
    async with ctx.store.user(authed.user.id) as tx:
        return await account.set_quiet_hours(ctx, tx, body.start, body.end)


@router.get("/me/settings")
async def get_settings(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        await onboarding_svc.require_gate_complete(ctx, tx)
        return await account.settings_payload(ctx, authed, tx)


@router.delete("/me/sessions/{session_id}", status_code=204)
async def delete_session(session_id: UUID, authed: CurrentDep, ctx: CtxDep) -> Response:
    if not await account.revoke_session(ctx, authed, session_id):
        raise ServiceError(404, copy.CHECK_DETAILS, code="not_found")
    return Response(status_code=204)


@router.get("/me/access-log")
async def get_access_log(
    authed: CurrentDep, ctx: CtxDep, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return {"entries": await account.access_log(ctx, tx, limit)}


@router.get("/paper-account")
async def get_paper_account(authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        await onboarding_svc.require_gate_complete(ctx, tx)
        acct = await tx.get_paper_account()
        if acct is None:
            raise ServiceError(409, copy.NO_ACCOUNT, code="no_account")
        return {
            "starting_paise": acct.starting_paise,
            "default_risk_paise": ctx.config.risk_for(acct.starting_paise),
            "reset_count": acct.reset_count,
        }


@router.post("/paper-account/reset")
async def post_reset(body: ResetBody, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        return await account.reset_paper_account(
            ctx,
            tx,
            amount_rupees=body.amount_rupees,
            confirm=body.confirm,
            confirm_positions=body.confirm_positions,
        )


@router.get("/export/fills.csv")
async def get_fills_csv(authed: CurrentDep, ctx: CtxDep) -> Response:
    async with ctx.store.user(authed.user.id) as tx:
        data = await account.export_fills_csv(ctx, tx)
    return Response(
        data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="fortitude-fills.csv"'},
    )


@router.get("/real-money")
async def get_real_money() -> dict[str, str]:
    """ "Can I use real money?" - always the same sentence."""
    return {"message": copy.REAL_MONEY}


# --- push ------------------------------------------------------------------


@router.get("/push/config")
async def get_push_config(request: Request, authed: CurrentDep, ctx: CtxDep) -> dict[str, Any]:
    return pushsvc.device_guidance(ctx, request.headers.get("user-agent"))


@router.post("/push/subscriptions", status_code=201)
async def post_push_subscription(
    body: PushBody, request: Request, authed: CurrentDep, ctx: CtxDep
) -> dict[str, Any]:
    async with ctx.store.user(authed.user.id) as tx:
        sub_id = await pushsvc.subscribe(
            ctx,
            tx,
            endpoint=body.endpoint,
            p256dh=body.keys.p256dh,
            auth=body.keys.auth,
            user_agent=request.headers.get("user-agent"),
        )
        result = await pushsvc.send_test_alert(ctx, tx)
    return {"id": str(sub_id), **result}


@router.post("/push/test")
async def post_push_test(authed: CurrentDep, ctx: CtxDep) -> dict[str, int]:
    async with ctx.store.user(authed.user.id) as tx:
        return await pushsvc.send_test_alert(ctx, tx)


@router.post("/push/permission", status_code=204)
async def post_push_permission(body: PermissionBody, authed: CurrentDep, ctx: CtxDep) -> Response:
    async with ctx.store.user(authed.user.id) as tx:
        await pushsvc.record_permission(ctx, tx, body.state)
    return Response(status_code=204)


@router.delete("/push/subscriptions/{sub_id}", status_code=204)
async def delete_push_subscription(sub_id: UUID, authed: CurrentDep, ctx: CtxDep) -> Response:
    async with ctx.store.user(authed.user.id) as tx:
        if not await tx.delete_push(sub_id):
            raise ServiceError(404, copy.CHECK_DETAILS, code="not_found")
    return Response(status_code=204)


# --- admin -----------------------------------------------------------------


@router.get("/admin/access-requests")
async def admin_list_requests(
    authed: AdminDep, ctx: CtxDep, status: Literal["pending", "approved", "declined"] | None = None
) -> dict[str, Any]:
    return await admin.list_requests(ctx, authed.user.id, status)


@router.post("/admin/access-requests/{request_id}/approve")
async def admin_approve(request_id: UUID, authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin.approve(ctx, authed.user.id, request_id)


@router.post("/admin/access-requests/{request_id}/decline")
async def admin_decline(request_id: UUID, authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin.decline(ctx, authed.user.id, request_id)


@router.get("/admin/users")
async def admin_users(authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return {"users": await admin.list_users(ctx, authed.user.id)}


@router.post("/admin/users/{user_id}/revoke")
async def admin_revoke(user_id: UUID, authed: AdminDep, ctx: CtxDep) -> dict[str, Any]:
    return await admin.revoke_user(ctx, authed.user.id, user_id)
