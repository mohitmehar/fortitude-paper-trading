"""Install the app and allow alerts (G10).

The browser permission prompt is the web app's job and only ever follows a tap;
this side stores the subscription it produces and sends the "Alerts are on."
test. iPhones need iOS 16.4 or later and the installed home-screen app.
"""

from __future__ import annotations

import re
from typing import Any, Literal
from urllib.parse import urlparse
from uuid import UUID

from fortitude_api import copy
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.store import DeviceTaken, PushSub, UserTx
from fortitude_core.audit import Actor, Subject

__all__ = [
    "device_guidance",
    "record_permission",
    "send_test_alert",
    "subscribe",
    "validate_endpoint",
]

_IOS_RE = re.compile(r"(?:iPhone|iPad|CPU) OS (\d+)[_.](\d+)")
Permission = Literal["granted", "denied", "dismissed"]


def device_guidance(ctx: Ctx, user_agent: str | None) -> dict[str, Any]:
    """What the install step should show for this device."""
    ua = user_agent or ""
    config = {
        "vapid_public_key": ctx.config.vapid_public_key,
        "ready": bool(ctx.config.vapid_public_key),
    }
    if "iPhone" in ua or "iPad" in ua:
        match = _IOS_RE.search(ua)
        major, minor = (int(match.group(1)), int(match.group(2))) if match else (0, 0)
        if (major, minor) < (16, 4):
            return {
                **config,
                "platform": "ios",
                "push_possible": False,
                "message": copy.IOS_TOO_OLD,
            }
        return {
            **config,
            "platform": "ios",
            "push_possible": True,
            "needs_install": True,
            "message": copy.IOS_INSTALL_FIRST,
        }
    platform = "android" if "Android" in ua else "desktop"
    return {**config, "platform": platform, "push_possible": True, "needs_install": False}


def validate_endpoint(ctx: Ctx, endpoint: str) -> bool:
    """Only real push services. The server will POST to this URL, so an
    arbitrary one would be a way to make it call anywhere."""
    parsed = urlparse(endpoint)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or parsed.port not in (None, 443):
        return False
    return any(
        host == suffix or host.endswith("." + suffix) for suffix in ctx.config.push_host_suffixes
    )


async def subscribe(
    ctx: Ctx, tx: UserTx, *, endpoint: str, p256dh: str, auth: str, user_agent: str | None
) -> UUID:
    if not validate_endpoint(ctx, endpoint) or not p256dh or not auth:
        raise ServiceError(422, copy.PUSH_REFUSED_ENDPOINT, code="bad_endpoint")
    try:
        sub_id = await tx.upsert_push(
            endpoint=endpoint,
            p256dh=p256dh,
            auth=auth,
            user_agent=(user_agent or "")[:300] or None,
            now=ctx.now(),
        )
    except DeviceTaken:
        raise ServiceError(409, copy.PUSH_DEVICE_TAKEN, code="device_taken") from None
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action="push.subscribed",
        subject=Subject("push_subscription", str(sub_id)),
        inputs={"subscription_id": str(sub_id)},
        payload={"subscription_id": str(sub_id)},
        user_id=tx.user_id,
    )
    await tx.emit("push_permission", screen_id="S09", props={"state": "granted"})
    return sub_id


async def record_permission(ctx: Ctx, tx: UserTx, state: Permission) -> None:
    await tx.emit("push_permission", screen_id="S09", props={"state": state})
    if state == "dismissed":
        # The banner keys off this event: hidden for banner_dismiss_days.
        await tx.emit("push_dismissed", screen_id="S09")


async def send_test_alert(ctx: Ctx, tx: UserTx) -> dict[str, int]:
    """Push "Alerts are on." to each device. A device that is gone is removed."""
    sent = failed = 0
    now = ctx.now()
    subs: list[PushSub] = await tx.list_push()
    for sub in subs:
        result = await ctx.push.send(
            endpoint=sub.endpoint,
            p256dh=sub.p256dh,
            auth=sub.auth,
            payload={"title": "Fortitude", "body": copy.ALERTS_ARE_ON, "deep_link": "/home"},
        )
        if result.outcome == "gone":
            await tx.delete_push(sub.id)
            await tx.audit(
                actor=Actor("system", "api"),
                action="push.removed",
                subject=Subject("push_subscription", str(sub.id)),
                inputs={"subscription_id": str(sub.id), "why": "gone"},
                payload={"subscription_id": str(sub.id), "why": "gone"},
                user_id=tx.user_id,
            )
            failed += 1
        elif result.ok:
            await tx.record_push_result(sub.id, ok=True, now=now)
            sent += 1
        else:
            await tx.record_push_result(sub.id, ok=False, now=now)
            failed += 1
    if sent:
        await tx.emit("test_alert_sent", screen_id="S09", props={"devices": sent})
    return {"sent": sent, "failed": failed}
