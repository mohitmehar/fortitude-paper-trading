"""Refuse every outbound connection from this process. A gate's own proof.

CLAUDE.md says CI never calls the network. Saying so in a comment is not a
gate; this is. The browser suite's api process
(``apps/web/e2e/support/serve_api.py``) installs this before it serves
anything, so if a code path ever reaches for a venue - a new ingest job, a
dependency's telemetry, a stray ``httpx`` client - the run fails with the
address it tried, rather than passing on a day the venue happens to be up.

What counts as outbound: anything that is not loopback. Postgres is reached on
``localhost`` in the browser suite and the mail sink runs in the Playwright
process, so nothing the suite legitimately needs is outside that. A machine
whose database is somewhere else is a machine this cannot be used on, which is
the right way round: the alternative is a guard with a hole the size of a host
name in it.

Both halves are patched, because blocking one leaks the other: ``connect`` for
the TCP attempt, and ``getaddrinfo`` for the DNS lookup that would precede it.

Two shapes, because a harness and a test want different things:
:func:`forbid_outbound_network` installs it for the life of the process, and
:func:`no_outbound_network` is a context manager that puts ``socket`` back.
"""

from __future__ import annotations

import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Final

__all__ = ["OutboundBlocked", "forbid_outbound_network", "no_outbound_network"]

_LOOPBACK: Final = frozenset(
    {"127.0.0.1", "::1", "localhost", "ip6-localhost", "0.0.0.0", "::", ""}  # noqa: S104
)

_FLAG: Final = "_fortitude_no_network"


class OutboundBlocked(RuntimeError):
    """Something tried to leave the machine during a hermetic run."""


def _is_local(host: object) -> bool:
    if not isinstance(host, str):
        # A packed address, or an int in the host slot: let the socket layer
        # complain about it rather than guessing what it meant.
        return True
    name = host.strip("[]").lower()
    return name in _LOOPBACK or name.startswith("127.") or name.endswith(".localhost")


def _refuse(host: object, what: str) -> OutboundBlocked:
    return OutboundBlocked(
        f"{what} to {host!r} was refused: this process runs with no network "
        "(CLAUDE.md: CI never calls the network). The venue feed is the fixture "
        "pack in fortitude_core.testing.venue_pack. To reach the internet on "
        "purpose, set FORTITUDE_E2E_ALLOW_NETWORK=1."
    )


def _install() -> Callable[[], None]:
    """Patch ``socket``, and return the call that puts it back."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def check(address: object, what: str) -> None:
        # AF_UNIX hands over a path, and a path never leaves the machine.
        if isinstance(address, tuple) and address and not _is_local(address[0]):
            raise _refuse(address[0], what)

    def connect(self: socket.socket, address: Any) -> None:
        check(address, "a connection")
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        check(address, "a connection")
        return real_connect_ex(self, address)

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if not _is_local(host):
            raise _refuse(host, "a name lookup")
        return real_getaddrinfo(host, port, *args, **kwargs)

    socket.socket.connect = connect  # type: ignore[assignment]
    socket.socket.connect_ex = connect_ex  # type: ignore[assignment]
    socket.getaddrinfo = getaddrinfo
    setattr(socket, _FLAG, True)

    def restore() -> None:
        socket.socket.connect = real_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = real_connect_ex  # type: ignore[method-assign]
        socket.getaddrinfo = real_getaddrinfo
        setattr(socket, _FLAG, False)

    return restore


def forbid_outbound_network() -> None:
    """Close the network for the rest of this process. Idempotent."""
    if not getattr(socket, _FLAG, False):
        _install()


@contextmanager
def no_outbound_network() -> Iterator[None]:
    """Close the network for the block, then put ``socket`` back as it was."""
    restore = _install()
    try:
        yield
    finally:
        restore()
