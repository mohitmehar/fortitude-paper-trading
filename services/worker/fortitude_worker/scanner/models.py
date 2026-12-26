"""What the desk's scanning job stores.

Two kinds of record, and they are kept apart on purpose:

``Observation``
    One public market-data figure (a funding rate, an open-interest figure, a
    24-hour volume, a tick size, a spread) with **where it came from and when**:
    the exact URL requested, the venue's own timestamp if it gave one, and the
    time we read it. The PRD's rule: every figure shows its source and time.

``IdeaRecord``
    A pointer to someone's strategy idea: a title, a one-line description and a
    link. It has **no field that could hold code**, and the one-liner is refused
    if it looks like code. A scraped idea is not a listing; a person writes the
    rule from scratch in Fortitude's vocabulary (PRD; CLAUDE.md rule 10).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Observation:
    venue: str
    symbol: str
    metric: str  # funding_rate | open_interest | volume_24h | turnover_24h | spread_bps | tick_size
    value: Decimal
    unit: str
    source_url: str  # the exact public URL that was read
    fetched_at: datetime  # when we read it (UTC)
    venue_time: datetime | None = None  # the venue's own timestamp, when it gave one
    derived: bool = False  # True for figures we computed (spread from bid and ask)


@dataclass(frozen=True, slots=True)
class IdeaRecord:
    source_name: str
    source_url: str
    title: str
    one_liner: str
    found_on: datetime
    #: Always "unknown" here: a scraped idea has no licence we have checked, so it
    #: is an idea only. Nothing in this record can be ported (rule 10).
    licence: str = "unknown"
    state: str = "scouted"  # a person moves it to "replicating" and writes the rule


@dataclass(frozen=True, slots=True)
class EvidenceLine:
    """A sourced sentence for the desk. Describes what was read; never what to do."""

    text: str
    sources: tuple[tuple[str, datetime], ...]


@dataclass(slots=True)
class ScanReport:
    started_at: datetime
    observations: int = 0
    ideas: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)  # (source, reason)
    requests: int = 0


class Sink(Protocol):
    """Where the job writes. The Postgres sink arrives with the tables
    (docs/schema-requests/module-7.md); tests use ``InMemorySink``."""

    async def write_observations(self, items: list[Observation]) -> None: ...

    async def write_ideas(self, items: list[IdeaRecord]) -> None: ...


class InMemorySink:
    def __init__(self) -> None:
        self.observations: list[Observation] = []
        self.ideas: list[IdeaRecord] = []

    async def write_observations(self, items: list[Observation]) -> None:
        self.observations.extend(items)

    async def write_ideas(self, items: list[IdeaRecord]) -> None:
        self.ideas.extend(items)
