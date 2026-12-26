"""The client side of the trade bridge: the api asking the engine to run a trade call.

The engine owns the paper venue (``fortitude_engine.trading.bridge`` says why).
This is the one place the api opens a connection to it. It speaks JSON and
nothing else; turning that JSON into the trade service's results is
``fortitude_engine.trading.wire``'s job, on the api's side of this call.

Two failures are kept apart, because what the caller may do next differs:

* :class:`EngineUnreachable` - the connection was never made, so the engine
  cannot have acted. The api may run an exit (STOP, a close, a cancel, a stop
  move) itself rather than leave a trader unable to get out (rule 11).
* :class:`EngineFailed` - the request may have reached the engine (a timeout
  after sending, a 5xx, a reply we cannot read). Nothing is retried: the engine
  may already have done it.

Configuration: ``ENGINE_BRIDGE_URL`` (default loopback, port 9101, where the
engine already serves its health check) and ``ENGINE_BRIDGE_TOKEN``, a secret
only the api and the engine hold. Without the token :func:`engine_bridge_from_env`
returns ``None`` and the api runs the trade service in-process, as it did before
(local development and the browser suite, where no engine process runs).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urlsplit

import httpx

__all__ = [
    "DEFAULT_URL",
    "EngineBridgeClient",
    "EngineFailed",
    "EngineUnreachable",
    "engine_bridge_from_env",
]

DEFAULT_URL: Final = "http://127.0.0.1:9101"
PATH: Final = "/internal/trade"

#: Assumption: a card build reads the live book (3 s timeout) and the
#: database; 15 s is generous for one call and short of the web's own limit.
DEFAULT_TIMEOUT_S: Final = 15.0

MIN_TOKEN_LENGTH: Final = 32

_LOOPBACK: Final = frozenset({"127.0.0.1", "localhost", "::1"})


class EngineUnreachable(RuntimeError):
    """No connection was made: the engine has not seen this request."""


class EngineFailed(RuntimeError):
    """The request may have reached the engine, and no usable answer came back."""


@dataclass(frozen=True, slots=True)
class EngineBridgeClient:
    """Where the engine is and the token it wants. ``repr`` never shows the token."""

    url: str
    token: str
    timeout_s: float = DEFAULT_TIMEOUT_S
    transport: httpx.AsyncBaseTransport | None = None

    def __repr__(self) -> str:
        return f"EngineBridgeClient(url={self.url!r}, token=<set>)"

    async def call(self, method: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """POST one call; the engine's JSON answer (``value``, ``refusal`` or ``reset_blocked``)."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s, transport=self.transport) as http:
                response = await http.post(
                    f"{self.url}{PATH}/{method}",
                    json=dict(payload),
                    headers={"authorization": f"Bearer {self.token}"},
                )
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            raise EngineUnreachable(f"engine unreachable: {type(error).__name__}") from error
        except httpx.HTTPError as error:
            raise EngineFailed(f"engine call failed: {type(error).__name__}") from error
        if response.status_code == 503:
            # The engine is up but its bridge is not wired yet (still starting,
            # or no token): it has done nothing with this request.
            raise EngineUnreachable("engine bridge is not serving")
        if response.status_code != 200:
            raise EngineFailed(f"engine answered {response.status_code}")
        try:
            body = response.json()
        except ValueError as error:
            raise EngineFailed("engine reply was not JSON") from error
        if not isinstance(body, dict):
            raise EngineFailed("engine reply was not an object")
        return body

    async def healthy(self) -> bool:
        """Does the engine answer its health check (2 s)? Never raises."""
        try:
            async with httpx.AsyncClient(timeout=2.0, transport=self.transport) as http:
                response = await http.get(f"{self.url}/healthz")
        except httpx.HTTPError:
            return False
        return response.status_code == 200


def engine_bridge_from_env(env: Mapping[str, str] | None = None) -> EngineBridgeClient | None:
    env = os.environ if env is None else env
    token = env.get("ENGINE_BRIDGE_TOKEN", "").strip()
    if not token:
        return None
    url = (env.get("ENGINE_BRIDGE_URL", "").strip() or DEFAULT_URL).rstrip("/")
    if len(token) < MIN_TOKEN_LENGTH:
        raise ValueError(f"ENGINE_BRIDGE_TOKEN must be at least {MIN_TOKEN_LENGTH} characters")
    host = urlsplit(url).hostname or ""
    if host not in _LOOPBACK:
        # The engine listens on loopback only; a token sent anywhere else is a leak.
        raise ValueError("ENGINE_BRIDGE_URL must be a loopback address")
    return EngineBridgeClient(url, token)
