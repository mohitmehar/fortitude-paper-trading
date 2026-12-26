"""Nudges against costly habits (T12): the detectors and the cost lines.

**Code decides, and nothing else does.** Every function here is pure: it is
handed a draft, his own trade history and a clock, and returns which patterns
matched, two or three plain reasons for each, and - once his own trades show the
pattern often enough - what it has cost him. There is no model call: the fixed
wording ships (rule 3, and spec 04's fallback is the launch wording). The routes
in ``routes_nudges`` read the history and write the choices; this file reads
nothing and writes nothing.

**No nudge names a direction or a price.** Every sentence, the headline and each
reason, is checked against ``WORDS_A_NUDGE_MAY_NOT_USE`` (the list
``apps/web/lib/fixtures/nudges.ts`` and ``@fortitude/ui`` share); a reason that
fails is dropped rather than shown, and a test fails the build if one exists.

**Never pooled.** Every input is one trader's. There is no parameter here that
could carry another trader's trades.

Six of spec 04's eight patterns are built. "Chasing a move" needs a daily ATR
and "Trading into an event" needs the calendar, and neither reaches the api
yet; both stay in the database's CHECK so adding them is code, not a migration.

Money is integer paise throughout and every division rounds explicitly. Days
are counted in tenths, as integers, so no float reaches a trigger or a figure.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Final, Literal, get_args
from uuid import UUID

from fortitude_api.store_nudges import PastTrade, Side
from fortitude_core.timeutil import IST

if TYPE_CHECKING:
    from fortitude_api.config import ApiConfig

__all__ = [
    "ACTIONS",
    "FIXED_WORDING",
    "PATTERNS",
    "WORDS_A_NUDGE_MAY_NOT_USE",
    "Action",
    "Cost",
    "Draft",
    "Match",
    "NudgeRules",
    "NudgeView",
    "Pattern",
    "Source",
    "capital_locked_paise_days",
    "cost_for",
    "detect",
    "evaluate",
    "in_quiet_hours",
    "names_a_direction",
    "usual_risk_paise",
]

Pattern = Literal[
    "revenge_trade",
    "sizing_up_after_a_loss",
    "widening_the_stop",
    "averaging_down",
    "overtrading",
    "late_night",
]
#: The built patterns, in the order two equally costly nudges are shown.
PATTERNS: Final[tuple[Pattern, ...]] = get_args(Pattern)

Action = Literal["go_ahead", "wait_30", "cancel"]
ACTIONS: Final[tuple[Action, ...]] = get_args(Action)

Source = Literal["manual", "chart", "strategy", "agent"]

#: Spec 04's fixed wording. One sentence each; never a direction or a price.
FIXED_WORDING: Final[Mapping[Pattern, str]] = {
    "revenge_trade": "You opened this soon after a stop-out on the same instrument.",
    "sizing_up_after_a_loss": "This risks more than your usual amount, straight after a loss.",
    "widening_the_stop": "You are moving your stop further from the price.",
    "averaging_down": "You are adding to a trade that is losing.",
    "overtrading": "This is more trades than you usually make in a day.",
    "late_night": "This is outside your usual trading hours.",
}

#: Words a nudge may never contain: a direction to take, or a price to aim at.
WORDS_A_NUDGE_MAY_NOT_USE: Final[tuple[str, ...]] = (
    "buy",
    "sell",
    "long",
    "short",
    "target",
    "upside",
    "downside",
    "rally",
    "crash",
    "bullish",
    "bearish",
    "will rise",
    "will fall",
    "should rise",
    "should fall",
)

# Whole words, so "along" is not read as "long".
_FORBIDDEN: Final = re.compile(rf"\b({'|'.join(WORDS_A_NUDGE_MAY_NOT_USE)})\b", re.IGNORECASE)

#: Exit reasons that count as being stopped out. A forced close is a stop the
#: venue took, and feels the same to the trader.
_STOPPED_OUT: Final = frozenset({"stop", "forced"})

_TENTHS_PER_DAY: Final = 10
_SECONDS_PER_DAY: Final = 86_400


def names_a_direction(sentence: str) -> bool:
    return _FORBIDDEN.search(sentence) is not None


@dataclass(frozen=True, slots=True)
class NudgeRules:
    """The triggers. Every default is spec 04's (Assumption); ``ApiConfig`` sets them."""

    cost_min_trades: int = 5
    revenge_window: timedelta = timedelta(minutes=120)
    sizing_lookback: int = 20
    overtrading_margin: int = 2
    overtrading_lookback_days: int = 30
    overtrading_min_days: int = 5
    late_start: time = time(23, 0)
    late_end: time = time(7, 0)
    max_per_card: int = 2

    @classmethod
    def from_config(cls, config: ApiConfig) -> NudgeRules:
        return cls(
            cost_min_trades=config.nudge_cost_min_trades,
            revenge_window=timedelta(minutes=config.nudge_revenge_window_minutes),
            sizing_lookback=config.nudge_sizing_lookback_trades,
            overtrading_margin=config.nudge_overtrading_margin,
            overtrading_lookback_days=config.nudge_overtrading_lookback_days,
            overtrading_min_days=config.nudge_overtrading_min_days,
            late_start=time(config.nudge_late_start_hour_ist, 0),
            late_end=time(config.nudge_late_end_hour_ist, 0),
            max_per_card=config.nudge_max_per_card,
        )


@dataclass(frozen=True, slots=True)
class Draft:
    """What he is about to do: a new entry, or dragging an open stop away."""

    symbol: str
    side: Side
    risk_paise: int
    source: Source = "manual"
    #: True only when the move takes an open stop further from the price.
    widening_stop: bool = False


@dataclass(frozen=True, slots=True)
class Match:
    pattern: Pattern
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Cost:
    """A cost line in parts, so a rupee figure inside it stays integer paise.

    ``rank`` orders two nudges and is never shown: different patterns measure
    different things (rupees lost, rupee-days held), so it is a ranking proxy.
    """

    parts: tuple[Mapping[str, str], ...]
    rank: int


@dataclass(frozen=True, slots=True)
class NudgeView:
    pattern: Pattern
    text: str
    reasons: tuple[str, ...]
    cost: Cost | None
    fewer: bool
    source: Literal["fixed"] = "fixed"


# ---------------------------------------------------------------------------
# Small helpers. Integers only.
# ---------------------------------------------------------------------------


def in_quiet_hours(now: datetime, start: time, end: time) -> bool:
    """Is ``now`` inside the window on his clock (IST)? The window may cross midnight."""
    local = now.astimezone(IST).time().replace(tzinfo=None)
    if start == end:
        return False
    if start < end:
        return start <= local < end
    return local >= start or local < end


def _avg_toward_zero(total: int, n: int) -> int:
    """``total / n`` rounded toward zero, so an average loss is never overstated."""
    q = abs(total) // n
    return q if total >= 0 else -q


def _tenths(value: int) -> str:
    """An integer count of tenths as "2.4"."""
    return f"{value // 10}.{value % 10}"


def _days_tenths(trade: PastTrade, now: datetime) -> int:
    end = trade.closed_at if trade.closed_at is not None else now
    seconds = max(0, int((end - trade.opened_at).total_seconds()))
    return seconds * _TENTHS_PER_DAY // _SECONDS_PER_DAY


def _closed(trades: Sequence[PastTrade]) -> list[PastTrade]:
    return [t for t in trades if t.closed_at is not None and t.result_paise is not None]


def _result(trade: PastTrade) -> int:
    return trade.result_paise if trade.result_paise is not None else 0


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def usual_risk_paise(history: Sequence[PastTrade], lookback: int) -> int | None:
    """His average risk over his last ``lookback`` trades with a card, rounded down."""
    risks = [t.risk_paise for t in sorted(history, key=lambda t: t.opened_at) if t.risk_paise]
    recent = risks[-lookback:]
    if not recent:
        return None
    return sum(recent) // len(recent)


# ---------------------------------------------------------------------------
# The detectors. Each looks at the draft and his history and nothing else.
# ---------------------------------------------------------------------------


def _revenge(
    draft: Draft, history: Sequence[PastTrade], now: datetime, rules: NudgeRules
) -> Match | None:
    stops = [
        t
        for t in history
        if t.symbol == draft.symbol
        and t.closed_at is not None
        and t.exit_reason in _STOPPED_OUT
        and timedelta(0) <= now - t.closed_at <= rules.revenge_window
    ]
    if not stops:
        return None
    last = max(stops, key=lambda t: t.closed_at or now)
    minutes = int((now - (last.closed_at or now)).total_seconds()) // 60
    return Match(
        "revenge_trade",
        (
            f"Your last trade on this instrument hit its stop "
            f"{_plural(minutes, 'minute', 'minutes')} ago.",
            "A trade opened to win a loss back is sized by the loss, not by the setup.",
            "The same setup will still be there after a pause.",
        ),
    )


def _sizing_up(
    draft: Draft, history: Sequence[PastTrade], now: datetime, rules: NudgeRules
) -> Match | None:
    # Spec 04: below the minimum there is no "usual" worth comparing to.
    with_risk = [t for t in history if t.risk_paise]
    if len(with_risk) < rules.cost_min_trades:
        return None
    closed = sorted(_closed(history), key=lambda t: t.closed_at or now)
    if not closed or _result(closed[-1]) >= 0:
        return None
    usual = usual_risk_paise(history, rules.sizing_lookback)
    if usual is None or draft.risk_paise <= usual:
        return None
    pct = draft.risk_paise * 100 // usual
    return Match(
        "sizing_up_after_a_loss",
        (
            f"This risks {pct}% of your usual amount.",
            "Your last closed trade was a loss.",
            "Raising the stake to make a loss back makes the next loss bigger too.",
        ),
    )


def _widening(draft: Draft) -> Match | None:
    if not draft.widening_stop:
        return None
    return Match(
        "widening_the_stop",
        (
            "Moving the stop away raises the most you can lose on this trade.",
            "You set the stop when you planned the trade, before the price came near it.",
            "If the plan still holds, the stop where you set it is the plan.",
        ),
    )


def _averaging_down(draft: Draft, history: Sequence[PastTrade]) -> Match | None:
    losing = [
        t
        for t in history
        if t.closed_at is None
        and t.symbol == draft.symbol
        and t.side == draft.side
        and t.unrealised_paise < 0
    ]
    if not losing:
        return None
    return Match(
        "averaging_down",
        (
            "Your open trade on this instrument is losing right now.",
            "Adding makes one losing trade bigger instead of starting a fresh one.",
            "If the first idea was wrong, a bigger position makes it cost more.",
        ),
    )


def _overtrading(history: Sequence[PastTrade], now: datetime, rules: NudgeRules) -> Match | None:
    # The trading day starts 00:00 UTC (CLAUDE.md), so "today" is the UTC date.
    today = now.date()
    start = today - timedelta(days=rules.overtrading_lookback_days)
    per_day = Counter(t.opened_at.date() for t in history if start <= t.opened_at.date() < today)
    days = len(per_day)
    if days < rules.overtrading_min_days:
        return None
    total = sum(per_day.values())
    # This one counts: it is the trade he is about to make.
    today_count = 1 + sum(1 for t in history if t.opened_at.date() == today and t.opened_at <= now)
    # today > total / days + margin, in integers.
    if today_count * days <= total + rules.overtrading_margin * days:
        return None
    return Match(
        "overtrading",
        (
            f"This would be trade {today_count} today. On the days you trade, "
            f"you usually make about {_tenths(total * 10 // days)}.",
            "Busy days tend to mean quicker decisions with less checking.",
            "Stopping for the day is a decision too.",
        ),
    )


def _late_night(now: datetime, quiet: tuple[time, time]) -> Match | None:
    start, end = quiet
    if not in_quiet_hours(now, start, end):
        return None
    local = now.astimezone(IST)
    return Match(
        "late_night",
        (
            f"It is {local:%H:%M} on your clock, inside your quiet hours "
            f"({start:%H:%M} to {end:%H:%M}).",
            "Late decisions are often tired decisions.",
            "The stop works while you sleep, but you will not be watching the trade.",
        ),
    )


def detect(
    draft: Draft,
    history: Sequence[PastTrade],
    now: datetime,
    rules: NudgeRules,
    quiet: tuple[time, time] | None = None,
) -> list[Match]:
    """Every pattern this draft matches, from his own history.

    Spec 04: strategy and agent trades get no nudge, because the mandate already
    covers them. A dragged stop is checked for widening only; the other five are
    about opening a trade.
    """
    if draft.source not in ("manual", "chart"):
        return []
    if draft.widening_stop:
        found = [_widening(draft)]
    else:
        found = [
            _revenge(draft, history, now, rules),
            _sizing_up(draft, history, now, rules),
            _averaging_down(draft, history),
            _overtrading(history, now, rules),
            _late_night(now, quiet or (rules.late_start, rules.late_end)),
        ]
    return [m for m in found if m is not None]


# ---------------------------------------------------------------------------
# Cost lines: what the habit has cost him, counted from his own tagged trades.
# ---------------------------------------------------------------------------


def _text(value: str) -> Mapping[str, str]:
    return {"text": value}


def _paise(value: int) -> Mapping[str, str]:
    return {"paise": str(value)}


def _win_rate(tagged: Sequence[PastTrade], others: Sequence[PastTrade]) -> Cost | None:
    """ "2 of 6 won, against 9 of 15 otherwise" - only when it was worse."""
    t, o = _closed(tagged), _closed(others)
    if not t or not o:
        return None
    t_wins = sum(1 for x in t if _result(x) > 0)
    o_wins = sum(1 for x in o if _result(x) > 0)
    if t_wins * len(o) >= o_wins * len(t):
        return None
    lost = sum(-_result(x) for x in t if _result(x) < 0)
    return Cost(
        (_text(f"{t_wins} of {len(t)} won, against {o_wins} of {len(o)} otherwise"),),
        rank=lost,
    )


def _sizing_cost(tagged: Sequence[PastTrade], others: Sequence[PastTrade]) -> Cost | None:
    """What the same losing trades would have lost at his usual size."""
    usual = usual_risk_paise(others, len(others))
    if usual is None:
        return None
    extra = 0
    for x in _closed(tagged):
        risk = x.risk_paise or 0
        if _result(x) >= 0 or risk <= usual:
            continue
        extra += (-_result(x)) * (risk - usual) // risk
    if extra <= 0:
        return None
    return Cost(
        (
            _text("Sizing up after a loss cost you "),
            _paise(extra),
            _text(f" more than your usual size would have, over {len(tagged)} trades"),
        ),
        rank=extra,
    )


def _widening_cost(tagged: Sequence[PastTrade]) -> Cost | None:
    """Rupees lost beyond the loss he planned, and how many ended past it."""
    beyond = 0
    past = 0
    for x in _closed(tagged):
        if x.risk_paise is None or _result(x) >= 0:
            continue
        overrun = -_result(x) - x.risk_paise
        if overrun > 0:
            beyond += overrun
            past += 1
    if beyond <= 0:
        return None
    return Cost(
        (
            _text("Widened stops cost you "),
            _paise(beyond),
            _text(f" beyond the loss you planned; {past} of {len(tagged)} ended past it"),
        ),
        rank=beyond,
    )


def capital_locked_paise_days(trades: Sequence[PastTrade], now: datetime) -> int:
    """Margin x days held, summed; an open trade counts its days so far (spec 04)."""
    return sum((t.margin_paise or 0) * _days_tenths(t, now) // _TENTHS_PER_DAY for t in trades)


def _averaging_cost(
    tagged: Sequence[PastTrade], others: Sequence[PastTrade], now: datetime
) -> Cost | None:
    """Capital locked up: days held and margin held, against his other trades."""
    t_days = sum(_days_tenths(x, now) for x in tagged) // len(tagged)
    o_days = sum(_days_tenths(x, now) for x in others) // len(others)
    if t_days <= o_days:
        return None
    held = sum(x.margin_paise or 0 for x in tagged)
    lost = sum(1 for x in _closed(tagged) if _result(x) < 0)
    return Cost(
        (
            _text(f"{_tenths(t_days)} days held against {_tenths(o_days)}, "),
            _paise(held),
            _text(f" held; {lost} of {len(tagged)} lost"),
        ),
        rank=capital_locked_paise_days(tagged, now),
    )


def _overtrading_cost(tagged: Sequence[PastTrade], others: Sequence[PastTrade]) -> Cost | None:
    """His average result a trade on busy days, against the rest."""
    t, o = _closed(tagged), _closed(others)
    if not t or not o:
        return None
    busy = _avg_toward_zero(sum(_result(x) for x in t), len(t))
    normal = _avg_toward_zero(sum(_result(x) for x in o), len(o))
    if busy >= normal:
        return None
    return Cost(
        (
            _text("Busy days have averaged "),
            _paise(busy),
            _text(" a trade, against "),
            _paise(normal),
            _text(" on other days"),
        ),
        rank=(normal - busy) * len(t),
    )


def cost_for(
    pattern: Pattern,
    tagged_ids: frozenset[UUID],
    history: Sequence[PastTrade],
    now: datetime,
    rules: NudgeRules,
) -> Cost | None:
    """The cost line, or None.

    None below the minimum (5 of his trades with the pattern, open or closed,
    and 5 without), and None when the pattern trades did no worse than his
    others (spec 04: cost only if unfavourable).
    """
    tagged = [t for t in history if t.position_id in tagged_ids]
    others = [t for t in history if t.position_id not in tagged_ids]
    if len(tagged) < rules.cost_min_trades or len(others) < rules.cost_min_trades:
        return None
    if pattern in ("revenge_trade", "late_night"):
        return _win_rate(tagged, others)
    if pattern == "sizing_up_after_a_loss":
        return _sizing_cost(tagged, others)
    if pattern == "widening_the_stop":
        return _widening_cost(tagged)
    if pattern == "averaging_down":
        return _averaging_cost(tagged, others, now)
    return _overtrading_cost(tagged, others)


# ---------------------------------------------------------------------------
# The whole thing
# ---------------------------------------------------------------------------


def evaluate(
    draft: Draft,
    history: Sequence[PastTrade],
    tags: Mapping[str, frozenset[UUID]],
    fewer: frozenset[str],
    now: datetime,
    rules: NudgeRules,
    quiet: tuple[time, time] | None = None,
) -> list[NudgeView]:
    """The nudges for one draft, costliest first, at most ``rules.max_per_card``.

    A pattern he asked to see fewer of shows only when his own trades give it a
    cost line: the habit is then costing him money he can see, which is the
    case a nudge exists for.
    """
    views: list[NudgeView] = []
    for match in detect(draft, history, now, rules, quiet):
        cost = cost_for(match.pattern, tags.get(match.pattern, frozenset()), history, now, rules)
        is_fewer = match.pattern in fewer
        if is_fewer and cost is None:
            continue
        reasons = tuple(r for r in match.reasons if not names_a_direction(r))
        views.append(
            NudgeView(
                pattern=match.pattern,
                text=FIXED_WORDING[match.pattern],
                reasons=reasons,
                cost=cost,
                fewer=is_fewer,
            )
        )
    order = {p: i for i, p in enumerate(PATTERNS)}
    views.sort(key=lambda v: (-(v.cost.rank if v.cost else -1), order[v.pattern]))
    return views[: rules.max_per_card]
