"""GDELT headlines for the eight beta instruments (T5), from its 15-minute files.

GDELT publishes every article it saw as one zipped file each quarter of an hour.
We read the new files and keep the headlines that name one of our instruments.
Its search service, used until 26 Dec 2026, refused most requests; these are
plain files with no request limit that we have met.

Headline, publisher domain and the time GDELT saw it only. We never fetch an
article body. GDELT's terms allow unrestricted use and redistribution with
credit to the GDELT Project, which the news view carries as its source stamp.
"""

from __future__ import annotations

import asyncio
import html
import io
import re
import time
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final
from urllib.parse import urlsplit

from fortitude_worker.news.fetch import Fetcher, FetchError
from fortitude_worker.news.models import NewsItem, NewsStore, ScreenLogRow
from fortitude_worker.news.screen import Classifier, normalise, screen_text
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.instruments import META, instruments_in_title

#: GDELT's own bucket. ``data.gdeltproject.org`` is the same files without https.
GDELT_FILES: Final = "https://storage.googleapis.com/data.gdeltproject.org/gdeltv2/"
LAST_UPDATE_URL: Final = GDELT_FILES + "lastupdate.txt"
STEP: Final = timedelta(minutes=15)
SYMBOLS: Final = tuple(META)

_STAMP: Final = re.compile(r"/(\d{14})\.gkg\.csv\.zip\b")
_TITLE: Final = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>")
_WRITTEN: Final = re.compile(r"<PAGE_PRECISEPUBTIMESTAMP>(\d{14})</PAGE_PRECISEPUBTIMESTAMP>")
_MAX_LINE: Final = 4 * 1024 * 1024
_MAX_URL: Final = 1000


def normal_title(title: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", "", title.lower()).split())


def story_key(title: str) -> str:
    """What two copies of one story share. Many sites end a title with their own name
    ("... | News Radio 1410"), so that part is dropped when a real headline is left."""
    head = re.split(r"\s+[|\u2013\u2014]\s+", title)[0]
    return normal_title(head if len(head.split()) >= 5 else title)


def parse_stamp(raw: str) -> datetime:
    return datetime.strptime(raw, "%Y%m%d%H%M%S").replace(tzinfo=UTC)


def file_url(stamp: datetime) -> str:
    return f"{GDELT_FILES}{stamp:%Y%m%d%H%M%S}.gkg.csv.zip"


@dataclass(frozen=True, slots=True)
class RawArticle:
    url: str
    title: str
    domain: str
    published: datetime


def _article(line: str, window: timedelta) -> RawArticle | None:
    """One row of a file, when its title names an instrument. A bad row is left out."""
    found = _TITLE.search(line)
    if found is None:
        return None
    title = html.unescape(found[1]).strip()
    if not instruments_in_title(title, SYMBOLS):
        return None
    try:
        _, seen, _, domain, url, _ = line.split("\t", 5)
        published = parse_stamp(seen)
        parts = urlsplit(url)
        # An old page GDELT came across again is not news. The page's own time is used for
        # nothing else: many publishers write local time as if it were UTC.
        written = _WRITTEN.search(line)
        if written is not None and published - parse_stamp(written[1]) > window:
            return None
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or len(url) > _MAX_URL:
        return None
    return RawArticle(url=url, title=title, domain=domain or parts.hostname, published=published)


def read_file(data: bytes, cfg: ResearchConfig) -> list[RawArticle]:
    """The matching headlines in one zipped file, read a line at a time so that a small
    server never holds the whole text. Raises ``FetchError`` on a file that is not one."""
    out: list[RawArticle] = []
    read = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if len(names) != 1:
                raise FetchError("GDELT file: expected one member")
            with archive.open(names[0]) as member:
                while raw := member.readline(_MAX_LINE):
                    read += len(raw)
                    if read > cfg.gdelt_text_bytes:
                        raise FetchError("GDELT file: too large unzipped")
                    article = _article(raw.decode("utf-8", errors="replace"), cfg.news_window)
                    if article is not None:
                        out.append(article)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as error:
        if isinstance(error, FetchError):
            raise
        raise FetchError(f"GDELT file: {type(error).__name__}") from error
    return out


def dedupe(articles: list[RawArticle], window_s: int) -> list[RawArticle]:
    """Same URL, or same story within the window: keep the earliest."""
    kept: list[RawArticle] = []
    for a in sorted(articles, key=lambda x: x.published):
        key = story_key(a.title)
        if any(
            k.url == a.url
            or (
                story_key(k.title) == key
                and (a.published - k.published).total_seconds() <= window_s
            )
            for k in kept
        ):
            continue
        kept.append(a)
    return kept


@dataclass
class FilesRead:
    """What one worker has read so far. In memory: a restart re-reads a little."""

    since: datetime | None = None
    done: set[datetime] = field(default_factory=set)
    # Headlines the model could not check, kept for the next cycle: their file is not re-read.
    waiting: list[RawArticle] = field(default_factory=list)


@dataclass
class NewsReport:
    fetched: dict[str, int] = field(default_factory=dict)
    quarantined: int = 0
    files: int = 0  # read this cycle
    missing: int = 0  # never published by the source: not asked for again
    left: int = 0  # out of time: the next cycle reads them
    deferred: int = 0  # the model step failed: neither stored nor shown, tried again next cycle
    reused: int = 0  # already stored and clean: not screened (or paid for) again
    latest: datetime | None = None  # the newest file the source lists
    failures: list[tuple[str, int | None]] = field(default_factory=list)  # news_fetch_failed


async def _latest(fetcher: Fetcher) -> datetime:
    _, text = await fetcher.get_text(LAST_UPDATE_URL)
    found = _STAMP.search(text)
    if found is None:
        raise FetchError("GDELT list: no file named")
    try:
        return parse_stamp(found[1])
    except ValueError as error:
        raise FetchError("GDELT list: bad time") from error


def _wanted(
    latest: datetime, state: FilesRead, now: datetime, cfg: ResearchConfig
) -> list[datetime]:
    """The files not yet read, newest first, so a short cycle still brings the latest news."""
    start = now - cfg.gdelt_catch_up
    if state.since is not None:
        start = max(start, state.since)
    out: list[datetime] = []
    stamp = latest
    while stamp > start:
        if stamp not in state.done:
            out.append(stamp)
        stamp -= STEP
    return out


async def _read_new_files(
    fetcher: Fetcher,
    wanted: list[datetime],
    latest: datetime,
    cfg: ResearchConfig,
    clock: Callable[[], float],
    report: NewsReport,
) -> tuple[list[RawArticle], set[datetime]]:
    articles: list[RawArticle] = []
    done: set[datetime] = set()
    started = clock()
    failed_in_a_row = 0
    for n, stamp in enumerate(wanted):
        out_of_time = clock() - started > cfg.news_budget.total_seconds()
        if out_of_time or failed_in_a_row >= cfg.gdelt_max_failures:
            report.left = len(wanted) - n
            break
        try:
            data = await fetcher.get_bytes(file_url(stamp), cfg.gdelt_zip_bytes)
            # Off the event loop: other jobs keep running while a file is unzipped.
            articles += await asyncio.to_thread(read_file, data, cfg)
        except FetchError as error:
            if error.status == 404 and stamp < latest:
                report.missing += 1
                done.add(stamp)
                continue
            failed_in_a_row += 1
            report.failures.append((f"{stamp:%Y-%m-%dT%H:%MZ}", error.status))
            continue
        failed_in_a_row = 0
        report.files += 1
        done.add(stamp)
    return articles, done


def _newest_for_each(
    articles: list[RawArticle], keep: int
) -> list[tuple[RawArticle, tuple[str, ...]]]:
    """Each article with the instruments its title names, the newest ``keep`` for each.

    Oldest first in and out.
    """
    left = dict.fromkeys(SYMBOLS, keep)
    out: list[tuple[RawArticle, tuple[str, ...]]] = []
    for a in reversed(articles):
        about = tuple(s for s in instruments_in_title(a.title, SYMBOLS) if left[s] > 0)
        for s in about:
            left[s] -= 1
        if about:
            out.append((a, about))
    return out[::-1]


async def _without_repeats(
    articles: list[RawArticle], store: NewsStore, now: datetime, cfg: ResearchConfig
) -> list[RawArticle]:
    """Leave out a story already shown from another publisher within the window.

    One file holds 15 minutes, so most copies of a story arrive in a later cycle."""
    shown: dict[str, str] = {}
    for symbol in SYMBOLS:
        for item in await store.visible(symbol, now - cfg.dedupe_window):
            shown[story_key(item.title)] = item.url
    return [
        a
        for a in articles
        if shown.get(story_key(normalise(a.title, cfg.title_cap)), a.url) == a.url
    ]


async def run_news_fetch(
    fetcher: Fetcher,
    store: NewsStore,
    classifier: Classifier | None,
    *,
    now: datetime,
    cfg: ResearchConfig | None = None,
    state: FilesRead | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> NewsReport:
    """One 15-minute cycle. The last good list is kept whatever fails (we only ever add).

    ``state`` is kept by the caller between cycles, so each file is read once.
    """
    cfg = cfg or ResearchConfig()
    state = state if state is not None else FilesRead()
    report = NewsReport()
    if state.since is None:
        known = [await store.last_success(s) for s in SYMBOLS]
        times = [at for at in known if at is not None]
        whole = len(times) == len(SYMBOLS)
        state.since = min(times) - cfg.gdelt_overlap if whole else now - cfg.gdelt_catch_up
    try:
        latest = await _latest(fetcher)
    except FetchError as error:
        report.failures.append(("lastupdate", error.status))
        return report
    report.latest = latest
    wanted = _wanted(latest, state, now, cfg)
    raw, done = await _read_new_files(fetcher, wanted, latest, cfg, clock, report)

    cutoff = now - cfg.news_window
    raw = [
        a
        for a in [*state.waiting, *raw]
        if a.published >= cutoff and a.domain not in cfg.blocked_domains
    ]
    raw = dedupe(raw, int(cfg.dedupe_window.total_seconds()))
    raw = await _without_repeats(raw, store, now, cfg)
    chosen = _newest_for_each(raw, cfg.news_per_instrument)
    items: list[NewsItem] = []
    waiting: list[RawArticle] = []
    unchecked: set[str] = set()
    stored = await store.known_clean([a.url for a, _ in chosen])
    for a, about in chosen:
        if a.url in stored:
            report.reused += 1
            items.append(
                NewsItem(
                    url=a.url,
                    title="",  # unused: a clean row keeps its stored title on conflict
                    domain=a.domain,
                    published=a.published,
                    instruments=about,
                    fetched_at=now,
                    screen_status="clean",
                )
            )
            continue
        res = await screen_text(a.title, "gdelt_title", classifier, cfg.title_cap)
        if res.reason_code in ("classifier_failed", "classifier_unavailable"):
            # A fault, not a verdict. Fail closed (not shown) but do not let a
            # transient error quarantine the headline for good.
            report.deferred += 1
            waiting.append(a)
            unchecked.update(about)
            continue
        await store.log_screen(
            ScreenLogRow("gdelt_title", a.url, res.verdict, res.reason_code, res.layer, now)
        )
        if not res.clean:
            report.quarantined += 1
        items.append(
            NewsItem(
                url=a.url,
                title=res.clean_text if res.clean else "",
                domain=a.domain,
                published=a.published,
                instruments=about,
                fetched_at=now,
                screen_status="clean" if res.clean else "quarantined",
            )
        )
    await store.upsert(items)
    # Only now: a cycle cut short before this point reads its files again.
    state.done = {s for s in state.done | done if s > now - cfg.gdelt_catch_up}
    state.waiting = waiting

    # "No new headlines" is said only when the newest file was read and is recent.
    if latest not in state.done or now - latest > cfg.gdelt_late_after:
        return report
    for symbol in SYMBOLS:
        usable = sum(symbol in i.instruments and i.screen_status == "clean" for i in items)
        # Headlines came and not one could be checked: that is not "no new
        # headlines", so the screen must not be told this instrument is up to date.
        if symbol in unchecked and not usable:
            continue
        await store.mark_success(symbol, now)
        report.fetched[symbol] = sum(symbol in i.instruments for i in items)
    return report
