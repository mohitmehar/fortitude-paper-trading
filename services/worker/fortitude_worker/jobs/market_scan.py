"""The desk's scanning job (M5, scout step).

``market_scan`` reads **public** market data from a short list of exchanges and
stores it as sourced observations. ``idea_scout`` reads public listing feeds
that the owner has configured, as pointers only.

Rules the job holds to, each enforced somewhere a test can see:

- Public, unauthenticated, rate-limited reads through ``scanner.fetch`` (an
  allow-listed host list; no credential-like parameter; no redirect).
- One failing source never stops the others, and a failure is recorded in the
  report, never papered over. A parser that meets an unknown shape writes nothing
  for that source.
- Every observation carries its URL and the time it was read.
- Nothing here produces a listing, a rule or a recommendation. Evidence feeds a
  human; the human writes the rule.

The job does not accept an approval and cannot reach orders (R15); it imports
nothing from the engine.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime

import structlog

from fortitude_worker.scanner.fetch import Fetcher, FetchError
from fortitude_worker.scanner.ideas import FeedMapping, parse_idea_feed
from fortitude_worker.scanner.models import Observation, ScanReport, Sink
from fortitude_worker.scanner.venues import (
    ScanParseError,
    WatchList,
    collect_binance,
)

# collect_bybit, collect_okx and collect_delta are deliberately NOT imported
# here. They still exist in scanner.venues and still have tests; they are simply
# not wired in, per D9. Importing them unused would only be noise for the linter
# to trip over, and their absence from this list is the honest signal that one
# source is wired.

_log = structlog.get_logger()


def log_event(level: str, event: str, **fields: object) -> None:
    """Logging must never fail a scan (a closed stream is not a market-data problem)."""
    with contextlib.suppress(ValueError, OSError):
        getattr(_log, level)(event, **fields)


Collector = Callable[[Fetcher, Sequence[str], datetime], Awaitable[list[Observation]]]


def default_sources(watch: WatchList) -> dict[str, tuple[Collector, Sequence[str]]]:
    """Binance only, on the owner's decision of 12 Nov 2026.

    The other three collectors still exist and are still tested; they are simply
    not wired in, and their hosts are off the fetcher's allow-list. Dropping our
    own price venue from here is what closes Q22: the rule that only the adapter
    may reach a venue no longer needs an exemption, because nothing else reaches
    one.

    What it costs, so that nobody rediscovers it as a surprise: the funding rates
    of the venue we actually price against no longer feed the desk's candidate
    evidence, and Binance lists neither silver nor oil, so two of our eight
    instruments have no scan coverage at all.
    """
    return {"binance": (collect_binance, watch.binance)}


async def run_market_scan(
    fetcher: Fetcher,
    sink: Sink,
    *,
    now: datetime,
    watch: WatchList | None = None,
    only: Sequence[str] | None = None,
) -> ScanReport:
    """Collect public market data from every source and write it to ``sink``."""
    report = ScanReport(started_at=now)
    for name, (collector, symbols) in default_sources(watch or WatchList()).items():
        if only is not None and name not in only:
            continue
        try:
            rows = await collector(fetcher, symbols, now)
        except (FetchError, ScanParseError, KeyError, TypeError, ValueError) as error:
            report.failures.append((name, f"{type(error).__name__}: {error}"))
            log_event("warning", "market_scan.source_failed", source=name, error=str(error))
            continue
        await sink.write_observations(rows)
        report.observations += len(rows)
        log_event("info", "market_scan.source_done", source=name, observations=len(rows))
    return report


async def run_idea_scout(
    fetcher: Fetcher,
    sink: Sink,
    feeds: Sequence[tuple[str, FeedMapping]],
    *,
    now: datetime,
) -> ScanReport:
    """Read the owner-configured public listing feeds; record pointers only.

    ``feeds`` is ``(url, mapping)`` pairs. It is empty until the owner has read a
    venue's terms and added it, so by default this does nothing.
    """
    report = ScanReport(started_at=now)
    for url, mapping in feeds:
        try:
            _, payload = await fetcher.get_json(url)
        except FetchError as error:
            report.failures.append((mapping.source_name, str(error)))
            continue
        ideas = parse_idea_feed(payload, mapping, found_on=now)
        await sink.write_ideas(ideas)
        report.ideas += len(ideas)
    return report
