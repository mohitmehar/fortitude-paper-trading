"""The desk's seeded strategies, written in Fortitude's own rule vocabulary.

- A gold trend-follower: long when the daily close is above the 100-day average
  and breaks the 20-day high; leave when the close falls below the 50-day average;
  stop 3% below entry.
- Buy-the-dip on the Nasdaq 100 and on the S&P 500 (one spec each, because one
  strategy covers one instrument): long after a 2% fall in a day while above the
  200-day average; take 3%, or leave after 7 days; stop 2% below entry.
- Eight from the November research (``docs/research/strategies-2026-11.md``), the
  top four of each of its two sections by backtest, named in :data:`BETA_SLUGS`:
  five gold trend rules (daily and hourly) and three Apple hourly rules (a pullback,
  a short dip and an overnight hold). Each is a method, never a person's or a
  firm's strategy.

These are (Assumption) rule sets from the spec, to be confirmed by the owner
before testing. They are written from the plain description of the idea; no
one's code was read or copied, and the source link on each is an idea, not a
code origin (rule 10).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from fortitude_worker.lab.rules import validate_spec

_DIR: Final = Path(__file__).resolve().parent / "strategies"

LAUNCH_SLUGS: Final = {
    "gold-trend-follower": "gold_trend.json",
    "dip-nasdaq-100": "dip_nasdaq100.json",
    "dip-sp-500": "dip_sp500.json",
    # Added 25 Nov 2026 from the strategy research (docs/research/strategies-2026-11.md).
    "gold-trend-quick-exit": "gold_trend_quick_exit.json",
    "gold-ema-trend": "gold_ema_trend.json",
    "gold-hourly-breakout": "gold_hourly_breakout.json",
    "gold-trend-two-horizons": "gold_trend_two_horizons.json",
    "gold-momentum-30d": "gold_momentum_30d.json",
    "apple-pullback-hourly": "apple_pullback_hourly.json",
    "apple-rsi-dip-hourly": "apple_rsi_dip_hourly.json",
    "apple-overnight": "apple_overnight.json",
}

#: The strategies the owner's beta switch may list on their backtest alone
#: (``DESK_BETA_SKIP_GATE``, ADR 0011): the top four of each section of the November
#: research, ranked by return per rupee of deepest fall among those still positive at
#: double costs with 10 or more trades (docs/research/strategies-2026-11.md).
BETA_SLUGS: Final = frozenset(
    {
        # Section A, the strategy types bot and copy-trading platforms run.
        "gold-trend-quick-exit",
        "gold-ema-trend",
        "gold-hourly-breakout",
        "apple-pullback-hourly",
        # Section B, methods from published trading-desk research.
        "gold-trend-two-horizons",
        "apple-rsi-dip-hourly",
        "gold-momentum-30d",
        "apple-overnight",
    }
)


def load_launch_strategies() -> dict[str, Mapping[str, Any]]:
    """slug -> validated spec. Raises if any file leaves the vocabulary."""
    out: dict[str, Mapping[str, Any]] = {}
    for slug, filename in LAUNCH_SLUGS.items():
        spec: dict[str, Any] = json.loads((_DIR / filename).read_text(encoding="utf-8"))
        validate_spec(spec)
        out[slug] = spec
    return out


def catalogue_seed() -> list[dict[str, Any]]:
    """The rows the desk inserts as ``candidate``: rules, source line and version.

    Plain words come from the spec itself (the first case's label is the
    one-liner); the source line is the idea each spec names, which is an idea and
    not a code origin (rule 10). Version is the spec's own ``version``.
    """
    rows: list[dict[str, Any]] = []
    for slug, spec in load_launch_strategies().items():
        source = spec.get("source") or {}
        rows.append(
            {
                "slug": slug,
                "version": int(spec["version"]),
                "name": str(spec["name"]),
                "one_liner": str(spec["cases"][0]["label"]),
                "spec": dict(spec),
                "source_url": source.get("url"),
                "source_idea": source.get("idea"),
            }
        )
    return rows
