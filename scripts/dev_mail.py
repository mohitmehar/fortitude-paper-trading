"""A local mail sink, so sign-in works on a machine without Docker.

`docker-compose.yml` runs mailpit for this, and `SMTP_HOST` / `SMTP_PORT`
already default to `localhost:1025` to match it. This machine runs the native
path (ADR 0002: 7.8 GB of RAM and no WSL2), so there is no mailpit, and without
something listening on 1025 nobody can sign in at all — including the founder,
because sign-in is invite-only with an emailed one-time code and there is
deliberately no back door.

    make mail        # or: uv run python scripts/dev_mail.py

It speaks just enough SMTP to accept a message and print it. No dependencies,
no storage, no delivery: what it receives it prints and forgets.

**This is a development tool and must never run anywhere real.** It prints the
one-time code to the terminal, which is the whole point — it is standing in for
a mail client you would otherwise have to open — and that is also exactly why it
binds to 127.0.0.1 and refuses to start if it is told to listen anywhere else.
Rule 12 forbids secrets in logs; this is not the service's log, it is the
substitute for an inbox, and it lives in `scripts/` rather than in any service
so that nothing can import it by accident.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from email import message_from_string
from email.message import Message

CODE = re.compile(r"\b(\d{6})\b")


def _body(message: Message) -> str:
    """The first text/plain part, or the whole payload if it is not multipart."""
    if not message.is_multipart():
        payload = message.get_payload(decode=True)
        if isinstance(payload, bytes):
            return payload.decode("utf-8", "replace")
        return str(message.get_payload())
    for part in message.walk():
        if part.get_content_type() == "text/plain":
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                return payload.decode("utf-8", "replace")
    return ""


def _show(raw: str) -> None:
    message = message_from_string(raw)
    text = _body(message)

    print("\n" + "=" * 68)
    print(f"To      : {message.get('To', '(none)')}")
    print(f"From    : {message.get('From', '(none)')}")
    print(f"Subject : {message.get('Subject', '(none)')}")
    print("-" * 68)
    print(text.strip() or "(empty body)")

    found = CODE.search(text)
    if found:
        print("-" * 68)
        print(f"  CODE: {found.group(1)}")
    print("=" * 68 + "\n", flush=True)


async def _serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    async def say(line: str) -> None:
        writer.write(line.encode() + b"\r\n")
        await writer.drain()

    await say("220 fortitude-dev-mail ready")
    try:
        while True:
            raw = await reader.readline()
            if not raw:
                return
            command = raw.decode("utf-8", "replace").strip()
            verb = command.split(" ", 1)[0].upper()

            if verb in {"EHLO", "HELO"}:
                await say("250 fortitude-dev-mail")
            elif verb in {"MAIL", "RCPT", "RSET", "NOOP"}:
                await say("250 OK")
            elif verb == "DATA":
                await say("354 End with a single dot")
                lines: list[str] = []
                while True:
                    chunk = await reader.readline()
                    if not chunk:
                        return
                    line = chunk.decode("utf-8", "replace").rstrip("\r\n")
                    if line == ".":
                        break
                    # Dot-stuffing, per RFC 5321.
                    lines.append(line[1:] if line.startswith("..") else line)
                _show("\n".join(lines))
                await say("250 Queued")
            elif verb == "QUIT":
                await say("221 Bye")
                return
            else:
                await say("250 OK")
    except (ConnectionResetError, asyncio.IncompleteReadError):
        return
    finally:
        writer.close()


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=1025)
    args = parser.parse_args()

    # Loopback only, and not configurable. A sink that prints one-time codes has
    # no business being reachable from anywhere but this machine.
    server = await asyncio.start_server(_serve, "127.0.0.1", args.port)
    print(f"dev mail: listening on 127.0.0.1:{args.port}")
    print("dev mail: every message is printed here and nowhere else. Ctrl-C to stop.\n")
    async with server:
        await server.serve_forever()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("\ndev mail: stopped")
