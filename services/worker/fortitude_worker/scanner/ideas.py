"""Strategy ideas from other venues' public marketplaces: pointers only.

What is kept: the source's name, the link, the listing's title, and a one-line
description cut to 160 characters. What is never kept: code, parameters, rule
files, scripts, or anything a listing gives beyond that. ``IdeaRecord`` has no
field for them, and a one-liner that looks like code is dropped and replaced by
an empty one so a person has to read the source and write the rule themselves.

An idea is not a listing. It becomes a Candidate only when a person writes it
from scratch in Fortitude's rule vocabulary (PRD: "never copied or model-written
code"); copying or closely paraphrasing someone's strategy code is forbidden, and
GPL, AGPL and unlicensed material is ideas only (CLAUDE.md rule 10). So every
record here carries licence "unknown", which means ideas only.

No source is switched on by default. Whether a venue's terms allow an automated
read of its marketplace page is the owner's call; each source is added to the
config by hand after reading its terms.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from urllib.parse import urlsplit

from fortitude_worker.scanner.models import IdeaRecord

TITLE_MAX: Final = 120
ONE_LINER_MAX: Final = 160

_CODE_HINTS = re.compile(
    r"(```|\bdef\s+\w+\(|\bimport\s+\w+|\bfunction\s*\(|=>|#include|\bclass\s+\w+|"
    r"\{[^}]*:[^}]*\}|;\s*$|\bself\.|\bif\s*\(.*\)\s*\{|\bsubmit_order\b|\bapi[_-]?key\b)",
    re.I | re.M,
)


@dataclass(frozen=True, slots=True)
class FeedMapping:
    """Where a source's public JSON listing keeps the three things we record."""

    source_name: str
    list_path: tuple[str, ...]
    title_key: str
    summary_key: str
    url_key: str


def looks_like_code(text: str) -> bool:
    return bool(_CODE_HINTS.search(text))


def one_line(text: str, limit: int = ONE_LINER_MAX) -> str:
    """Single line, whitespace collapsed, cut at ``limit``; empty if it looks like code."""
    flat = " ".join(text.split())
    if looks_like_code(text) or looks_like_code(flat):
        return ""
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _walk(payload: Any, path: Sequence[str]) -> Any:
    for key in path:
        if not isinstance(payload, Mapping) or key not in payload:
            return None
        payload = payload[key]
    return payload


def parse_idea_feed(payload: Any, mapping: FeedMapping, *, found_on: datetime) -> list[IdeaRecord]:
    """Turn a public JSON listing into pointers. Anything unexpected is skipped."""
    items = _walk(payload, mapping.list_path)
    if not isinstance(items, list):
        return []
    out: list[IdeaRecord] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        title = str(item.get(mapping.title_key, "")).strip()
        url = str(item.get(mapping.url_key, "")).strip()
        parts = urlsplit(url)
        if not title or parts.scheme != "https" or not parts.hostname:
            continue
        out.append(
            IdeaRecord(
                source_name=mapping.source_name,
                source_url=url,
                title=one_line(title, TITLE_MAX) or "(untitled)",
                one_liner=one_line(str(item.get(mapping.summary_key, ""))),
                found_on=found_on,
            )
        )
    return out
