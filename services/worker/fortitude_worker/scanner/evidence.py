"""Candidate evidence for the desk, from what the scanner read.

The desk uses it to decide which ideas are worth writing up. A line states what
was read, from where and when, and nothing more: no direction, no target, no
"opportunity" (principle 2; D6's no-forecast rule applies to the desk's notes
too). Funding intervals differ between venues, so the line says the figures are
as published and not directly comparable unless the intervals match.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from fortitude_worker.scanner.models import EvidenceLine, Observation


def _base(symbol: str) -> str:
    """BTCUSDT, BTC-USDT-SWAP and BTCUSD all read as BTC."""
    head = symbol.replace("-", "").upper()
    for suffix in ("USDTSWAP", "USDT", "USD"):
        if head.endswith(suffix):
            return head[: -len(suffix)]
    return head


def funding_by_venue(observations: Sequence[Observation]) -> list[EvidenceLine]:
    """One line per underlying asset read on two or more venues."""
    grouped: dict[str, list[Observation]] = defaultdict(list)
    for o in observations:
        if o.metric == "funding_rate":
            grouped[_base(o.symbol)].append(o)
    lines: list[EvidenceLine] = []
    for base, rows in sorted(grouped.items()):
        if len({r.venue for r in rows}) < 2:
            continue
        parts = ", ".join(f"{r.venue} {r.value:f}" for r in sorted(rows, key=lambda r: r.venue))
        lines.append(
            EvidenceLine(
                f"{base} funding rate as published, per venue: {parts}. "
                "Intervals can differ, so read these as separate figures.",
                tuple((r.source_url, r.fetched_at) for r in rows),
            )
        )
    return lines


def spreads(observations: Sequence[Observation]) -> list[EvidenceLine]:
    return [
        EvidenceLine(
            f"{o.venue} {o.symbol} top-of-book spread {o.value:.2f} bps (computed from the "
            "public best bid and ask).",
            ((o.source_url, o.fetched_at),),
        )
        for o in observations
        if o.metric == "spread_bps"
    ]
