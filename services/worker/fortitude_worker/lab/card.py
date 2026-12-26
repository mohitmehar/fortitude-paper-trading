"""The strategy card (M2) and the marketplace order (M1), built by code.

Order of figures: **worst month, deepest fall, then return**. Every number is
rebuilt from the stored trade list, never carried from anywhere else. The card
has a fixed line about past results and never says "best", "top",
"recommended" or "guaranteed" (and never names the venue, rule 9).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Any, Final

from fortitude_core.money import Paise, format_paise
from fortitude_worker.lab.gate import GateResult, GateStatus
from fortitude_worker.lab.lifecycle import (
    PaperProgress,
    Status,
    SwitchDecision,
    can_switch_on,
)
from fortitude_worker.lab.metrics import rebuild
from fortitude_worker.lab.models import BacktestResult
from fortitude_worker.lab.plain import history_span, spec_lines

FIXED_PAST_LINE: Final = "Past results with costs included. They are not a forecast."
FORBIDDEN_WORDS: Final = ("best", "recommended", "top", "guaranteed")
_VENUE_NAMES: Final = ("delta", "binance", "bybit", "okx")
_FORBIDDEN_RE = re.compile(r"\b(" + "|".join(FORBIDDEN_WORDS + _VENUE_NAMES) + r")\b", re.I)


@dataclass(frozen=True, slots=True)
class StrategyCard:
    """Sections in display order. ``switch_on`` is None when the button is hidden."""

    slug: str
    version: int
    status: Status
    sections: tuple[tuple[str, tuple[str, ...]], ...]
    switch_on: SwitchDecision

    def section(self, key: str) -> tuple[str, ...]:
        return dict(self.sections)[key]

    def all_text(self) -> list[str]:
        return [line for _, lines in self.sections for line in lines]


def copy_violations(texts: Sequence[str]) -> list[str]:
    """Forbidden words (and venue names) found in user-facing copy."""
    return [m.group(0) for text in texts for m in _FORBIDDEN_RE.finditer(text)]


def _rupees(paise: int) -> str:
    return format_paise(Paise(paise), whole=True)


def _loss(paise: int) -> str:
    """A worst figure reads as a loss: positive paise are shown as a gain with a plus."""
    return _rupees(paise) if paise <= 0 else f"+{_rupees(paise)}"


def build_card(
    *,
    slug: str,
    spec: Mapping[str, Any],
    status: Status,
    base: BacktestResult,
    gate: GateResult | None,
    gate_status: GateStatus,
    computed_at: datetime,
    paper: PaperProgress | None = None,
    instrument_has_other_owner: bool = False,
) -> StrategyCard:
    metrics = rebuild(base.trades)  # never trust a carried figure
    account = base.account
    decision = can_switch_on(
        status,
        gate_status,
        instrument_has_other_owner=instrument_has_other_owner,
        paper=paper,
    )
    if metrics.trades < 30:
        decision = SwitchDecision(False, "Too few trades to judge.")

    header = [spec["name"], *spec_lines(spec)]
    source = spec.get("source")
    replicates = (
        f"Replicates: {source['idea']} ({source['url']})" if source else "Replicates: no source"
    )
    status_text = paper.label if status is Status.PAPER and paper else status.value
    if status is Status.WATCH:
        status_text += " (the desk is watching it)"
    version_line = f"Version {base.version} · {status_text}"
    notes: list[str] = []
    if status is Status.PAPER and paper is not None:
        notes.append(paper.card_note)

    sections: list[tuple[str, tuple[str, ...]]] = [
        ("rules", tuple(header)),
        ("source", (replicates,)),
        ("version_status", (version_line, *notes)),
        (
            "reference",
            (
                f"On a {_rupees(int(account.budget_paise))} account risking "
                f"{_rupees(int(account.risk_per_trade_paise))} a trade, over "
                f"{history_span((base.data_to - base.data_from).days)}.",
            ),
        ),
        ("worst_month", (f"Worst month: {_loss(int(metrics.worst_month_paise))}",)),
        ("deepest_fall", (f"Deepest fall: {_rupees(int(metrics.deepest_fall_paise))}",)),
        ("return", (f"Return after fees and funding: {_loss(int(metrics.net_pnl_paise))}",)),
    ]
    if gate is not None and gate.passed:
        sections.append(("robustness", gate.robustness_lines))
    elif gate is not None:
        sections.append(("robustness", ("Did not pass the safety check", *gate.reasons)))
    else:
        sections.append(("robustness", ("The safety check has not been run",)))
    sections += [
        (
            "costs",
            (
                f"{metrics.trades} trades · {base.data_from.date()} to {base.data_to.date()}",
                f"Fees and GST {_rupees(int(metrics.fees_paise))} · "
                f"funding {_rupees(int(metrics.funding_paise))} · "
                f"slippage {_rupees(int(metrics.slippage_paise))}",
                *(
                    ("Funding is estimated for part of this period.",)
                    if "funding estimated" in base.warnings
                    else ()
                ),
                *(
                    (f"Only {metrics.trades} trades; too few to judge",)
                    if metrics.trades < 30
                    else ()
                ),
            ),
        ),
        (
            "gate",
            tuple(f"{t.name.replace('_', ' ')}: {t.detail}" for t in gate.tests) if gate else (),
        ),
        ("fixed_line", (FIXED_PAST_LINE,)),
        (
            "stamp",
            (
                f"Data {base.data_from.date()} to {base.data_to.date()} · engine "
                f"{base.engine_version} · computed {computed_at.date()} · source: "
                "exchange price history",
            ),
        ),
    ]
    return StrategyCard(slug, base.version, status, tuple(sections), decision)


@dataclass(frozen=True, slots=True)
class MarketEntry:
    """A row's sort inputs. ``net_pnl_paise`` is carried for display and is never a key."""

    name: str
    bootstrap_resamples: int
    bootstrap_losses: int
    deepest_fall_paise: int
    net_pnl_paise: int = 0


def marketplace_order(entries: Sequence[MarketEntry]) -> list[MarketEntry]:
    """Robustness (share of resamples that made money) high first, then smaller deepest
    fall, then name. Return is never a key; there are no ranks and no "best" labels.
    """

    def key(e: MarketEntry) -> tuple[Fraction, int, str]:
        runs = max(1, e.bootstrap_resamples)
        made_money = Fraction(runs - e.bootstrap_losses, runs)
        return (-made_money, e.deepest_fall_paise, e.name.lower())

    return sorted(entries, key=key)
