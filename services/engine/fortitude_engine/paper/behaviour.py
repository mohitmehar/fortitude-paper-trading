"""Every paper-venue rule, as a named constant with a source note.

Spec, Paper venue 1: "Every venue rule is a named constant in
``venues/paper/behaviour.py`` with a source note. Rules not yet checked against
Delta's docs carry ``confirm=True`` and appear in the fidelity report."

We have no venue account, so "matches Delta" means "matches Delta's documented
rules and the recorded data" (spec, Paper venue 4, Discuss 1: Claude's default,
accepted). Everything below that has not been read off a published Delta page
is ``confirm=True``, and :func:`fidelity_report` prints the list.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Final

__all__ = [
    "BOOK_MAX_AGE_SECONDS",
    "EXIT_BOOK_MAX_AGE_SECONDS",
    "EXIT_FALLBACK_SLIPPAGE_BPS",
    "FILL_LATENCY_MS",
    "GST_ON_FEES_BPS",
    "MAX_LEVERAGE",
    "RULES",
    "Rule",
    "fidelity_report",
    "unconfirmed_rules",
]


@dataclass(frozen=True, slots=True)
class Rule:
    """One venue behaviour, its value, where it came from, and whether it is checked."""

    name: str
    value: str
    source: str
    confirm: bool = False


#: Reject a marketable order if the book snapshot is older than this.
BOOK_MAX_AGE_SECONDS: Final = 10

#: Assumption (review R5, 26 Nov 2026). The oldest book an exit is priced on.
#: A stop or a close is never refused (rule 11), so past this age a market exit
#: does not walk the old depth: it fills at the mark less
#: :data:`EXIT_FALLBACK_SLIPPAGE_BPS`. A resting target or entry, which only
#: fills on a cross, waits for a book younger than this instead of crossing on
#: depth that may be long gone.
EXIT_BOOK_MAX_AGE_SECONDS: Final = 30

#: Assumption (review R5). How far past the mark a market exit fills when there
#: is no book younger than :data:`EXIT_BOOK_MAX_AGE_SECONDS`: 0.5%, against the
#: trader, so a missing book never prices an exit better than a real one would.
EXIT_FALLBACK_SLIPPAGE_BPS: Final = 50

#: Spec, Paper venue 1: "Book walk at the book snapshot at (order received +
#: latency). Latency 100 ms (Assumption)."
FILL_LATENCY_MS: Final = 100

#: 18% of the exchange fee, as a service (spec, Paper venue 2).
GST_ON_FEES_BPS: Final = 1800

#: R6/O1. The ceiling everywhere; `orders_leverage_ceiling` holds it in the
#: database too, and this code does not rely on that alone.
MAX_LEVERAGE: Final = Decimal(5)

#: Levels per side that Module 1 streams (Assumption).
BOOK_DEPTH_LEVELS: Final = 20

RULES: Final[tuple[Rule, ...]] = (
    Rule(
        "fill_price_walks_the_book",
        "buys take asks, sells take bids, each level at its own price, never the mid",
        "spec Paper venue 1, step 2; PRD 'Fills against Delta's live order book'",
    ),
    Rule(
        "fill_latency_ms",
        str(FILL_LATENCY_MS),
        "spec Paper venue 1 (Assumption)",
        confirm=True,
    ),
    Rule(
        "book_max_age_seconds",
        str(BOOK_MAX_AGE_SECONDS),
        "spec Paper venue 1: book older than 10 s rejects STALE_BOOK",
    ),
    Rule(
        "exit_book_max_age_seconds",
        str(EXIT_BOOK_MAX_AGE_SECONDS),
        "review R5 (Assumption): an exit never walks a book older than this",
        confirm=True,
    ),
    Rule(
        "exit_fallback_slippage_bps",
        str(EXIT_FALLBACK_SLIPPAGE_BPS),
        "review R5 (Assumption): no fresh book, a market exit fills at mark less this",
        confirm=True,
    ),
    Rule(
        "book_depth_levels",
        str(BOOK_DEPTH_LEVELS),
        "spec Paper venue 1 (Assumption); what Module 1 streams",
        confirm=True,
    ),
    Rule(
        "depth_exhausted_cancels_the_remainder",
        "the unfilled part is cancelled DEPTH_EXHAUSTED, like IOC",
        "spec Paper venue 1",
    ),
    Rule(
        "resting_limit_fills_on_a_cross_only",
        "no queue position; fills at its own price for the displayed crossing size",
        "spec Paper venue 1, Discuss 1: Claude's default (pessimistic, no trades feed)",
    ),
    Rule(
        "market_order_has_no_price_protection",
        "a market order walks as far as the depth takes it",
        "spec Paper venue 1 (Assumption)",
        confirm=True,
    ),
    Rule(
        "post_only_rejects_rather_than_repricing",
        "POST_ONLY_WOULD_CROSS",
        "spec Paper venue 1",
    ),
    Rule(
        "reduce_only_is_clipped_to_the_open_position",
        "size is clipped, not rejected, when it would exceed the position",
        "spec Paper venue 1 ('to confirm')",
        confirm=True,
    ),
    Rule(
        "stop_triggers_on_mark_price",
        "long's sell stop at mark <= trigger; short's buy stop at mark >= trigger",
        "R6; spec Paper venue 1; db constraint orders_stop_triggers_on_mark",
    ),
    Rule(
        "stop_fills_at_the_next_price_in_the_book",
        "a gap fills wherever the book is, even past the stop",
        "spec Paper venue 3; PRD 'Stops filled at the next available price'",
    ),
    Rule(
        "maker_or_taker",
        "marketable, IOC, FOK and stop-market are taker; resting limit and post-only are maker",
        "spec Paper venue 2",
    ),
    Rule(
        "gst_on_fees_bps",
        str(GST_ON_FEES_BPS),
        "spec Paper venue 2; Indian GST on a service fee",
    ),
    Rule(
        "margin_mode_is_isolated",
        "initial margin per position, so another trade never moves this one's forced close",
        "spec Paper venue 2 (Assumption), Discuss 1",
        confirm=True,
    ),
    Rule(
        "liquidation_price_formula",
        "long E*(1 - 1/L + mmr), short E*(1 + 1/L - mmr)",
        "spec Paper venue 3 (Assumption, formula to confirm on recorded data)",
        confirm=True,
    ),
    Rule(
        "forced_close_fills_at_the_liquidation_price",
        "not at the book; the loss is capped at the position's margin and the "
        "wallet never goes below zero",
        "spec Paper venue 3, Discuss 1: Claude's default (slightly generous)",
        confirm=True,
    ),
    Rule(
        "stop_wins_a_same_tick_race_with_the_target",
        "conservative",
        "spec Paper venue 3, Discuss 2: Claude's default",
    ),
    Rule(
        "funding_grid_starts_at_midnight_utc",
        "every funding_interval_hours from 00:00 UTC",
        "spec Paper venue 3 ('to confirm')",
        confirm=True,
    ),
    Rule(
        "funding_uses_the_settled_rate",
        "the settled rate from funding_rates, not the predicted one; a missing rate is skipped",
        "spec Paper venue 3",
    ),
    Rule(
        "downtime_is_a_gap",
        "on return, every stop and liquidation price is checked against the first fresh prices",
        "D7 'Paper venue down'; PRD STOP; spec Paper venue 3",
    ),
    Rule(
        "trailing_stops_are_not_in_the_beta",
        "market, limit and stop-limit entries only, with GTC, IOC, FOK, post-only, reduce-only",
        "D3, which overrides the spec's Paper venue 1 trailing-stop row",
    ),
    Rule(
        "fx_is_one_frozen_figure_per_fill",
        "stored on the fill; a missing figure rejects new orders NO_FX",
        "spec Paper venue 2, Discuss 2: Claude's default",
    ),
)


def unconfirmed_rules() -> tuple[Rule, ...]:
    """Every rule not yet checked against a published venue page."""
    return tuple(rule for rule in RULES if rule.confirm)


def fidelity_report() -> str:
    """The readout the gate asks for: what we know, and what we only assumed.

    The bar is deliberately labelled, not quietly dropped: with no venue
    account there are no real fills to compare against, so this says so.
    """
    lines = [
        "Paper venue fidelity report",
        "===========================",
        "",
        "Bar: matches the venue's documented rules and the recorded order books,",
        "fee schedule and funding history. There is no venue account, so no real",
        "fill has been compared (spec Paper venue 4, Discuss 1).",
        "",
        f"{len(RULES)} rules, {len(unconfirmed_rules())} still to confirm.",
        "",
        "Unconfirmed:",
    ]
    for rule in unconfirmed_rules():
        lines.append(f"  - {rule.name} = {rule.value}")
        lines.append(f"      source: {rule.source}")
    return "\n".join(lines)
