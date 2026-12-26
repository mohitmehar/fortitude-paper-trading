"""Every number and model id this module assumes, in one place (CLAUDE.md: Assumptions in config).

Model ids are config (D4): wording a timeline is a cheap-model job, so both
research tasks route to the small tier, whose id comes from the environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

from fortitude_core.model_gateway.types import Tier

ROUTES_PATH: Final = Path(__file__).with_name("routes.json")


@dataclass(frozen=True, slots=True)
class ResearchConfig:
    # Assumptions, all from spec 05.
    # GDELT's own 15-minute files (26 Dec 2026), in place of its search service, which
    # refused most requests. One small list, then only the files not yet read.
    gdelt_catch_up: timedelta = timedelta(hours=12)  # how far back a restart or an outage reads
    gdelt_overlap: timedelta = timedelta(
        minutes=30
    )  # re-read after a restart, so no file is missed
    gdelt_late_after: timedelta = timedelta(minutes=45)  # older than this, the source has stalled
    gdelt_max_failures: int = 3  # in a row, then the cycle stops asking
    gdelt_zip_bytes: int = 16 * 1024 * 1024  # they are 2 to 5 MB
    gdelt_text_bytes: int = 160 * 1024 * 1024  # unzipped; they are up to 25 MB
    news_budget: timedelta = timedelta(minutes=4)  # one cycle's allowance for downloads
    news_window: timedelta = timedelta(hours=48)
    news_per_instrument: int = 20
    news_ttl: timedelta = timedelta(minutes=15)
    news_grey_after: timedelta = timedelta(minutes=30)
    news_hide_after: timedelta = timedelta(hours=6)
    dedupe_window: timedelta = timedelta(hours=24)
    blocked_domains: frozenset[str] = frozenset()  # hand-kept; empty at start
    title_cap: int = 200
    stats_max_stale: timedelta = timedelta(hours=3)
    reactions_max_stale: timedelta = timedelta(days=3)
    edgar_max_stale: timedelta = timedelta(days=3)
    fred_max_stale: timedelta = timedelta(days=3)
    reaction_events: int = 8
    reaction_min_events: int = 3
    answer_max_sentences: int = 5
    answer_max_words: int = 90
    questions_per_hour: int = 20
    answer_cache_ttl: timedelta = timedelta(minutes=5)
    # A "typical stop" for how-often-past-a-stop: 1.5x the typical day's move.
    typical_stop_multiple: Decimal = Decimal("1.5")
    # FRED stays off until the owner has a key and has read the terms (see report).
    fred_enabled: bool = False
    sec_contact: str = ""  # SEC requires a contact in the User-Agent
    model_small: str = ""

    @classmethod
    def from_env(cls) -> ResearchConfig:
        return cls(
            fred_enabled=os.environ.get("FORTITUDE_FRED_ENABLED") == "1",
            sec_contact=os.environ.get("FORTITUDE_SEC_CONTACT", ""),
            model_small=os.environ.get("ANTHROPIC_MODEL_SMALL", ""),
        )

    def model_ids(self) -> dict[Tier, str]:
        return {Tier.SMALL: self.model_small}
