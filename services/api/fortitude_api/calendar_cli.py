"""The owner's weekly calendar tool (T6: "curated by hand each week").

    DATABASE_URL_ADMIN=... python -m fortitude_api.calendar_cli seed \\
        db/seeds/calendar/2026-11-17.json --admin-email founder@example.com
    DATABASE_URL_ADMIN=... python -m fortitude_api.calendar_cli list
    DATABASE_URL_ADMIN=... python -m fortitude_api.calendar_cli remove <event id> \\
        --admin-email founder@example.com

It runs as ``fortitude_admin`` through the same functions the
``/v1/admin/calendar`` routes call, so a seeded row is validated, stamped with
its admin and audited exactly like one typed into the admin screen. ``seed`` is
idempotent: an event already present (same kind, time and title) is skipped,
and the whole file goes in one transaction or not at all.

A seed file is ``{"events": [{kind, title, instruments, starts_at, importance,
source_url, source_note}, ...]}`` with ``starts_at`` in ISO-8601 with an offset.
Every row needs ``source_note``: where the date was verified.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from fortitude_api import curated_calendar
from fortitude_api.context import ServiceError
from fortitude_api.security import normalise_email
from fortitude_api.store_calendar import EventFields
from fortitude_core.config import read_dotenv
from fortitude_core.db import get_engine, use_selector_event_loop
from fortitude_core.timeutil import utc_now

__all__ = ["load_seed", "main"]


def _say(line: str, *, err: bool = False) -> None:
    print(line, file=sys.stderr if err else sys.stdout)


def load_seed(path: Path) -> list[EventFields]:
    """Read and validate a seed file. Raises ``ValueError`` naming the bad row."""
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, list):
        raise ValueError(f"{path}: expected an object with an 'events' list")
    out: list[EventFields] = []
    for n, raw in enumerate(events, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"{path}: event {n} is not an object")
        try:
            out.append(curated_calendar.fields_from(raw))
        except ServiceError as error:
            field = error.extra.get("field", "?")
            raise ValueError(f"{path}: event {n} has a bad {field}") from None
    return out


def _store(url: str) -> Any:
    from fortitude_api.store_pg import PgStore

    engine = get_engine(url)
    # Only `admin()` is used; the admin engine stands in for the app one.
    return PgStore(engine, engine), engine


async def _admin_id(store: Any, email: str) -> UUID | None:
    async with store.admin(UUID(int=0), "Looked up the curator for a calendar import") as tx:
        users = await tx.list_users()
    for user in users:
        if user.role == "admin" and user.status == "active" and (user.email or "").lower() == email:
            return UUID(str(user.id))
    return None


async def _seed(url: str, email: str, path: Path) -> int:
    items = load_seed(path)
    store, engine = _store(url)
    try:
        admin_id = await _admin_id(store, email)
        if admin_id is None:
            _say(f"No active admin with email {email}.", err=True)
            return 2
        async with store.admin(admin_id, "Imported the weekly event calendar") as tx:
            added, present = await curated_calendar.seed_events(tx, admin_id, items, utc_now())
    finally:
        await engine.dispose()
    _say(f"Added {len(added)} events; {present} were already there.")
    return 0


async def _list(url: str) -> int:
    store, engine = _store(url)
    try:
        async with store.admin(UUID(int=0), "Listed the event calendar") as tx:
            answer = await curated_calendar.read_calendar(
                tx, utc_now(), start=None, end=None, instrument=None, admin=True
            )
    finally:
        await engine.dispose()
    for e in answer["events"]:
        _say(f"{e['id']}  {e['starts_at']}  {e['kind']:<8} {e['title']}")
    return 0


async def _remove(url: str, email: str, event_id: UUID) -> int:
    store, engine = _store(url)
    try:
        admin_id = await _admin_id(store, email)
        if admin_id is None:
            _say(f"No active admin with email {email}.", err=True)
            return 2
        async with store.admin(admin_id, "Removed a calendar event") as tx:
            await curated_calendar.remove_event(tx, admin_id, event_id, utc_now())
    except ServiceError:
        _say("No live event with that id.", err=True)
        return 1
    finally:
        await engine.dispose()
    _say(f"Removed {event_id}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fortitude_api.calendar_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("seed", help="add the events in a seed file (idempotent)")
    seed.add_argument("file", type=Path)
    seed.add_argument("--admin-email", default=None, help="defaults to BOOTSTRAP_ADMIN_EMAIL")
    sub.add_parser("list", help="the next two weeks, as the admin sees them")
    remove = sub.add_parser("remove", help="remove one event (stamped, never deleted)")
    remove.add_argument("event_id", type=UUID)
    remove.add_argument("--admin-email", default=None)
    sub.add_parser("check", help="validate a seed file without a database").add_argument(
        "file", type=Path
    )
    args = parser.parse_args(argv)

    if args.command == "check":
        try:
            n = len(load_seed(args.file))
        except ValueError as error:
            _say(str(error), err=True)
            return 1
        _say(f"{n} events look right.")
        return 0

    env = {**read_dotenv(".env"), **os.environ}
    url = env.get("DATABASE_URL_ADMIN", "").strip()
    if not url:
        _say("DATABASE_URL_ADMIN is not set.", err=True)
        return 2

    use_selector_event_loop()
    if args.command == "list":
        return asyncio.run(_list(url))

    email = normalise_email(args.admin_email or env.get("BOOTSTRAP_ADMIN_EMAIL", ""))
    if email is None:
        _say("Give a valid --admin-email, or set BOOTSTRAP_ADMIN_EMAIL.", err=True)
        return 2
    if args.command == "seed":
        try:
            return asyncio.run(_seed(url, email, args.file))
        except ValueError as error:
            _say(str(error), err=True)
            return 1
    return asyncio.run(_remove(url, email, args.event_id))


if __name__ == "__main__":
    raise SystemExit(main())
