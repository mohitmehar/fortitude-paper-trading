"""``WorldView``: the calendar, headlines and large-wallet figures.

Headline and calendar *titles* and a calendar *result* are text we did not write,
so they come back as plain strings on records the facts builder passes through
``screen`` and the prompt fence. That is unchanged by this adapter; it only
fetches.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from fortitude_agent.domain import CalendarEvent, UntrustedItem, WalletFigure
from fortitude_agent.store.db import AgentDb
from fortitude_agent.store.market import db_kind, domain_kind

_UPCOMING = """
select id::text as id, kind, ts, instruments, title, result
  from calendar_events
 where kind = any(%s) and ts >= %s and ts < %s
 order by ts
"""

_ONE = (
    "select id::text as id, kind, ts, instruments, title, result from calendar_events where id = %s"
)

_HEADLINES = """
select title, source from news_items
 where instruments && %s
 order by ts desc
 limit %s
"""

# The newest figure of each kind. Staleness is the facts builder's call (60
# minutes, config), so a stale figure is returned and then left out of the prompt.
_WALLET = """
select distinct on (kind) kind, source, figure, unit, observed_at, threshold_crossed
  from wallet_signals
 order by kind, observed_at desc
"""


def _event(row: dict[str, Any]) -> CalendarEvent:
    result = row["result"]
    return CalendarEvent(
        id=str(row["id"]),
        kind=domain_kind(str(row["kind"])),
        ts=row["ts"],
        instruments=tuple(str(s) for s in row["instruments"]),
        title=str(row["title"]),
        result=None if result is None else str(result),
    )


def wallet_line(kind: str, figure: Decimal, unit: str) -> str:
    """A fact with no direction, built by code from a number and its unit."""
    return f"{kind}: {figure.normalize():f} {unit}".strip()


class PgWorldView:
    def __init__(self, db: AgentDb) -> None:
        self._db = db

    def upcoming_events(
        self, kinds: list[str], start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        return [
            _event(r) for r in self._db.all(_UPCOMING, ([db_kind(k) for k in kinds], start, end))
        ]

    def get_event(self, event_id: str) -> CalendarEvent | None:
        row = self._db.one(_ONE, (event_id,))
        return None if row is None else _event(row)

    def headlines(self, symbols: list[str], limit: int) -> list[UntrustedItem]:
        rows = self._db.all(_HEADLINES, (symbols, limit))
        return [UntrustedItem("headline", r["title"], r["source"]) for r in rows]

    def wallet_figures(self) -> list[WalletFigure]:
        return [
            WalletFigure(
                kind=r["kind"],
                line=wallet_line(r["kind"], Decimal(r["figure"]), r["unit"]),
                source=r["source"],
                observed_at=r["observed_at"],
                threshold_crossed=bool(r["threshold_crossed"]),
            )
            for r in self._db.all(_WALLET)
        ]
