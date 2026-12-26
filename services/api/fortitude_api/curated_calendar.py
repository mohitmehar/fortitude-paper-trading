"""The hand-curated calendar (PRD T6): read for traders, write for the curator.

"Calendar curated by hand each week." Nothing here fetches a calendar from
anywhere: the owner checks each date against its primary source (BLS, the
Federal Reserve, EIA, the Labor Department, a company's IR page), records where
in ``source_note``, and enters it through ``/v1/admin/calendar`` or
``python -m fortitude_api.calendar_cli``. Both go through the functions below,
so a seeded row and a typed row are validated, stamped and audited the same way.

Times are stored UTC and sent as UTC ISO-8601; screens show IST (CLAUDE.md,
"Time"). The US session comes from ``fortitude_core.market_hours`` with the
NYSE holidays from ``market_holidays``, so "US market shut" on Home is the same
answer the risk engine gets.

Titles are facts only ("US inflation figures"), never a forecast, and the
curator's free text is shown, never obeyed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol
from urllib.parse import urlsplit
from uuid import UUID

from fortitude_api import copy
from fortitude_api.context import ServiceError
from fortitude_api.store_calendar import (
    CalendarEventRow,
    CalendarRead,
    CalendarWrite,
    EventFields,
)
from fortitude_core.audit import Actor, Subject
from fortitude_core.instruments import BETA_INSTRUMENTS
from fortitude_core.logging import find_secret
from fortitude_core.market_hours import MarketStatus, calendar_from_rows, market_status

__all__ = [
    "DEFAULT_WINDOW",
    "IMPORTANCE",
    "INSTRUMENTS",
    "KINDS",
    "MAX_WINDOW",
    "add_event",
    "change_event",
    "event_view",
    "fields_from",
    "read_calendar",
    "remove_event",
    "seed_events",
    "us_market_view",
]

#: The CHECK in 0034, in the same order.
KINDS: Final = ("FOMC", "CPI", "JOBS", "CLAIMS", "EIA", "OPEC", "RBI", "earnings")
IMPORTANCE: Final = ("high", "medium", "low")
INSTRUMENTS: Final = tuple(i.symbol for i in BETA_INSTRUMENTS)

# (Assumption) A screen asks for "the next week"; nobody needs more than two
# months in one answer, and the bound keeps the read cheap.
DEFAULT_WINDOW: Final = timedelta(days=14)
MAX_WINDOW: Final = timedelta(days=62)

_TITLE_MAX: Final = 120
_NOTE_MIN: Final = 3
_NOTE_MAX: Final = 300
_URL_MAX: Final = 500


class _Tx(CalendarRead, CalendarWrite, Protocol):
    """What the curator's functions need: the admin transaction's calendar half
    plus ``audit``. Spelled out so the CLI and the routes share one type."""

    async def audit(
        self,
        *,
        actor: Actor,
        action: str,
        subject: Subject,
        inputs: Mapping[str, Any],
        payload: Mapping[str, Any],
        user_id: UUID | None = None,
    ) -> int: ...


def _bad(field: str) -> ServiceError:
    return ServiceError(422, copy.CHECK_DETAILS, code="bad_input", extra={"field": field})


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _plain(value: object, field: str, lo: int, hi: int) -> str:
    if not isinstance(value, str):
        raise _bad(field)
    text = " ".join(value.split())
    if not lo <= len(text) <= hi or any(ord(c) < 32 for c in text):
        raise _bad(field)
    return text


def fields_from(raw: Mapping[str, Any]) -> EventFields:
    """Validate what the curator sent. Every refusal names the field."""
    kind = raw.get("kind")
    if kind not in KINDS:
        raise _bad("kind")

    title = _plain(raw.get("title"), "title", 1, _TITLE_MAX)

    instruments = raw.get("instruments")
    if not isinstance(instruments, list | tuple) or not instruments:
        raise _bad("instruments")
    chosen: list[str] = []
    for symbol in instruments:
        if symbol not in INSTRUMENTS:
            raise _bad("instruments")
        if symbol not in chosen:
            chosen.append(symbol)

    starts = raw.get("starts_at")
    if isinstance(starts, str):
        try:
            starts = datetime.fromisoformat(starts)
        except ValueError:
            raise _bad("starts_at") from None
    if not isinstance(starts, datetime) or starts.tzinfo is None:
        # A naive time is a guess about which clock it was typed in. No.
        raise _bad("starts_at")

    importance = raw.get("importance", "medium")
    if importance not in IMPORTANCE:
        raise _bad("importance")

    url = raw.get("source_url")
    if url is not None:
        if not isinstance(url, str) or len(url) > _URL_MAX:
            raise _bad("source_url")
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.netloc:
            raise _bad("source_url")

    note = _plain(raw.get("source_note"), "source_note", _NOTE_MIN, _NOTE_MAX)

    return EventFields(
        kind=str(kind),
        title=title,
        instruments=tuple(chosen),
        starts_at=starts.astimezone(UTC),
        importance=str(importance),
        source_url=url,
        source_note=note,
    )


def event_view(row: CalendarEventRow, *, admin: bool = False) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": str(row.id),
        "kind": row.kind,
        "title": row.title,
        "instruments": list(row.instruments),
        "starts_at": _iso(row.starts_at),
        "importance": row.importance,
        "source_url": row.source_url,
        "source_note": row.source_note,
    }
    if admin:
        view["created_by"] = None if row.created_by is None else str(row.created_by)
        view["updated_at"] = _iso(row.updated_at)
        view["removed_at"] = None if row.removed_at is None else _iso(row.removed_at)
    return view


def us_market_view(status: MarketStatus) -> dict[str, Any]:
    return {
        "open": status.open,
        "reason": None if status.reason is None else str(status.reason),
        "next_open_at": None if status.next_open_utc is None else _iso(status.next_open_utc),
        "next_close_at": None if status.next_close_utc is None else _iso(status.next_close_utc),
    }


def _window(
    now: datetime, start: datetime | None, end: datetime | None
) -> tuple[datetime, datetime]:
    """Default: from now, two weeks. Naive times are refused, not guessed."""
    if start is not None and start.tzinfo is None:
        raise _bad("from")
    if end is not None and end.tzinfo is None:
        raise _bad("to")
    lo = (start or now).astimezone(UTC)
    hi = end.astimezone(UTC) if end is not None else lo + DEFAULT_WINDOW
    if hi <= lo or hi - lo > MAX_WINDOW:
        raise _bad("to")
    return lo, hi


async def read_calendar(
    tx: CalendarRead,
    now: datetime,
    *,
    start: datetime | None,
    end: datetime | None,
    instrument: str | None,
    admin: bool = False,
    include_removed: bool = False,
) -> dict[str, Any]:
    """``GET /v1/calendar``: the events in the window and the US session now."""
    if instrument is not None and instrument not in INSTRUMENTS:
        raise ServiceError(404, copy.CHECK_DETAILS, code="unknown_instrument")
    lo, hi = _window(now, start, end)
    rows = await tx.list_calendar(lo, hi, instrument, include_removed=admin and include_removed)
    holidays = calendar_from_rows(await tx.nyse_holidays())
    newest = max((r.updated_at for r in rows), default=None)
    return {
        "from": _iso(lo),
        "to": _iso(hi),
        "as_of": _iso(now),
        "events": [event_view(r, admin=admin) for r in rows],
        "updated_at": None if newest is None else _iso(newest),
        "us_market": us_market_view(market_status("us_equity", now, holidays)),
    }


def _admin(admin_id: UUID) -> Actor:
    return Actor("admin", str(admin_id))


def _audit_url(url: str | None) -> str | None:
    """The link as the audit row can hold it.

    The audit writer refuses anything shaped like a secret, and a long
    hyphenated press-release slug is exactly that shape. Rather than refuse a
    real link, the audit row keeps its host and path head; the event row keeps
    the whole link.
    """
    if url is None or find_secret({"source_url": url}) is None:
        return url
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/..."


def _audited(view: Mapping[str, Any]) -> dict[str, Any]:
    return {**view, "source_url": _audit_url(view.get("source_url"))}


def _fields_payload(fields: EventFields) -> dict[str, Any]:
    return _audited(
        {
            "kind": fields.kind,
            "title": fields.title,
            "instruments": list(fields.instruments),
            "starts_at": _iso(fields.starts_at),
            "importance": fields.importance,
            "source_url": fields.source_url,
            "source_note": fields.source_note,
        }
    )


async def add_event(
    tx: _Tx, admin_id: UUID, fields: EventFields, now: datetime
) -> CalendarEventRow:
    row = await tx.insert_calendar_event(fields, created_by=admin_id, now=now)
    await tx.audit(
        actor=_admin(admin_id),
        action="calendar_event.added",
        subject=Subject("calendar_event", str(row.id)),
        inputs={"event_id": str(row.id)},
        payload=_fields_payload(fields),
        user_id=None,
    )
    return row


async def change_event(
    tx: _Tx, admin_id: UUID, event_id: UUID, fields: EventFields, now: datetime
) -> CalendarEventRow:
    before = await tx.get_calendar_event(event_id)
    if before is None or before.removed_at is not None:
        raise ServiceError(404, copy.CHECK_DETAILS, code="not_found")
    row = await tx.update_calendar_event(event_id, fields, now=now)
    if row is None:
        raise ServiceError(404, copy.CHECK_DETAILS, code="not_found")
    await tx.audit(
        actor=_admin(admin_id),
        action="calendar_event.changed",
        subject=Subject("calendar_event", str(event_id)),
        inputs={"event_id": str(event_id)},
        payload={"before": _audited(event_view(before)), "after": _fields_payload(fields)},
        user_id=None,
    )
    return row


async def remove_event(tx: _Tx, admin_id: UUID, event_id: UUID, now: datetime) -> CalendarEventRow:
    row = await tx.remove_calendar_event(event_id, now=now)
    if row is None:
        raise ServiceError(404, copy.CHECK_DETAILS, code="not_found")
    await tx.audit(
        actor=_admin(admin_id),
        action="calendar_event.removed",
        subject=Subject("calendar_event", str(event_id)),
        inputs={"event_id": str(event_id)},
        payload={"removed": _audited(event_view(row))},
        user_id=None,
    )
    return row


async def seed_events(
    tx: _Tx, admin_id: UUID, items: Iterable[EventFields], now: datetime
) -> tuple[list[CalendarEventRow], int]:
    """Add each event unless a live row with the same kind, time and title is
    already there. Returns what was added and how many were already present, so
    running the same file twice changes nothing."""
    added: list[CalendarEventRow] = []
    present = 0
    for fields in items:
        if await tx.find_calendar_event(fields.kind, fields.starts_at, fields.title):
            present += 1
            continue
        added.append(await add_event(tx, admin_id, fields, now))
    return added, present
