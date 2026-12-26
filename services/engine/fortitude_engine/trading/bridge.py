"""The engine's side of the trade bridge: the api asks, the one paper venue answers.

**Why this exists.** The paper venue and the order engine (``TradeService``)
used to run in two processes at once, the api and the engine. Both advanced the
same traders - the api's own five-second poll, the engine's two-second stop
watcher and its ten-second reconciler - and they serialised on a Postgres
advisory lock. Each process that lost the race found its in-memory copy stale
and rebuilt it by replaying the trader's whole ``paper_ledger``. Correct, but it
did every stop's work up to three times, and every rebuild got slower as the
ledger grew (system review, 27 Nov 2026, finding 3).

Now the engine owns the venue. The api keeps answering the screens, but every
call that needs a trader's live session (a card, an order, a stop move, a
close, STOP, the balance, the positions) is sent here over loopback, and the
engine runs it on the same session its stop watcher advances. One copy, one
owner, no rebuild ping-pong.

**What crosses.** ``POST /internal/trade/<method>`` with ``{"user_id": ..., "args":
{...}}``. ``method`` must be in :data:`BRIDGED`; the arguments are decoded with the
method's own type hints and an unknown one is refused, so the bridge cannot be
used to reach anything the api could not already ask for. Results and refusals
go back through :mod:`fortitude_engine.trading.wire`.

**Who may ask.** The engine listens on 127.0.0.1 only, and every request must
carry ``ENGINE_BRIDGE_TOKEN``, a secret only the api and the engine hold
(``infra/box/env-allowlist.yml``). The agent process is on the same box and
holds the model key; without the token it cannot reach an order (rule 3). With
no token configured the bridge refuses everything.

The user id is the api's to vouch for: it authenticated the trader. Every
statement the trade service runs already carries that id explicitly (the engine
connects as ``fortitude_system``), exactly as the api's own writes always did.
"""

from __future__ import annotations

import hmac
import inspect
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, get_type_hints
from uuid import UUID

import structlog

from fortitude_engine.trading import wire
from fortitude_engine.trading.models import ResetBlocked, TradeRefusal

__all__ = [
    "BRIDGED",
    "BRIDGE_PATH",
    "BridgeAnswer",
    "answer",
    "authorised",
    "bridge_token_from_env",
    "configure",
    "configured",
]

log = structlog.get_logger(__name__)

BRIDGE_PATH: Final = "/internal/trade"

#: Every ``TradeService`` method the api may ask the engine to run. Reads that
#: need no session (instruments, candles, stop odds, orders, the STOP state)
#: stay in the api and are not here; neither is anything that advances every
#: trader (``poll_sessions``, ``reconcile_sessions``), which only the engine's
#: own loops call.
BRIDGED: Final = frozenset(
    {
        "build_card",
        "sized_card",
        "leverage_context",
        "place_order",
        "review_signal",
        "account",
        "positions",
        "preview_reset",
        "reset_account",
        "stop_everything",
        "resume",
        "close_all_preview",
        "close_all_execute",
        "close_position_preview",
        "close_position",
        "move_stop",
        "stop_preview",
        "cancel_entry",
    }
)


@dataclass
class _Wiring:
    service: Any = None
    token: str | None = None


_wiring = _Wiring()


def configure(service: Any, token: str | None) -> None:
    """Hand the HTTP surface the process's one ``TradeService`` and the shared token."""
    _wiring.service = service
    _wiring.token = token


def configured() -> tuple[Any, str | None]:
    return _wiring.service, _wiring.token


#: The same floor the api's client holds the token to.
MIN_TOKEN_LENGTH: Final = 32


def bridge_token_from_env(env: Mapping[str, str]) -> str | None:
    """The shared token, or ``None`` (the bridge refuses everything) when unset or short."""
    token = env.get("ENGINE_BRIDGE_TOKEN", "").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        if token:
            log.error("trade_bridge.token_too_short", minimum=MIN_TOKEN_LENGTH)
        return None
    return token


def authorised(header: str | None, token: str | None) -> bool:
    """Is ``Authorization: Bearer <token>`` the configured token? Constant time."""
    if not token or not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[len("Bearer ") :].encode(), token.encode())


@dataclass(frozen=True, slots=True)
class BridgeAnswer:
    status: int
    body: dict[str, Any]


def _decode_args(method: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    signature = inspect.signature(method)
    hints = get_type_hints(method)
    allowed = {n for n in signature.parameters if n not in ("self", "user_id")}
    unknown = set(args) - allowed
    if unknown:
        raise ValueError(f"unknown arguments: {sorted(unknown)}")
    return {name: wire.decode(hints[name], value) for name, value in args.items()}


async def answer(service: Any, method: str, body: Mapping[str, Any]) -> BridgeAnswer:
    """Run one bridged call on ``service`` and say how it went, as JSON.

    A refusal is an answer (200 with ``refusal``), not an error: it is the trade
    service saying no in a plain sentence, and the api turns it back into the
    same ``TradeRefusal`` its routes already handle.
    """
    if method not in BRIDGED:
        return BridgeAnswer(404, {"error": "unknown_method"})
    bound = getattr(service, method)
    try:
        user_id = UUID(str(body["user_id"]))
        raw_args = body.get("args") or {}
        if not isinstance(raw_args, Mapping):
            raise TypeError("args must be an object")
        kwargs = _decode_args(bound, raw_args)
    except (KeyError, TypeError, ValueError) as bad:
        return BridgeAnswer(422, {"error": "bad_request", "detail": str(bad)})
    try:
        result = await bound(user_id, **kwargs)
    except TradeRefusal as refusal:
        return BridgeAnswer(
            200,
            {
                "refusal": {
                    "status": refusal.status,
                    "code": refusal.code,
                    "message": refusal.message,
                }
            },
        )
    except ResetBlocked as blocked:
        return BridgeAnswer(
            200,
            {
                "reset_blocked": {
                    "reason": blocked.reason,
                    "price_age_seconds": blocked.price_age_seconds,
                }
            },
        )
    except Exception as error:
        log.error(
            "trade_bridge.failed",
            method=method,
            user_id=str(user_id),
            error_type=type(error).__name__,
            error=str(error),
        )
        return BridgeAnswer(500, {"error": "internal"})
    return BridgeAnswer(200, {"value": wire.encode(result)})


def result_type(service_cls: type, method: str) -> Any:
    """The declared return type of a bridged method, for the caller's decode."""
    return get_type_hints(getattr(service_cls, method))["return"]
