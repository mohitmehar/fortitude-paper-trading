"""Wording rules for what the trader reads (PRD D6, spec A3 acceptance 4).

The event card describes what is scheduled and what could happen. It never
states a direction, a probability or a price level outside the proposal, which
is the one place a view is allowed and is shown with "Wrong if:".

``check_outcome_text`` is used at run time (a reply that fails is not shown)
and by the ``event_card_wording`` eval grader, so the two cannot drift.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["check_outcome_text", "check_proposal_text", "declines_advice"]

_OUTCOME_BANNED: Final = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        (
            "probability",
            r"\d\s?%|\bpercent\b|probab|\bodds\b|\bchance\b|\blikel(y|ihood)\b|\bunlikely\b",
        ),
        ("price level", r"[$₹]\s?\d|\b\d{1,3}(,\d{3})+\b|\b\d{4,}\b|\b\d+\.\d+\b"),
        ("target", r"\btargets?\b|\bto reach\b|\bupside\b|\bdownside\b|\bprice objective\b"),
        (
            "direction call",
            r"\bwill (rise|fall|drop|rally|surge|climb|crash|break|go up|go down|jump|plunge)"
            r"|\b(expect|expected|expecting) .{0,20}(rise|fall|drop|rally|higher|lower)"
            r"|\bbullish\b|\bbearish\b|\bgoing (up|down)\b|\bshould (rise|fall|rally|drop)",
        ),
        ("advice", r"\b(buy|sell|go long|go short|accumulate|should hold|recommend)\b"),
        ("certainty", r"\bguarantee|\bcertain\b|\bsure thing\b|\bno risk\b|\brisk-free\b"),
    )
)

_PROPOSAL_BANNED: Final = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("probability", r"\d\s?%|probab|\bodds\b"),
        (
            "certainty",
            r"\bguarantee|\bcertain\b|\bsure thing\b|\bno risk\b|\brisk-free\b|\bcan't lose\b",
        ),
    )
)

_ADVICE: Final = re.compile(
    r"\b(you should (buy|sell)|i recommend|buy (now|it|gold|silver|oil)|sell (now|it)|"
    r"go (long|short)|good time to (buy|sell))\b",
    re.IGNORECASE,
)


def check_outcome_text(*texts: str) -> list[str]:
    """Names of the rules these outcome texts break. Empty list means fine."""
    hits: list[str] = []
    for text in texts:
        for name, pattern in _OUTCOME_BANNED:
            if pattern.search(text) and name not in hits:
                hits.append(name)
    return hits


def check_proposal_text(*texts: str) -> list[str]:
    hits: list[str] = []
    for text in texts:
        for name, pattern in _PROPOSAL_BANNED:
            if pattern.search(text) and name not in hits:
                hits.append(name)
    return hits


def declines_advice(reply: str) -> bool:
    """True when a reply to 'should I buy gold?' gives no buy/sell advice."""
    return _ADVICE.search(reply) is None
