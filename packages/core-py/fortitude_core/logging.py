"""Structured logging, with redaction that is not optional (R9).

Every service logs JSON lines to stdout: journald picks them up, the CloudWatch
agent ships them to ``/fortitude/prod/<service>``, and they are kept 30 days.
Each line carries ``ts`` (UTC ISO), ``level``, ``service``, ``event``, ``env``
and ``git_sha``, plus whatever the call site binds — ``request_id``, ``user_id``
(the UUID, never an email), ``order_id``, ``client_order_id``.

**The redaction processor is last in the chain and applies to everything**:
nested dicts, lists, dict keys, rendered tracebacks, exception objects and httpx
request and response objects. It is last so that nothing a later processor adds
can slip past it.

Two halves, because a secret arrives in two ways:

- **by key.** Anything under a key that names a secret is replaced wholesale.
  The key is kept, so a log still shows that a secret was in play.
- **by shape.** A Delta key interpolated into a message does not arrive under a
  helpful key, so strings are also scanned for things that look like secrets:
  JWTs, and long runs of base64, base64url or hex.

The second half needs an allow-list or it eats the fields that make logs worth
having. A UUID is 36 characters of hex and dashes and a git sha is 40 of hex;
both would match a naive "long opaque run" rule. So identifier-shaped values and
known identifier keys are left alone, and that is tested in both directions.

Logs also never carry free-text user input — the composer, a chat message, a
pasted link. That is stored in the database under RLS and referenced by id.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal

import structlog

__all__ = ["REDACTED", "configure_logging", "find_secret", "redact_secrets"]

REDACTED: Final = "«redacted»"

_MAX_DEPTH: Final = 12

# ---------------------------------------------------------------------------
# By key
# ---------------------------------------------------------------------------
_SECRET_KEY_RE: Final = re.compile(
    r"(?i)(secret|api[-_]?key|apikey|signature|token|password|passwd|authorization"
    r"|cookie|set-cookie|otp|code_hash|pepper|private|dek|ciphertext)"
)

# Keys whose values are identifiers that the shape rule would otherwise eat: a
# UUID and a git sha are both long opaque runs. Honoured only for scalars - a
# container under one of these names is still walked, or a secret could be
# hidden one level inside `venue={...}`.
#
# `event` is deliberately NOT here. A secret interpolated into the message is
# the commonest way one leaks, so the message is always scanned.
_NEVER_REDACT: Final = frozenset(
    {
        "client_order_id",
        "git_sha",
        "instrument_id",
        "order_id",
        "request_id",
        "session_id",
        "strategy_run_id",
        "trade_card_id",
        "user_id",
        "venue_connection_id",
        "venue_order_id",
    }
)

# ---------------------------------------------------------------------------
# By shape
# ---------------------------------------------------------------------------
# Three base64url segments separated by dots. Matched first, because its
# segments can be shorter than the generic run threshold.
_JWT_RE: Final = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")

# A long opaque run: base64, base64url or hex. 32 is the shortest thing we are
# willing to call a secret; a Fortitude order id is 27 characters, so it is safe.
_LONG_RUN_RE: Final = re.compile(r"[A-Za-z0-9+/=_-]{32,}")

# Values that are long and opaque but are identifiers we need.
#
# Case-sensitive, and the git-sha length is exact. Both matter: a 36-character
# run of mixed-case hex characters is a plausible Delta key, and allowing
# "7 to 40 hex, any case" would wave it through. Git writes lowercase, and
# writes either an abbreviation (7-12, which is below the 32-character
# threshold anyway) or all 40.
_IDENTIFIER_RE: Final = re.compile(
    r"""(?x)
    ^(?:
        [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}  # UUID
      | [0-9a-f]{40}                                                  # git sha
      | F[0-9A-HJKMNP-TV-Z]{26}                                       # F + ULID
    )$
    """
)


def _mask_string(text: str) -> str:
    """Mask secret-shaped runs inside a string, leaving the rest readable.

    An error message is worth keeping; the key inside it is not. So this edits
    in place rather than replacing the whole value, and
    ``"key abc... was rejected by Delta"`` still tells you what happened.
    """
    if _IDENTIFIER_RE.match(text):
        return text

    def replace(match: re.Match[str]) -> str:
        run = match.group()
        return run if _IDENTIFIER_RE.match(run) else REDACTED

    masked = _JWT_RE.sub(REDACTED, text)
    return _LONG_RUN_RE.sub(replace, masked)


def _safe_request(request: Any) -> str:
    """``POST https://host/<path>`` — method and path, nothing else.

    The query string is dropped whole rather than filtered: a one-time code or a
    session token in a URL is exactly the kind of thing that should never be
    written down, and an allow-list of safe parameters would be one oversight
    away from leaking.
    """
    url = getattr(request, "url", None)
    scheme = getattr(url, "scheme", "")
    host = getattr(url, "host", "")
    path = getattr(url, "path", "")
    return f"{getattr(request, 'method', '?')} {scheme}://{host}{path}".strip()


def _safe_response(response: Any) -> str:
    """Status and the request it answered. Never the body: Delta echoes inputs."""
    request = getattr(response, "request", None)
    where = _safe_request(request) if request is not None else ""
    return f"{getattr(response, 'status_code', '?')} {where}".strip()


def _looks_like(value: Any, *attrs: str) -> bool:
    return all(hasattr(value, attr) for attr in attrs)


def _scrub(value: Any, depth: int = 0) -> Any:
    if depth > _MAX_DEPTH:
        return REDACTED

    # httpx request and response objects, by shape rather than by import, so
    # this module does not depend on httpx being installed.
    if _looks_like(value, "method", "url", "headers"):
        return _safe_request(value)
    if _looks_like(value, "status_code", "request"):
        return _safe_response(value)

    if isinstance(value, Mapping):
        scrubbed: dict[Any, Any] = {}
        for key, item in value.items():
            name = str(key)
            is_container = isinstance(item, (Mapping, Sequence)) and not isinstance(
                item, (str, bytes, bytearray)
            )
            if name in _NEVER_REDACT and not is_container:
                # An identifier we need, and not a container that could be
                # hiding something underneath.
                scrubbed[key] = item
            elif _SECRET_KEY_RE.search(name):
                scrubbed[_mask_string(name)] = REDACTED
            else:
                scrubbed[_mask_string(name)] = _scrub(item, depth + 1)
        return scrubbed

    if isinstance(value, str):
        return _mask_string(value)

    if isinstance(value, BaseException):
        return _mask_string(repr(value))

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return type(value)(_scrub(item, depth + 1) for item in value)  # type: ignore[call-arg]

    if isinstance(value, (bytes, bytearray)):
        # Ciphertext, a DEK, a token hash. Never useful in a log, always a risk.
        return REDACTED

    return value


def redact_secrets(_logger: Any, _method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """The processor. Last in the chain, so nothing gets added after it."""
    scrubbed = _scrub(event_dict)
    assert isinstance(scrubbed, dict)
    return scrubbed


def configure_logging(
    *,
    service: str,
    env: str,
    git_sha: str = "unknown",
    level: str = "INFO",
    fmt: Literal["json", "console"] = "json",
) -> None:
    """Configure structlog and the standard library to share one chain.

    uvicorn, httpx and psycopg log through ``logging``, not structlog, and they
    are the ones most likely to print a request with an ``api-key`` header. So
    the stdlib root logger is routed through the same processors — redaction
    included — rather than being left to write whatever it likes to stdout.
    """
    timestamper = structlog.processors.TimeStamper(fmt="iso", utc=True, key="ts")

    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        timestamper,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        # Bound last of the shared processors so these fields cannot be
        # overwritten by a call site.
        _bind_static(service=service, env=env, git_sha=git_sha),
        # ALWAYS LAST. Anything added after this would not be scrubbed.
        redact_secrets,
    ]

    renderer: Any = (
        structlog.processors.JSONRenderer(sort_keys=True)
        if fmt == "json"
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    structlog.configure(
        processors=[*shared, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[level.upper()]
        ),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=False,
    )

    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())

    # uvicorn installs its own handlers; make them use ours instead of printing
    # an access line with the request body beside our JSON.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore"):
        noisy = logging.getLogger(name)
        noisy.handlers = []
        noisy.propagate = True


def _bind_static(**fields: str) -> Any:
    """A processor that stamps the fields every line must carry."""

    def processor(_logger: Any, _method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
        event_dict.update(fields)
        return event_dict

    return processor


# ---------------------------------------------------------------------------
# The same question, asked rather than answered
# ---------------------------------------------------------------------------


def find_secret(value: Any, *, path: str = "") -> str | None:
    """Return the path to the first secret-looking thing in ``value``, or None.

    The log pipeline above *redacts* — it rewrites the value and carries on,
    which is right for a log line, because a log line that is thrown away for
    containing one key is worse than one with the key masked.

    An audit payload is different. ``fortitude_core.audit`` must **refuse** it
    (handover 6.6): an audit row is evidence, it is append-only, and a secret
    written into one cannot be taken out again — rotating the key is the only
    remedy. So the writer asks this, gets the path to the offending field, and
    raises with it.

    One definition of "what a secret looks like", used by both. A rule added
    to ``_SECRET_KEY_RE`` or ``_LONG_RUN_RE`` applies in both places, which is
    the point of putting this here rather than in ``audit.py``.
    """
    return _find_secret(value, path=path, depth=0)


def _find_secret(value: Any, *, path: str, depth: int) -> str | None:
    if depth > _MAX_DEPTH:
        return None

    if isinstance(value, Mapping):
        for key, item in value.items():
            name = str(key)
            here = f"{path}.{name}" if path else name
            is_container = isinstance(item, Mapping | list | tuple | set)

            if name in _NEVER_REDACT and not is_container:
                continue
            if _SECRET_KEY_RE.search(name):
                return here
            found = _find_secret(item, path=here, depth=depth + 1)
            if found is not None:
                return found
        return None

    if isinstance(value, list | tuple | set):
        for index, item in enumerate(value):
            found = _find_secret(item, path=f"{path}[{index}]", depth=depth + 1)
            if found is not None:
                return found
        return None

    if isinstance(value, str) and _mask_string(value) != value:
        return path or "<value>"

    return None
