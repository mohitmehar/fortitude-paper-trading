"""Invite, one-time code and session (G1, G2).

Three rules shape this file.

**A code is a secret.** It exists in memory long enough to be handed to the
mailer, and as an HMAC in ``sign_in_codes``. It is never logged, never returned
in a response and never put in an audit payload; ``tests/test_no_secret_in_logs``
runs a whole sign-in with the log pipeline captured and looks for it.

**No oracle.** Sending to an unknown, a revoked and a known account gives the
same status and the same body. Failed guesses are counted per identifier in
memory whether or not the account exists, so the "Too many tries" message
arrives at the same moment for all three.

**Failures commit.** A wrong guess has to bump ``attempts`` and stay bumped, so
the verify path never raises inside the transaction; it returns an outcome and
the refusal is raised after the commit.

**The beta passcode is narrow.** While ``BETA_PASSCODE_ENABLED`` is on (the
owner accepted it for the beta only, as there is no email provider yet), the
verify route also takes the shared passcode in place of the code - but only for
an active user whose role is ``user``. An admin's account never accepts it. The
passcode goes through the same per-IP and per-identifier throttles as a code,
an unknown address gets the same refusal, and it is held only as a keyed hash.
"""

from __future__ import annotations

import hmac
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

import structlog

from fortitude_api import copy
from fortitude_api.config import ApiConfig, beta_passcode_digest
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.onboarding import gate_state
from fortitude_api.security import (
    csrf_for,
    hash_code,
    hash_invite,
    hash_session,
    mask_contact,
    new_invite_secret,
    new_otp,
    new_session_token,
    normalise_contact,
    normalise_email,
    normalise_personal_code,
    normalise_phone,
    personal_code,
    split_invite,
    split_session_cookie,
    verify_hash,
)
from fortitude_api.store import (
    AnonTx,
    ContactInUse,
    InviteView,
    SessionRow,
    UserRow,
    UserTx,
)
from fortitude_api.transports import DeliveryError
from fortitude_core.audit import Actor, Subject

__all__ = [
    "AccessAnswer",
    "Authed",
    "SignedIn",
    "authenticate",
    "logout",
    "open_invite",
    "passcode_allowed_for",
    "passcode_matches",
    "personal_code_matches",
    "redeem_invite",
    "request_access",
    "send_code",
    "verify_code",
]

log = structlog.get_logger("fortitude_api.auth")

_HOUR = timedelta(hours=1)


def _minutes(seconds: int) -> int:
    return max(1, math.ceil(seconds / 60))


@dataclass(frozen=True, slots=True)
class Authed:
    user: UserRow
    session: SessionRow
    csrf: str


@dataclass(frozen=True, slots=True)
class SignedIn:
    user_id: UUID
    cookie: str
    csrf: str
    next_step: str
    resent: bool = False


# ---------------------------------------------------------------------------
# Asking to be let in (G1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AccessAnswer:
    """What the request page is told. ``approved`` is the open beta's answer."""

    message: str
    approved: bool


async def request_access(
    ctx: Ctx, *, ip: str, email: str, mobile: str, note: str | None, name: str | None
) -> AccessAnswer:
    """File his request; in the open beta, approve it on the same transaction.

    The open beta (``ApiConfig.open_beta_on``, ADR 0011) does in this one
    transaction what an admin's approval does with the passcode on: approve,
    issue the invite, redeem it, and write ``admin.approve`` and
    ``invite.redeemed`` - attributed to ``system:open_beta``, never to a made-up
    admin. A request a person should look at (an admin's or a revoked
    account's email) stays pending, and the answer is the same either way, so
    the page cannot be used to learn whose email is staff or revoked.
    """
    wait = ctx.limiters.access_requests.take(ip)
    if wait:
        raise ServiceError(
            429,
            copy.RATE_LIMITED.format(minutes=_minutes(wait)),
            code="rate_limited",
            retry_after=wait,
        )
    clean_email = normalise_email(email)
    clean_phone = normalise_phone(mobile)
    if clean_email is None or clean_phone is None:
        raise ServiceError(422, copy.CHECK_DETAILS, code="bad_details")
    text = (note or "").strip()[: ctx.config.note_max_chars] or None
    display = (name or "").strip() or clean_email.split("@")[0]
    open_beta = ctx.config.open_beta_on
    try:
        async with ctx.store.anon() as tx:
            request_id = await tx.request_access(
                name=display, email=clean_email, phone_e164=clean_phone, note=text
            )
            if open_beta:
                await _admit_open_beta(ctx, tx, request_id)
    except ContactInUse:
        # The email is who he is; a number that is someone else's is refused
        # here, rather than attached to their account at approval. Names nobody.
        raise ServiceError(409, copy.CONTACT_IN_USE, code="contact_in_use") from None
    if open_beta:
        return AccessAnswer(copy.OPEN_BETA_IN, approved=True)
    # A repeat request is quietly ignored by the database function, so the same
    # sentence covers both.
    return AccessAnswer(copy.REQUEST_RECEIVED, approved=False)


_OPEN_BETA = Actor("system", "open_beta")


async def _admit_open_beta(ctx: Ctx, tx: AnonTx, request_id: UUID) -> None:
    """Approve and redeem on the request's own transaction, with its audit rows."""
    # The invite is never sent anywhere: it is made and redeemed right here, as
    # admin approval does with the passcode on. Its secret dies with this call.
    code_hash = hash_invite(ctx.config.pepper, new_invite_secret())
    admitted = await tx.admit_open_beta(request_id, code_hash)
    if admitted is None:
        # Pending for the admin. Ids only: no email or number in the log.
        log.info("open_beta_left_pending", request_id=str(request_id))
        return
    rid, iid = str(request_id), str(admitted.invite_id)
    await tx.audit(
        actor=_OPEN_BETA,
        action="admin.approve",
        subject=Subject("access_request", rid),
        inputs={"request_id": rid, "invite_id": iid},
        payload={"request_id": rid, "invite_id": iid, "delivery": "passcode", "by": "open_beta"},
        user_id=admitted.user_id,
    )
    await tx.audit(
        actor=_OPEN_BETA,
        action="invite.redeemed",
        subject=Subject("invite", iid),
        inputs={"invite_id": iid, "channel": "passcode"},
        payload={"invite_id": iid, "channel": "passcode"},
        user_id=admitted.user_id,
    )
    log.info("open_beta_admitted", request_id=rid, user_id=str(admitted.user_id))


# ---------------------------------------------------------------------------
# The invite link
# ---------------------------------------------------------------------------


async def open_invite(ctx: Ctx, raw: str) -> dict[str, object]:
    parsed = split_invite(raw)
    if parsed is None:
        raise ServiceError(410, copy.INVITE_EXPIRED, code="invite_expired")
    invite_id, secret = parsed
    async with ctx.store.anon() as tx:
        view: InviteView = await tx.open_invite(invite_id, hash_invite(ctx.config.pepper, secret))
    if view.state != "ok":
        raise ServiceError(410, copy.INVITE_EXPIRED, code="invite_expired")
    return {
        "email": mask_contact(view.email) if view.email else None,
        "mobile": mask_contact(view.phone_e164) if view.phone_e164 else None,
        "can_text": ctx.config.sms_enabled and view.phone_e164 is not None,
    }


async def redeem_invite(ctx: Ctx, *, raw: str, channel: str, ip: str) -> str:
    """Create his user from the approved request and send the first code."""
    parsed = split_invite(raw)
    if parsed is None or channel not in ("email", "phone"):
        raise ServiceError(410, copy.INVITE_EXPIRED, code="invite_expired")
    invite_id, secret = parsed
    _check_send_limits(ctx, ip, f"invite:{invite_id}")
    if channel == "phone" and not ctx.config.sms_enabled:
        raise ServiceError(409, copy.PHONE_UNAVAILABLE, code="phone_unavailable")
    code_hash = hash_invite(ctx.config.pepper, secret)
    async with ctx.store.anon() as tx:
        view = await tx.open_invite(invite_id, code_hash)
        if view.state != "ok":
            raise ServiceError(410, copy.INVITE_EXPIRED, code="invite_expired")
        user_id = await tx.redeem_invite(invite_id, code_hash)
        if user_id is None:
            raise ServiceError(410, copy.INVITE_EXPIRED, code="invite_expired")
    async with ctx.store.user(user_id) as utx:
        if await utx.event_count("invite_opened") == 0:
            opened = view.opened_at or ctx.now()
            await utx.emit(
                "invite_opened", screen_id="S01", props={"opened_at": opened.isoformat()}
            )
            await utx.audit(
                actor=Actor("user", str(user_id)),
                action="invite.redeemed",
                subject=Subject("invite", str(invite_id)),
                inputs={"invite_id": str(invite_id)},
                payload={"invite_id": str(invite_id), "channel": channel},
                user_id=user_id,
            )
    await _issue_code(ctx, user_id, channel)
    return copy.CODE_SENT


# ---------------------------------------------------------------------------
# Sending a code
# ---------------------------------------------------------------------------


def _check_send_limits(ctx: Ctx, ip: str, key: str) -> None:
    for limiter, label in ((ctx.limiters.sends_ip, ip), (ctx.limiters.sends_account, key)):
        wait = limiter.take(label)
        if wait:
            raise ServiceError(
                429,
                copy.CODES_RATE_LIMITED.format(minutes=_minutes(wait)),
                code="rate_limited",
                retry_after=wait,
            )


async def _issue_code(ctx: Ctx, user_id: UUID, channel: str) -> None:
    """Make a fresh code for ``user_id`` and send it, all or nothing."""
    now = ctx.now()
    cfg = ctx.config
    async with ctx.store.user(user_id) as tx:
        user = await tx.get_user()
        if user is None or user.status != "active":
            return
        destination = user.email if channel == "email" else user.phone_e164
        if not destination:
            return
        recent = await tx.count_codes_since(now - _HOUR)
        if len(recent) >= cfg.otp_max_sends_per_hour:
            wait = int((min(recent) + _HOUR - now).total_seconds())
            raise ServiceError(
                429,
                copy.CODES_RATE_LIMITED.format(minutes=_minutes(wait)),
                code="rate_limited",
                retry_after=max(wait, 1),
            )
        await tx.kill_live_codes(now)
        code = new_otp(cfg.otp_length)
        await tx.insert_code(
            channel=channel,
            code_hash=hash_code(cfg.pepper, user_id, channel, code),
            expires_at=now + timedelta(seconds=cfg.otp_ttl_seconds),
            delivered_to=mask_contact(destination),
            now=now,
        )
        minutes = cfg.otp_ttl_seconds // 60
        try:
            if channel == "email":
                await ctx.mailer.send(
                    to=destination,
                    subject=copy.CODE_SUBJECT,
                    body=copy.CODE_BODY.format(code=code, minutes=minutes),
                )
            else:
                await ctx.sms.send(
                    to_e164=destination, body=copy.CODE_SMS.format(code=code, minutes=minutes)
                )
        except DeliveryError:
            # Roll the code back with the failed send. No detail is logged:
            # the exception text could name the recipient.
            log.warning("code_delivery_failed", channel=channel, user_id=str(user_id))
            raise ServiceError(
                503,
                copy.PHONE_UNAVAILABLE if channel == "phone" else copy.SEND_FAILED,
                code="delivery_failed",
            ) from None
        await tx.emit("code_sent", screen_id="S01", props={"channel": channel})
        log.info("code_sent", channel=channel, user_id=str(user_id))


async def send_code(ctx: Ctx, *, identifier: str, channel: str, ip: str) -> str:
    """The sign-in page's "send me a code". Identical output for every account."""
    if channel not in ("email", "phone"):
        raise ServiceError(422, copy.CHECK_DETAILS, code="bad_details")
    if channel == "phone" and not ctx.config.sms_enabled:
        raise ServiceError(409, copy.PHONE_UNAVAILABLE, code="phone_unavailable")
    contact = normalise_contact(identifier)
    key = contact.key if contact else f"invalid:{identifier.strip().lower()[:80]}"
    _check_send_limits(ctx, ip, key)
    if contact is None:
        return copy.CODE_SENT
    async with ctx.store.anon() as tx:
        user_id = await tx.find_sign_in_target(email=contact.email, phone_e164=contact.phone)
    if user_id is not None:
        await _issue_code(ctx, user_id, channel)
    # The wrong-try count is deliberately NOT reset here. It used to be, and
    # since anyone may ask for a code for any address, that gave unlimited
    # guesses at the shared passcode (security review 26 Nov, R2). A trader
    # who used up his tries waits out the window (OTP_TTL_SECONDS) instead.
    return copy.CODE_SENT


# ---------------------------------------------------------------------------
# Typing the code
# ---------------------------------------------------------------------------


def passcode_matches(cfg: ApiConfig, typed: str) -> bool:
    """True when the beta passcode is on and ``typed`` is it.

    Compared as keyed hashes with ``hmac.compare_digest``, so neither the time
    taken nor any stored value gives the passcode away. Off means False for
    every input, whatever was typed.
    """
    if not cfg.beta_passcode_on:
        return False
    attempt = beta_passcode_digest(cfg.pepper, typed.strip())
    return hmac.compare_digest(attempt, cfg.beta_passcode_hash)


def personal_code_matches(cfg: ApiConfig, user_id: UUID, typed: str) -> bool:
    """True when personal codes are on and ``typed`` is this trader's own (ADR 0014)."""
    if not cfg.personal_codes_on:
        return False
    mine = personal_code(cfg.pepper, cfg.beta_passcode_hash, user_id)
    return hmac.compare_digest(mine.encode(), normalise_personal_code(typed).encode())


def passcode_allowed_for(user: UserRow) -> bool:
    """Who the beta passcode may sign in: an active trader, never staff.

    A user row exists only once an approved request was redeemed (by the
    invite link, by approval itself while the passcode is on, or by the open
    beta at request time), so "has an
    active row" already means "was approved". Admins keep the emailed code.
    """
    return user.status == "active" and user.role == "user"


async def _start_session(
    ctx: Ctx,
    tx: UserTx,
    user_id: UUID,
    *,
    channel: str,
    ip: str,
    user_agent: str | None,
    now: datetime,
) -> SignedIn:
    """The session, its audit row and the sign-in event, on his transaction."""
    cfg = ctx.config
    token = new_session_token()
    session_id = await tx.create_session(
        token_hash=hash_session(cfg.pepper, token),
        expires_at=now + timedelta(seconds=cfg.session_ttl_seconds),
        user_agent=(user_agent or "")[:300] or None,
        ip=ip,
        max_active=cfg.max_active_sessions,
        now=now,
    )
    await tx.audit(
        actor=Actor("user", str(user_id)),
        action="session.created",
        subject=Subject("session", str(session_id)),
        inputs={"session_id": str(session_id), "channel": channel},
        payload={"session_id": str(session_id), "channel": channel},
        user_id=user_id,
    )
    props: dict[str, object] = {"channel": channel}
    opened = await tx.first_event_props("invite_opened")
    raw = opened.get("opened_at") if opened else None
    if isinstance(raw, str):
        props["seconds_since_invite_opened"] = int(
            (now - datetime.fromisoformat(raw)).total_seconds()
        )
    await tx.emit("sign_in_completed", screen_id="S01", props=props)
    step = await gate_state(ctx, tx)
    return SignedIn(
        user_id=user_id,
        cookie=f"{user_id}.{token}",
        csrf=csrf_for(cfg.pepper, token),
        next_step=step,
    )


_PASSCODE_KEY: Final = "passcode:all"
_PASSCODE_GUARD = Actor("system", "passcode_guard")


async def _count_passcode_failure(ctx: Ctx, ip: str) -> None:
    """Count one wrong passcode try, for its address and for everyone.

    The address's own count is what blocks it. The overall count only raises
    an alert when it reaches the alert line, and pauses the passcode for
    everyone only at the much higher ceiling. Each crossing is logged and
    audited once, never once per guess, and nothing typed is recorded.
    """
    cfg = ctx.config
    ctx.limiters.passcode_failures_ip.hit(ip)
    overall = ctx.limiters.passcode_failures
    overall.hit(_PASSCODE_KEY)
    count = overall.count(_PASSCODE_KEY)
    if count == cfg.passcode_alert_failures_per_hour:
        log.warning("passcode_alert", wrong_tries=count)
        await _passcode_audit(ctx, "auth.passcode_alert", {"wrong_tries": count}, {})
    if count == cfg.passcode_max_failures_per_hour:
        wait = overall.check(_PASSCODE_KEY)
        log.warning("passcode_paused", wrong_tries=count)
        await _passcode_audit(
            ctx, "auth.passcode_paused", {"wrong_tries": count}, {"paused_seconds": wait}
        )


async def _passcode_audit(
    ctx: Ctx, action: str, inputs: dict[str, int], payload: dict[str, int]
) -> None:
    async with ctx.store.anon() as tx:
        await tx.audit(
            actor=_PASSCODE_GUARD,
            action=action,
            subject=Subject("auth", "passcode"),
            inputs=inputs,
            payload=payload,
        )


def _too_many(ctx: Ctx, key: str) -> ServiceError:
    wait = ctx.limiters.verify_failures.check(key)
    return ServiceError(
        429, copy.CODE_TOO_MANY_TRIES, code="too_many_tries", retry_after=max(wait, 1)
    )


async def verify_code(
    ctx: Ctx, *, identifier: str, code: str, ip: str, user_agent: str | None
) -> SignedIn:
    cfg = ctx.config
    wait = ctx.limiters.verifies_ip.take(ip)
    if wait:
        raise ServiceError(
            429,
            copy.RATE_LIMITED.format(minutes=_minutes(wait)),
            code="rate_limited",
            retry_after=wait,
        )
    contact = normalise_contact(identifier)
    key = contact.key if contact else f"invalid:{identifier.strip().lower()[:80]}"
    if ctx.limiters.verify_failures.check(key):
        raise _too_many(ctx, key)

    otp_shaped = code.isdigit() and len(code) == cfg.otp_length
    # Anything that is not code-shaped can only be a passcode try (R2). An
    # address with too many wrong ones is blocked on its own; only the very
    # high overall ceiling pauses the passcode for everyone.
    passcode_try = cfg.beta_passcode_on and not otp_shaped
    if passcode_try:
        wait_ip = ctx.limiters.passcode_failures_ip.check(ip)
        if wait_ip:
            raise ServiceError(
                429,
                copy.RATE_LIMITED.format(minutes=_minutes(wait_ip)),
                code="rate_limited",
                retry_after=wait_ip,
            )
        wait_all = ctx.limiters.passcode_failures.check(_PASSCODE_KEY)
        if wait_all:
            raise ServiceError(
                429, copy.CODE_TOO_MANY_TRIES, code="passcode_paused", retry_after=wait_all
            )

    async def fail() -> ServiceError:
        ctx.limiters.verify_failures.hit(key)
        if passcode_try:
            await _count_passcode_failure(ctx, ip)
        if ctx.limiters.verify_failures.check(key):
            return _too_many(ctx, key)
        return ServiceError(400, copy.CODE_BAD, code="bad_code")

    # Computed before the account is looked up, so the work done does not
    # depend on whether the account exists.
    # With personal codes on the shared passcode lets nobody in, and a code can
    # only be judged against the account it is typed for, below.
    is_passcode = not cfg.personal_codes_on and passcode_matches(cfg, code)
    if contact is None or not (otp_shaped or is_passcode or cfg.personal_codes_on):
        raise await fail()
    async with ctx.store.anon() as atx:
        user_id = await atx.find_sign_in_target(email=contact.email, phone_e164=contact.phone)
    if user_id is None:
        raise await fail()
    is_passcode = is_passcode or personal_code_matches(cfg, user_id, code)

    now = ctx.now()
    outcome: str = "bad"
    signed: SignedIn | None = None
    async with ctx.store.user(user_id) as tx:
        live = await tx.live_code()
        user = await tx.get_user()
        if user is not None and is_passcode and passcode_allowed_for(user):
            await tx.mark_invite_used(now)
            signed = await _start_session(
                ctx, tx, user_id, channel="passcode", ip=ip, user_agent=user_agent, now=now
            )
            outcome = "ok"
        elif live is None or user is None or user.status != "active" or not otp_shaped:
            outcome = "bad"
        else:
            attempt = hash_code(cfg.pepper, user_id, live.channel, code)
            matches = verify_hash(live.code_hash, attempt)
            if live.attempts >= cfg.otp_max_attempts:
                outcome = "dead"
            elif matches and live.expires_at <= now:
                await tx.consume_code(live.id, now)
                outcome = "expired"
            elif matches:
                await tx.consume_code(live.id, now)
                await tx.mark_invite_used(now)
                signed = await _start_session(
                    ctx, tx, user_id, channel=live.channel, ip=ip, user_agent=user_agent, now=now
                )
                outcome = "ok"
            else:
                attempts = await tx.bump_attempts(live.id)
                if attempts >= cfg.otp_max_attempts:
                    await tx.consume_code(live.id, now)
                    await tx.emit("code_failed", props={"reason": "too_many_tries"})
                    outcome = "dead"
                else:
                    await tx.emit("code_failed", props={"reason": "wrong_code"})
                    outcome = "bad"

    if outcome == "ok" and signed is not None:
        ctx.limiters.verify_failures.reset(key)
        log.info("sign_in_completed", user_id=str(user_id))
        return signed
    if outcome == "expired":
        ctx.limiters.verify_failures.reset(key)
        await _issue_code(ctx, user_id, live.channel if live else "email")
        raise ServiceError(400, copy.CODE_EXPIRED_RESENT, code="expired_resent")
    if outcome == "dead":
        ctx.limiters.verify_failures.hit(key)
        raise ServiceError(429, copy.CODE_TOO_MANY_TRIES, code="too_many_tries")
    raise await fail()


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


async def authenticate(ctx: Ctx, cookie: str | None) -> Authed | None:
    """The signed-in user for this cookie, or None.

    Revocation takes effect on this very call: the user's status is read on
    every request, so a revoked user is out even if a session row survives.
    """
    if not cookie:
        return None
    parsed = split_session_cookie(cookie)
    if parsed is None:
        return None
    user_id, token = parsed
    now = ctx.now()
    async with ctx.store.user(user_id) as tx:
        session = await tx.find_session(hash_session(ctx.config.pepper, token), now)
        if session is None:
            return None
        user = await tx.get_user()
    if user is None or user.status != "active":
        return None
    return Authed(user=user, session=session, csrf=csrf_for(ctx.config.pepper, token))


async def logout(ctx: Ctx, authed: Authed) -> None:
    now = ctx.now()
    async with ctx.store.user(authed.user.id) as tx:
        if await tx.revoke_session(authed.session.id, now):
            await tx.audit(
                actor=Actor("user", str(authed.user.id)),
                action="session.revoked",
                subject=Subject("session", str(authed.session.id)),
                inputs={"session_id": str(authed.session.id), "why": "logout"},
                payload={"session_id": str(authed.session.id), "why": "logout"},
                user_id=authed.user.id,
            )
