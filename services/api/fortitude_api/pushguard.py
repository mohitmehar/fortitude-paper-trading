"""Rule 15, enforced at the door.

Push and chat channels carry alerts, a link and the STOP word. They never
approve a card, sign a mandate or widen one. A request that says it came from
one of those channels is refused if it could change anything, whatever the path,
so a route added later by another module is covered without anyone remembering.

How a request says where it came from: the ``X-Fortitude-Channel`` header (the
service worker and any chat bridge set it) or ``?src=`` on the link a push
opens. The one exception is STOP, which exists precisely to be sent from a
phone and is handled by the engine's own door.
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs

from starlette.types import ASGIApp, Receive, Scope, Send

from fortitude_api import copy

__all__ = ["CHANNELS", "STOP_PATHS", "PushOriginGuard", "is_approval_path"]

CHANNELS = frozenset({"push", "whatsapp", "chat", "sms", "email"})
STOP_PATHS = frozenset({"/v1/stop"})
_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
_APPROVAL_WORDS = ("approv", "mandate", "sign", "slide", "limits", "confirm", "authori")


def is_approval_path(path: str) -> bool:
    p = path.lower()
    return any(w in p for w in _APPROVAL_WORDS)


class PushOriginGuard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in _SAFE or scope["path"] in STOP_PATHS:
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        query = parse_qs(scope.get("query_string", b"").decode())
        channel = headers.get("x-fortitude-channel", "").lower()
        src = (query.get("src") or [""])[0].lower()
        if channel in CHANNELS or src in CHANNELS:
            body = json.dumps(
                {"error": {"code": "not_from_here", "message": copy.ALERT_NOT_ACTION}}
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)
