"""Admin approval and revocation (G1, Z1).

No code is issued without approval, so this is the only door (the open beta,
ADR 0011, approves on the request's own transaction in `auth.request_access`,
as `system:open_beta`, with the same audit rows). Every action
writes its ``audit_events`` row on the same admin transaction as the change.
``access_log`` is written wherever a real user's data is touched (revoke, the
user list); a pending request has no user yet, so approve and decline have
nothing to log against and write the audit row only.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fortitude_api import copy
from fortitude_api.auth import Authed, passcode_allowed_for
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.security import hash_invite, new_invite_secret, personal_code
from fortitude_api.store import AccessRequestRow
from fortitude_api.transports import DeliveryError
from fortitude_core.audit import Accessor, Actor, Resource, Subject

__all__ = [
    "approve",
    "decline",
    "list_requests",
    "list_users",
    "require_admin",
    "revoke_user",
]


def require_admin(authed: Authed) -> UUID:
    """Checked against the database row on every request, never a cached claim."""
    if authed.user.role != "admin":
        raise ServiceError(403, copy.NOT_ALLOWED, code="not_admin")
    return authed.user.id


def _code_for(ctx: Ctx, user_id: UUID) -> str | None:
    """His own activation code, for the admin to send him; None while codes are shared."""
    cfg = ctx.config
    if not cfg.personal_codes_on:
        return None
    return personal_code(cfg.pepper, cfg.beta_passcode_hash, user_id)


def _row(r: AccessRequestRow) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "name": r.display_name,
        "email": r.email,
        "mobile": r.phone_e164,
        "note": r.note,
        "status": r.status,
        "requested_at": r.created_at.isoformat(),
        "decided_at": r.decided_at.isoformat() if r.decided_at else None,
    }


async def list_requests(ctx: Ctx, admin_id: UUID, status: str | None) -> dict[str, Any]:
    async with ctx.store.admin(admin_id, "Reviewed access requests") as tx:
        rows = await tx.list_requests(status)
        active = await tx.count_active_traders()
    return {
        "requests": [_row(r) for r in rows],
        "traders": {"active": active, "of": ctx.config.beta_size},
    }


async def approve(ctx: Ctx, admin_id: UUID, request_id: UUID) -> dict[str, Any]:
    """Approve (or re-send) one request: new invite, email, audit, one transaction.

    With the beta passcode on there is no email to carry the link, so approval
    redeems the new invite itself - the same ``redeem_invite`` the link would
    call - and he can sign in with the passcode straight away. The invite is
    not emailed in that mode. With it off, nothing here changes.
    """
    if ctx.config.beta_passcode_on:
        return await _approve_for_passcode(ctx, admin_id, request_id)
    secret = new_invite_secret()
    now = ctx.now()
    async with ctx.store.admin(admin_id, "Approved an access request") as tx:
        request = await tx.get_request(request_id)
        if request is None:
            raise ServiceError(404, copy.CHECK_DETAILS, code="not_found")
        if request.status == "declined":
            raise ServiceError(409, copy.CHECK_DETAILS, code="declined")
        issued = await tx.issue_invite(
            request_id=request_id, code_hash=hash_invite(ctx.config.pepper, secret), now=now
        )
        if issued is None:
            raise ServiceError(409, copy.CHECK_DETAILS, code="not_pending")
        await tx.audit(
            actor=Actor("admin", str(admin_id)),
            action="admin.approve",
            subject=Subject("access_request", str(request_id)),
            inputs={"request_id": str(request_id), "invite_id": str(issued.invite_id)},
            payload={"request_id": str(request_id), "invite_id": str(issued.invite_id)},
            user_id=None,
        )
        link = f"{ctx.config.settings.app_origin.rstrip('/')}/invite/{issued.invite_id}.{secret}"
        if issued.email is None:
            raise ServiceError(409, copy.CHECK_DETAILS, code="no_email")
        try:
            await ctx.mailer.send(
                to=issued.email,
                subject=copy.INVITE_SUBJECT,
                body=copy.INVITE_BODY.format(hours=ctx.config.invite_ttl_hours, link=link),
            )
        except DeliveryError:
            raise ServiceError(503, copy.SEND_FAILED, code="delivery_failed") from None
    return {"status": "approved", "request_id": str(request_id), "delivery": "email"}


async def _approve_for_passcode(ctx: Ctx, admin_id: UUID, request_id: UUID) -> dict[str, Any]:
    secret = new_invite_secret()
    code_hash = hash_invite(ctx.config.pepper, secret)
    now = ctx.now()
    async with ctx.store.admin(admin_id, "Approved an access request") as tx:
        request = await tx.get_request(request_id)
        if request is None:
            raise ServiceError(404, copy.CHECK_DETAILS, code="not_found")
        if request.status == "declined":
            raise ServiceError(409, copy.CHECK_DETAILS, code="declined")
        if request.email is None:
            raise ServiceError(409, copy.CHECK_DETAILS, code="no_email")
        issued = await tx.issue_invite(request_id=request_id, code_hash=code_hash, now=now)
        if issued is None:
            raise ServiceError(409, copy.CHECK_DETAILS, code="not_pending")
        await tx.audit(
            actor=Actor("admin", str(admin_id)),
            action="admin.approve",
            subject=Subject("access_request", str(request_id)),
            inputs={"request_id": str(request_id), "invite_id": str(issued.invite_id)},
            payload={
                "request_id": str(request_id),
                "invite_id": str(issued.invite_id),
                "delivery": "passcode",
            },
            user_id=None,
        )
    # The approval has committed. Redeeming is a second, anonymous transaction
    # because `app.redeem_invite` is the pre-sign-in door and runs as the app
    # role; if it finds a revoked account with this address it returns None and
    # nobody is let in, exactly as the link would have behaved.
    async with ctx.store.anon() as atx:
        user_id = await atx.redeem_invite(issued.invite_id, code_hash)
    if user_id is None:
        return {
            "status": "approved",
            "request_id": str(request_id),
            "delivery": "passcode",
            "account_ready": False,
        }
    async with ctx.store.user(user_id) as utx:
        await utx.audit(
            actor=Actor("admin", str(admin_id)),
            action="invite.redeemed",
            subject=Subject("invite", str(issued.invite_id)),
            inputs={"invite_id": str(issued.invite_id), "channel": "passcode"},
            payload={"invite_id": str(issued.invite_id), "channel": "passcode"},
            user_id=user_id,
        )
    return {
        "status": "approved",
        "request_id": str(request_id),
        "delivery": "passcode",
        "account_ready": True,
        "activation_code": _code_for(ctx, user_id),
    }


async def decline(ctx: Ctx, admin_id: UUID, request_id: UUID) -> dict[str, Any]:
    now = ctx.now()
    async with ctx.store.admin(admin_id, "Declined an access request") as tx:
        if not await tx.decline_request(request_id, now):
            raise ServiceError(409, copy.CHECK_DETAILS, code="not_pending")
        await tx.audit(
            actor=Actor("admin", str(admin_id)),
            action="admin.decline",
            subject=Subject("access_request", str(request_id)),
            inputs={"request_id": str(request_id)},
            payload={"request_id": str(request_id)},
            user_id=None,
        )
    # Default (spec 03, Discuss 1): no email on a decline.
    return {"status": "declined", "request_id": str(request_id)}


async def revoke_user(ctx: Ctx, admin_id: UUID, user_id: UUID) -> dict[str, Any]:
    """Revoke: status flips in the admin transaction, then every session dies."""
    if user_id == admin_id:
        raise ServiceError(409, copy.CHECK_DETAILS, code="self_revoke")
    now = ctx.now()
    async with ctx.store.admin(admin_id, "Revoked a trader's access") as tx:
        target = await tx.get_user(user_id)
        if target is None:
            raise ServiceError(404, copy.CHECK_DETAILS, code="not_found")
        await tx.revoke_user(user_id)
        await tx.audit(
            actor=Actor("admin", str(admin_id)),
            action="admin.revoke",
            subject=Subject("user", str(user_id)),
            inputs={"user_id": str(user_id)},
            payload={"user_id": str(user_id)},
            user_id=user_id,
        )
        await tx.log_access(
            user_id=user_id,
            accessor=Accessor("admin", str(admin_id)),
            resource=Resource("user", str(user_id)),
            purpose="Revoked this account's access",
        )
    # Status is already 'revoked', so authenticate() refuses every session from
    # here. Marking the rows revoked is bookkeeping and gets its own audit row.
    async with ctx.store.user(user_id) as utx:
        ended = await utx.revoke_all_sessions(now)
        await utx.audit(
            actor=Actor("admin", str(admin_id)),
            action="session.revoked",
            subject=Subject("user", str(user_id)),
            inputs={"user_id": str(user_id), "why": "revoked", "ended": ended},
            payload={"user_id": str(user_id), "why": "revoked", "ended": ended},
            user_id=user_id,
        )
        await utx.emit("user_revoked", props={"admin_id": str(admin_id)})
    return {"status": "revoked", "user_id": str(user_id), "sessions_ended": ended}


async def list_users(ctx: Ctx, admin_id: UUID) -> list[dict[str, Any]]:
    async with ctx.store.admin(admin_id, "Viewed the list of traders") as tx:
        users = await tx.list_users()
        for u in users:
            await tx.log_access(
                user_id=u.id,
                accessor=Accessor("admin", str(admin_id)),
                resource=Resource("user", str(u.id)),
                purpose="Viewed the list of traders",
            )
    return [
        {
            "id": str(u.id),
            "email": u.email,
            "name": u.display_name,
            "role": u.role,
            "status": u.status,
            # Only for an account a code can open (`auth.passcode_allowed_for`).
            "activation_code": _code_for(ctx, u.id) if passcode_allowed_for(u) else None,
        }
        for u in users
    ]
