"""The activity feed (A5): every proposal, rejection and action.

Reads rows the store hands over (the ``agent_actions`` feed) and shapes them
for S23. No-op checks collapse into one line so he can see it is alive without
reading 96 of them a day. Nothing here feeds a prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

FeedFilter = Literal["all", "proposals", "blocks", "orders"]

_QUIET_CODES = frozenset({"no_action", "stale_price"})


@dataclass(frozen=True, slots=True)
class ActionRow:
    created_at: datetime
    kind: str  # proposed | rejected | placed | noop
    reason_code: str
    reason_text: str
    trade_card_id: str | None = None
    action_id: str = ""


@dataclass(frozen=True, slots=True)
class FeedLine:
    when: datetime
    kind: str
    text: str
    why_link: str | None  # S28 "Why did this happen"
    count: int = 1


def build_feed(rows: list[ActionRow], flt: FeedFilter = "all") -> list[FeedLine]:
    ordered = sorted(rows, key=lambda r: r.created_at, reverse=True)
    out: list[FeedLine] = []
    for row in ordered:
        if row.kind == "noop" and row.reason_code in _QUIET_CODES:
            if flt != "all":
                continue
            if out and out[-1].kind == "checks":
                prev = out[-1]
                n = prev.count + 1
                out[-1] = FeedLine(prev.when, "checks", f"{n} checks, no action", None, n)
            else:
                out.append(FeedLine(row.created_at, "checks", "1 check, no action", None, 1))
            continue
        if flt == "proposals" and row.kind != "proposed":
            continue
        if flt == "blocks" and row.kind != "rejected":
            continue
        if flt == "orders" and row.kind != "placed":
            continue
        link = f"/why/{row.trade_card_id}" if row.trade_card_id else None
        out.append(FeedLine(row.created_at, row.kind, row.reason_text, link))
    return out
