"""SEC EDGAR filing metadata for the three US names (research panel 4).

Submissions API only: form type, date and a link to sec.gov. No filing body is
fetched. EDGAR data is public; fair access asks for a declared User-Agent with a
contact and at most 10 requests a second (we make three a day).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Final

from fortitude_worker.news.fetch import Fetcher, FetchError
from fortitude_worker.research.instruments import META

FORMS: Final = ("10-K", "10-Q", "8-K")
SUBMISSIONS: Final = "https://data.sec.gov/submissions/CIK{cik}.json"


@dataclass(frozen=True, slots=True)
class Filing:
    cik: str
    form: str
    filed: date
    accession: str
    url: str  # on sec.gov


def parse_submissions(cik: str, payload: Any) -> list[Filing]:
    try:
        recent = payload["filings"]["recent"]
        forms, dates = recent["form"], recent["filingDate"]
        accs, docs = recent["accessionNumber"], recent["primaryDocument"]
    except (KeyError, TypeError):
        return []
    out: list[Filing] = []
    for form, filed, acc, doc in zip(forms, dates, accs, docs, strict=False):
        if form not in FORMS:
            continue
        try:
            d = date.fromisoformat(str(filed))
        except ValueError:
            continue
        slug = str(acc).replace("-", "")
        out.append(
            Filing(
                cik,
                str(form),
                d,
                str(acc),
                f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{slug}/{doc}",
            )
        )
    return sorted(out, key=lambda f: f.filed, reverse=True)


class FilingStore:
    """In-memory; the Postgres ``filings`` table has the same shape."""

    def __init__(self) -> None:
        self.rows: dict[str, tuple[list[Filing], datetime]] = {}  # cik -> filings, fetched_at

    def put(self, cik: str, filings: list[Filing], fetched_at: datetime) -> None:
        self.rows[cik] = (filings, fetched_at)

    def get(self, cik: str) -> tuple[list[Filing], datetime] | None:
        return self.rows.get(cik)


async def refresh_filings(fetcher: Fetcher, store: FilingStore, now: datetime) -> list[str]:
    """Returns the CIKs that failed. A failure leaves the cached value to age out."""
    failed: list[str] = []
    for meta in META.values():
        if meta.cik is None:
            continue
        try:
            _, payload = await fetcher.get_json(SUBMISSIONS.format(cik=meta.cik))
        except FetchError:
            failed.append(meta.cik)
            continue
        store.put(meta.cik, parse_submissions(meta.cik, payload), now)
    return failed


def utc_midnight(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)
