"""FRED macro series (research panel 5).

**Off by default.** FRED's API terms require a registered key (which this
fetcher, by rule, cannot send) and tell anyone showing third-party series beyond
personal use to get the owner's permission. Every series below is published by a
US government agency (Federal Reserve Board, EIA, BLS, Treasury), but the owner
has not registered a key or signed off the terms, so ``fred_enabled`` is False
and the panel says "Not available right now". The parser, store and panel are
built and tested on a recorded fixture so turning it on is a config change.

If enabled, the page must show FRED's notice (``FRED_NOTICE``).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Final

from fortitude_worker.news.fetch import Fetcher, FetchError
from fortitude_worker.research.config import ResearchConfig

FRED_NOTICE: Final = (
    "This product uses the FRED(R) API but is not endorsed or certified by the "
    "Federal Reserve Bank of St. Louis."
)
GRAPH_URL: Final = "https://fred.stlouisfed.org/graph/fredgraph.csv"
SERIES_TITLES: Final = {
    "DGS10": "10-year Treasury yield",
    "DTWEXBGS": "Broad US dollar index",
    "T10YIE": "10-year inflation breakeven",
    "DCOILWTICO": "WTI crude oil price",
    "DFF": "Federal funds rate",
    "UNRATE": "Unemployment rate",
    "CPIAUCSL": "Consumer price index",
}


@dataclass(frozen=True, slots=True)
class Observation:
    day: date
    value: Decimal


def parse_csv(text: str) -> list[Observation]:
    out: list[Observation] = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2:
            continue
        try:
            out.append(Observation(date.fromisoformat(row[0]), Decimal(row[1])))
        except (ValueError, InvalidOperation):
            continue  # the header, and "." for a missing day
    return sorted(out, key=lambda o: o.day)


@dataclass(frozen=True, slots=True)
class MacroReading:
    series_id: str
    latest: Observation
    month_ago: Observation | None

    @property
    def change(self) -> Decimal | None:
        return None if self.month_ago is None else self.latest.value - self.month_ago.value


def reading(series_id: str, obs: list[Observation]) -> MacroReading | None:
    if not obs:
        return None
    latest = obs[-1]
    cutoff = latest.day - timedelta(days=30)
    earlier = [o for o in obs if o.day <= cutoff]
    return MacroReading(series_id, latest, earlier[-1] if earlier else None)


class MacroStore:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[list[Observation], datetime]] = {}

    def put(self, series_id: str, obs: list[Observation], fetched_at: datetime) -> None:
        self.rows[series_id] = (obs, fetched_at)

    def get(self, series_id: str) -> tuple[list[Observation], datetime] | None:
        return self.rows.get(series_id)


async def refresh_macro(
    fetcher: Fetcher, store: MacroStore, now: datetime, cfg: ResearchConfig
) -> list[str]:
    if not cfg.fred_enabled:
        return list(SERIES_TITLES)
    failed: list[str] = []
    for sid in SERIES_TITLES:
        try:
            _, text = await fetcher.get_text(GRAPH_URL, {"id": sid})
        except FetchError:
            failed.append(sid)
            continue
        store.put(sid, parse_csv(text), now)
    return failed
