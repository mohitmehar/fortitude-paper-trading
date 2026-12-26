"""News rows and the store port. ``news_items`` holds source text, never model output."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol

ScreenStatus = Literal["clean", "quarantined"]


@dataclass(frozen=True, slots=True)
class NewsItem:
    url: str
    title: str  # screened, normalised, capped publisher text. Nothing a model wrote.
    domain: str
    published: datetime
    instruments: tuple[str, ...]
    fetched_at: datetime
    screen_status: ScreenStatus = "clean"
    source: str = "GDELT"


@dataclass(frozen=True, slots=True)
class ScreenLogRow:
    source_kind: str
    item_ref: str
    verdict: str
    reason_code: str
    layer: str
    created_at: datetime


class NewsStore(Protocol):
    async def upsert(self, items: list[NewsItem]) -> None: ...
    async def visible(self, instrument: str, since: datetime) -> list[NewsItem]:
        """Clean items only. A quarantined item is never returned by any read."""
        ...

    async def known_clean(self, urls: list[str]) -> set[str]:
        """Which of these URLs are already stored and clean, so they are not screened again."""
        ...

    async def last_success(self, instrument: str) -> datetime | None: ...
    async def mark_success(self, instrument: str, at: datetime) -> None: ...
    async def log_screen(self, row: ScreenLogRow) -> None: ...


@dataclass
class InMemoryNewsStore:
    items: dict[str, NewsItem] = field(default_factory=dict)
    successes: dict[str, datetime] = field(default_factory=dict)
    screen_log: list[ScreenLogRow] = field(default_factory=list)

    async def upsert(self, items: list[NewsItem]) -> None:
        for it in items:
            old = self.items.get(it.url)
            if old is None:
                self.items[it.url] = it
                continue
            merged = tuple(sorted(set(old.instruments) | set(it.instruments)))
            # Keep the earliest row; a quarantine verdict always wins.
            keep = it if it.screen_status == "quarantined" or it.published < old.published else old
            self.items[it.url] = replace(keep, instruments=merged)

    async def visible(self, instrument: str, since: datetime) -> list[NewsItem]:
        return sorted(
            (
                i
                for i in self.items.values()
                if i.screen_status == "clean"
                and instrument in i.instruments
                and i.published >= since
            ),
            key=lambda i: i.published,
            reverse=True,
        )

    async def known_clean(self, urls: list[str]) -> set[str]:
        return {
            u for u in urls if (i := self.items.get(u)) is not None and i.screen_status == "clean"
        }

    async def last_success(self, instrument: str) -> datetime | None:
        return self.successes.get(instrument)

    async def mark_success(self, instrument: str, at: datetime) -> None:
        self.successes[instrument] = at

    async def log_screen(self, row: ScreenLogRow) -> None:
        self.screen_log.append(row)
