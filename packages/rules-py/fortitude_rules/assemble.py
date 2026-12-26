"""From a model's proposal to a validated draft. All of this is code.

The model proposed; here code decides (CLAUDE.md rule 3). In order:

1. Every condition is checked against the ``rules_spec.v1`` branch for its type,
   so a condition outside the vocabulary cannot get through.
2. Every figure is range-checked. A bad one is sent back once, as a sentence
   written here (never the model's own text); the second time it becomes an
   "I can't do that yet" card.
3. Every "stated" claim is checked against his words (:mod:`provenance`). What
   he did not say is amber.
4. The numbers the model left out are computed here: the stop (one day's typical
   move), a default target of twice the stop, the default risk, and the 2% clamp.
5. A case that hits a limit is not quietly trimmed. It becomes an unsupported
   card, and the nearest rule that does fit is offered beside it.

A rule without a stop never leaves this module as a case: the stop is always
present, and amber unless he said it in words that talk about a stop.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

import jsonschema

from fortitude_rules.draft import (
    Draft,
    DraftCase,
    Unsupported,
    case_timeframe,
    pct_text,
)
from fortitude_rules.provenance import Words
from fortitude_rules.vocabulary import (
    NEAREST_INSTRUMENT,
    Reason,
    RulesLimits,
    resolve_instrument,
)
from fortitude_worker.lab.plain import condition_words
from fortitude_worker.lab.rules import SpecError

__all__ = ["Assembly", "assemble", "clean_condition", "default_stop_pct", "typical_move_pct"]

_SCHEMA_PATH: Final = (
    Path(__file__).resolve().parents[2] / "schemas" / "json" / "rules_spec.v1.json"
)

#: (Assumption) One day's typical move when there is no price history to measure,
#: per instrument. Used only for the amber stop suggestion: the stop is always
#: shown amber, so he sees and confirms whatever number lands here.
DEFAULT_TYPICAL_MOVE: Final[Mapping[str, Decimal]] = {
    "GOLD": Decimal("1.5"),
    "SILVER": Decimal(3),
    "OIL": Decimal(3),
    "NASDAQ100": Decimal("1.5"),
    "SP500": Decimal("1.5"),
    "NVIDIA": Decimal(3),
    "TESLA": Decimal(4),
    "APPLE": Decimal(2),
}

#: Time words the vocabulary still has no condition for (a window of the day, hours of a market).
_TIME_TYPES: Final = frozenset({"time_window", "market_hours"})
#: Names a model may use for a condition we do have under another name.
_TYPE_ALIASES: Final[Mapping[str, str]] = {
    "time": "time_of_day",
    "clock": "time_of_day",
    "day_of_week": "weekday",
    "session": "us_session",
}
_ZONES: Final[Mapping[str, str]] = {
    "utc": "UTC",
    "gmt": "UTC",
    "z": "UTC",
    "ist": "Asia/Kolkata",
    "india": "Asia/Kolkata",
    "india time": "Asia/Kolkata",
    "asia/kolkata": "Asia/Kolkata",
    "kolkata": "Asia/Kolkata",
    "et": "America/New_York",
    "est": "America/New_York",
    "edt": "America/New_York",
    "ny": "America/New_York",
    "new york": "America/New_York",
    "eastern": "America/New_York",
    "america/new_york": "America/New_York",
}
#: Where the clock sits when he named none. Shown amber until he confirms it.
DEFAULT_ZONE: Final = "Asia/Kolkata"
_DAYS: Final = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_NEWS_TYPES: Final = frozenset({"news", "sentiment", "headline", "view", "opinion"})
_OUTSIDE_TYPES: Final = frozenset({"event", "fed", "fomc", "cpi", "earnings", "calendar", "macro"})

_NO_STOP = re.compile(
    r"\b(no stop|without (?:a |any )?stop|no stop-?loss|without stop-?loss|hold forever|"
    r"never sell|don'?t (?:use|want|need) (?:a )?stop)\b",
    re.I,
)

_RANGE_TEXT: Final[Mapping[tuple[str, str], str]] = {
    ("rsi", "level"): "RSI goes from 1 to 99.",
    ("rsi", "period"): "RSI periods run from 2 to 50 days.",
    ("ma", "period"): "Averages run from 2 to 200 days.",
    ("range_break", "days"): "Highs and lows look back 2 to 100 days.",
    ("price_change", "window_hours"): "Price changes can look back 1 to 720 hours (30 days).",
}

_PARAMS: Final[Mapping[str, tuple[str, ...]]] = {
    "price_change": ("window_hours", "pct"),
    "ma": ("period",),
    "rsi": ("period", "level"),
    "range_break": ("days",),
    "price_level": ("price",),
    "time_of_day": ("time", "tz"),
    "weekday": ("days", "tz"),
    "us_session": (),
}


@cache
def _spec_schema() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    return loaded


@cache
def _branches() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for branch in _spec_schema()["$defs"]["rules_condition"]["oneOf"]:
        out[branch["properties"]["type"]["const"]] = branch
    return out


@dataclass(frozen=True, slots=True)
class _Problem:
    reason: Reason
    detail: str = ""
    #: Worth sending back to the model once (a number it can correct).
    fixable: bool = False


class _Reject(Exception):
    def __init__(self, problem: _Problem, nearest: dict[str, Any] | None = None) -> None:
        super().__init__(problem.reason)
        self.problem = problem
        self.nearest = nearest


@dataclass(slots=True)
class Assembly:
    """The result of one assembly: a draft, or fixes to send back to the model."""

    draft: Draft | None
    fixes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _Ctx:
    words: Words
    limits: RulesLimits
    budget_paise: int
    hints: Mapping[str, Decimal] | None


def typical_move_pct(closes: Sequence[Decimal], *, lookback: int = 90) -> Decimal | None:
    """One day's typical move: the median absolute daily change, in percent.

    Rounded **up** to the next half percent, because a stop suggestion that is too
    tight is the dangerous direction for a trader who simply accepts it. Returns
    ``None`` with fewer than 10 daily moves to look at.
    """
    window = list(closes)[-(lookback + 1) :]
    moves = sorted(abs(b / a - 1) * 100 for a, b in pairwise(window) if a > 0)
    if len(moves) < 10:
        return None
    mid = len(moves) // 2
    median = moves[mid] if len(moves) % 2 else (moves[mid - 1] + moves[mid]) / 2
    return (median * 2).to_integral_value(rounding=ROUND_CEILING) / 2


def default_stop_pct(
    instrument: str, hints: Mapping[str, Decimal] | None, limits: RulesLimits
) -> Decimal:
    """The amber stop: the measured typical move if the caller has one, else the table."""
    raw = (hints or {}).get(instrument) or DEFAULT_TYPICAL_MOVE.get(instrument, Decimal(2))
    return min(max(raw, Decimal("0.5")), limits.stop_max_pct)


def _dec(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = Decimal(str(value))
    except InvalidOperation:
        return None
    return out if out.is_finite() else None


# --------------------------------------------------------------------------- conditions


def _nearest_indicator(kind: str, direction: str) -> dict[str, Any]:
    """The closest supported condition for an indicator we do not have (code's table)."""
    long = direction == "long"
    if kind == "macd":
        return {
            "type": "ma",
            "kind": "ema",
            "period": 26,
            "op": "crosses_above" if long else "crosses_below",
        }
    if kind in {"bollinger", "bollinger_bands", "bb", "stochastic", "cci", "williams"}:
        return {
            "type": "rsi",
            "period": 14,
            "op": "<" if long else ">",
            "level": 30 if long else 70,
        }
    if kind == "vwap":
        return {"type": "ma", "kind": "sma", "period": 20, "op": "above" if long else "below"}
    return {
        "type": "ma",
        "kind": "sma",
        "period": 20,
        "op": "crosses_above" if long else "crosses_below",
    }


def _fix_sign(cond: dict[str, Any], pct: Decimal) -> dict[str, Any]:
    op = cond.get("op")
    if op not in {"<=", ">="}:
        raise _Reject(
            _Problem(Reason.VALUE_OUT_OF_RANGE, "A price change is either a fall or a rise.", True)
        )
    out = dict(cond)
    out["pct"] = pct_text(-abs(pct) if op == "<=" else abs(pct))
    return out


def _normalise_price_change(cond: dict[str, Any], limits: RulesLimits) -> dict[str, Any]:
    """Sign follows the operator, and the window must be at least an hour.

    "Falls 2%" is ``<= -2``: the lab compares the change against ``pct``. A model
    that writes ``<=`` with ``2`` would mean "anything up to +2%", the opposite
    idea, so code sets the sign from the operator and never trusts the model's.
    """
    hours = cond.get("window_hours")
    pct = _dec(cond.get("pct"))
    if not isinstance(hours, int) or isinstance(hours, bool) or pct is None:
        raise _Reject(
            _Problem(
                Reason.VALUE_OUT_OF_RANGE, "A price change needs a window and a percent.", True
            )
        )
    if hours < 1:
        raise _Reject(
            _Problem(Reason.WINDOW_TOO_SHORT), _fix_sign({**cond, "window_hours": 24}, pct)
        )
    if hours > 720:
        raise _Reject(
            _Problem(Reason.VALUE_OUT_OF_RANGE, _RANGE_TEXT[("price_change", "window_hours")], True)
        )
    if not limits.change_min_pct <= abs(pct) <= limits.change_max_pct:
        raise _Reject(
            _Problem(Reason.VALUE_OUT_OF_RANGE, "Price moves run from 0.1% to 50%.", True)
        )
    return _fix_sign(cond, pct)


def _zone(raw: object) -> str:
    return _ZONES.get(" ".join(str(raw or "").lower().split()), DEFAULT_ZONE)


def _normalise_time_of_day(cond: dict[str, Any]) -> dict[str, Any]:
    """``HH:MM`` on the quarter hour, a known zone. Bars close on quarter hours at best."""
    match = re.fullmatch(r"\s*(\d{1,2})(?::?(\d{2}))?\s*", str(cond.get("time", "")))
    op = cond.get("op")
    if match is None or op not in {"at", "after", "before"}:
        raise _Reject(
            _Problem(
                Reason.VALUE_OUT_OF_RANGE, "A time of day needs a clock time like 14:00.", True
            )
        )
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    if hour > 23 or minute > 59:
        raise _Reject(_Problem(Reason.VALUE_OUT_OF_RANGE, "Clock times run 00:00 to 23:59.", True))
    out = {**cond, "type": "time_of_day", "tz": _zone(cond.get("tz"))}
    if minute % 15:
        near = round(minute / 15) * 15
        hour, near = (hour + 1, 0) if near == 60 else (hour, near)
        out["time"] = f"{hour % 24:02d}:{near:02d}"
        raise _Reject(
            _Problem(
                Reason.TIME_OR_SESSION_NOT_YET,
                "Times run on the quarter hour: :00, :15, :30 or :45.",
            ),
            out,
        )
    out["time"] = f"{hour:02d}:{minute:02d}"
    return out


def _normalise_weekday(cond: dict[str, Any]) -> dict[str, Any]:
    raw = cond.get("days")
    items = raw if isinstance(raw, list) else [raw]
    days: list[str] = []
    for item in items:
        word = str(item or "").strip().lower()
        if word in {"weekday", "weekdays"}:
            found = list(_DAYS[:5])
        elif word in {"weekend", "weekends"}:
            found = list(_DAYS[5:])
        elif word[:3] in _DAYS:
            found = [word[:3]]
        else:
            raise _Reject(
                _Problem(Reason.VALUE_OUT_OF_RANGE, "I didn't recognise one of the days.", True)
            )
        days += [d for d in found if d not in days]
    return {**cond, "type": "weekday", "days": days, "tz": _zone(cond.get("tz"))}


def clean_condition(
    raw: object, direction: str, limits: RulesLimits, lenient: bool
) -> tuple[dict[str, Any] | None, _Problem | None, bool]:
    """``(condition, problem, replaced)``.

    ``replaced`` is True when lenient mode swapped in a code-chosen condition, so
    every parameter of it is amber.
    """
    if not isinstance(raw, Mapping):
        return (
            None,
            _Problem(Reason.VALUE_OUT_OF_RANGE, "A condition was not readable.", True),
            False,
        )
    cond: dict[str, Any] = dict(raw)
    kind = _TYPE_ALIASES.get(str(cond.get("type", "")).lower(), str(cond.get("type", "")).lower())
    if kind in _TIME_TYPES:
        return None, _Problem(Reason.TIME_OR_SESSION_NOT_YET), False
    if kind in _NEWS_TYPES:
        return None, _Problem(Reason.NEWS_OR_VIEW), False
    if kind in _OUTSIDE_TYPES:
        return None, _Problem(Reason.NEEDS_FUTURE_OR_OUTSIDE_DATA), False
    branches = _branches()
    if kind not in branches:
        if lenient:
            return _nearest_indicator(kind, direction), None, True
        return None, _Problem(Reason.INDICATOR_NOT_SUPPORTED), False

    cond["type"] = kind
    try:
        if kind == "price_change":
            cond = _normalise_price_change(cond, limits)
        elif kind == "price_level":
            price = _dec(cond.get("price"))
            if price is None or price <= 0:
                return (
                    None,
                    _Problem(Reason.VALUE_OUT_OF_RANGE, "A price level must be above zero.", True),
                    False,
                )
            cond["price"] = pct_text(price)
        elif kind == "time_of_day":
            cond = _normalise_time_of_day(cond)
        elif kind == "weekday":
            cond = _normalise_weekday(cond)
    except _Reject as bad:
        if lenient and bad.nearest is not None:
            return bad.nearest, None, False
        return None, bad.problem, False

    validator = jsonschema.Draft202012Validator(
        {"$defs": _spec_schema()["$defs"], **branches[kind]}
    )
    for error in sorted(validator.iter_errors(cond), key=lambda e: [str(p) for p in e.path]):
        param = str(error.path[0]) if error.path else ""
        text = _RANGE_TEXT.get((kind, param), "That value is outside what a rule can use.")
        return None, _Problem(Reason.VALUE_OUT_OF_RANGE, text, True), False
    return cond, None, False


def _condition_amber(cond: Mapping[str, Any], words: Words, prefix: str, i: int) -> set[str]:
    """Which parameters of one condition he did not say."""
    out: set[str] = set()
    kind = cond["type"]
    for param in _PARAMS.get(kind, ()):
        if kind in {"time_of_day", "weekday"}:
            break  # their parameters are checked below, against his words
        value = cond[param]
        if param == "window_hours":
            stated = words.has_window(int(value))
        else:
            number = _dec(value)
            stated = number is not None and words.has_number(number)
        if not stated:
            out.add(f"{prefix}.{i}.{param}")
    if kind == "ma" and cond.get("kind") == "ema" and not words.mentions("ema", "exponential"):
        out.add(f"{prefix}.{i}.kind")
    if kind == "time_of_day":
        if not words.clock_stated(str(cond["time"])):
            out.add(f"{prefix}.{i}.time")
        if not words.zone_stated(str(cond["tz"])):
            out.add(f"{prefix}.{i}.tz")
    if kind == "weekday":
        if not words.days_named(list(cond["days"])):
            out.add(f"{prefix}.{i}.days")
        if not words.zone_stated(str(cond["tz"])):
            out.add(f"{prefix}.{i}.tz")
    return out


_LENIENT_DROPS: Final = frozenset(
    {Reason.TIME_OR_SESSION_NOT_YET, Reason.NEWS_OR_VIEW, Reason.NEEDS_FUTURE_OR_OUTSIDE_DATA}
)


def _clean_list(
    raw: object,
    direction: str,
    limits: RulesLimits,
    lenient: bool,
    prefix: str,
    words: Words,
) -> tuple[list[dict[str, Any]], set[str], list[_Problem]]:
    items: list[object] = list(raw) if isinstance(raw, list) else []
    problems: list[_Problem] = []
    if len(items) > limits.max_conditions:
        if not lenient:
            problems.append(_Problem(Reason.TOO_MANY_CONDITIONS))
        items = items[: limits.max_conditions]
    conds: list[dict[str, Any]] = []
    replaced: set[int] = set()
    for item in items:
        cond, problem, was_replaced = clean_condition(item, direction, limits, lenient)
        if problem is not None:
            if not (lenient and problem.reason in _LENIENT_DROPS):
                problems.append(problem)  # lenient drops the part from the nearest rule
            continue
        if cond is not None:
            if was_replaced:
                replaced.add(len(conds))
            conds.append(cond)
    amber: set[str] = set()
    for i, cond in enumerate(conds):
        if i in replaced:
            amber |= {f"{prefix}.{i}.{p}" for p in _PARAMS[cond["type"]]}
        else:
            amber |= _condition_amber(cond, words, prefix, i)
    return conds, amber, problems


# --------------------------------------------------------------------------- cases


def _label(raw_label: object, direction: str, entry: Sequence[Mapping[str, Any]]) -> str:
    """His case's one-line name. Model text, so it is bounded and never a link."""
    text = " ".join(str(raw_label or "").split())
    if text and len(text) <= 120 and "http" not in text.lower():
        return text
    verb = "Buy" if direction == "long" else "Sell"
    return f"{verb} when {condition_words(entry[0])}"[:120] if entry else verb


def _assumed(raw: Mapping[str, Any]) -> set[str]:
    out = raw.get("assumed")
    return {str(x) for x in out} if isinstance(out, list) else set()


def _risk(
    raw: Mapping[str, Any], ctx: _Ctx, assumed: set[str]
) -> tuple[int, bool, bool, _Problem | None]:
    """``(paise, amber, clamped, problem)``. Never above 2% of the budget (K1)."""
    limits, words = ctx.limits, ctx.words
    cap = ctx.budget_paise * limits.max_risk_share_bps // 10_000
    rupees = _dec(raw.get("risk_rupees"))
    share = _dec(raw.get("risk_pct_budget"))
    paise: int | None = None
    amber = False
    if rupees is not None and rupees > 0 and words.has_number(rupees) and "risk" not in assumed:
        paise = int(rupees) * 100
    elif share is not None and share > 0 and words.has_number(share) and "risk" not in assumed:
        paise = int(share * ctx.budget_paise / 100)
    elif rupees is not None and rupees > 0 and words.mentions("risk", "lose", "loss"):
        paise, amber = int(rupees) * 100, True
    if paise is None:
        paise, amber = min(limits.default_risk_paise, cap), True
    clamped = False
    if paise > cap:
        paise, amber, clamped = cap, True, True
    if paise < limits.min_risk_paise:
        return (
            limits.min_risk_paise,
            True,
            False,
            _Problem(Reason.VALUE_OUT_OF_RANGE, "Risk starts at ₹50 a trade.", True),
        )
    return paise, amber, clamped, None


def _stop(
    raw: Mapping[str, Any], instrument: str, ctx: _Ctx, assumed: set[str], lenient: bool
) -> tuple[Decimal, bool, _Problem | None]:
    """``(stop, amber, problem)``. Stated only if his words talk about a stop."""
    limits, words = ctx.limits, ctx.words
    given = _dec(raw.get("stop_pct"))
    if given is not None and words.stop_talk and "stop" not in assumed and words.has_number(given):
        stop = abs(given)
        if limits.stop_min_pct <= stop <= limits.stop_max_pct:
            return stop, False, None
        if lenient:
            return min(max(stop, limits.stop_min_pct), limits.stop_max_pct), True, None
        return stop, False, _Problem(Reason.VALUE_OUT_OF_RANGE, "Stops go up to 20% away.", True)
    return default_stop_pct(instrument, ctx.hints, limits), True, None


def _build_case(
    raw: Mapping[str, Any], instrument: str, ctx: _Ctx, lenient: bool
) -> tuple[DraftCase | None, list[_Problem]]:
    """One case. Strict mode reports problems; lenient mode repairs them (for a nearest rule)."""
    limits, words = ctx.limits, ctx.words
    problems: list[_Problem] = []
    direction = str(raw.get("direction") or "")
    if direction not in {"long", "short"}:
        return None, [_Problem(Reason.VALUE_OUT_OF_RANGE, "direction", False)]

    entry, amber, entry_problems = _clean_list(
        raw.get("entry"), direction, limits, lenient, "entry", words
    )
    signal, exit_amber, exit_problems = _clean_list(
        raw.get("signal_exit") or [], direction, limits, lenient, "signal_exit", words
    )
    problems += entry_problems + exit_problems
    amber |= exit_amber
    if not entry:
        return None, problems or [
            _Problem(Reason.VALUE_OUT_OF_RANGE, "A rule needs at least one entry condition.", True)
        ]

    assumed = _assumed(raw)
    amber |= {p for p in assumed if _path_exists(p, entry, signal)}

    stop, stop_amber, stop_problem = _stop(raw, instrument, ctx, assumed, lenient)
    if stop_amber:
        amber.add("stop")
    if stop_problem:
        problems.append(stop_problem)

    target: Decimal | None = None
    target_raw = _dec(raw.get("target_pct"))
    if target_raw is not None:
        value = abs(target_raw)
        if words.has_number(value) and "target" not in assumed:
            target = value
        elif words.target_talk:
            target = value
            amber.add("target")
        if target is not None and not limits.target_min_pct <= target <= limits.target_max_pct:
            if lenient:
                target = min(max(target, limits.target_min_pct), limits.target_max_pct)
            else:
                problems.append(
                    _Problem(Reason.VALUE_OUT_OF_RANGE, "Targets go up to 100% away.", True)
                )

    time_days: int | None = None
    days_raw = raw.get("time_exit_days")
    if isinstance(days_raw, int) and not isinstance(days_raw, bool):
        if days_raw < 1:
            problems.append(_Problem(Reason.WINDOW_TOO_SHORT))
            if lenient:
                time_days = 1
                amber.add("time_exit")
        elif days_raw > 30:
            if lenient:
                time_days = 30
                amber.add("time_exit")
            else:
                problems.append(
                    _Problem(Reason.VALUE_OUT_OF_RANGE, "Holds go up to 30 days.", True)
                )
        elif words.has_days(days_raw) and "time_exit" not in assumed:
            time_days = days_raw
        elif "time_exit" in assumed and words.mentions(
            "hold", "after", "sell", "exit", "leave", "close"
        ):
            time_days = days_raw
            amber.add("time_exit")

    time_hours: int | None = None
    hours_raw = raw.get("time_exit_hours")
    if time_days is None and isinstance(hours_raw, int) and not isinstance(hours_raw, bool):
        if hours_raw < 1:
            problems.append(_Problem(Reason.WINDOW_TOO_SHORT))
        elif hours_raw > 720:
            problems.append(_Problem(Reason.VALUE_OUT_OF_RANGE, "Holds go up to 30 days.", True))
        else:
            said = words.has_window(hours_raw) and "time_exit" not in assumed
            inferred = "time_exit" in assumed and words.mentions(
                "hold", "after", "sell", "exit", "leave", "close"
            )
            if said or inferred:
                whole_days = hours_raw % 24 == 0
                if whole_days:
                    time_days = hours_raw // 24  # a whole number of days stays a daily rule
                else:
                    time_hours = hours_raw
                if not said:
                    amber.add("time_exit")
        if lenient and hours_raw is not None and time_days is None and time_hours is None:
            time_hours = min(max(hours_raw, 1), 720)
            amber.add("time_exit")

    # Default target: only when he gave no exit at all (spec 08).
    if target is None and time_days is None and time_hours is None and not signal:
        target = min(stop * limits.default_target_multiple, limits.target_max_pct)
        amber.add("target")

    risk, risk_amber, clamped, risk_problem = _risk(raw, ctx, assumed)
    if risk_amber:
        amber.add("risk")
    if risk_problem is not None:
        problems.append(risk_problem)

    case = DraftCase(
        id="case_0",
        label=_label(raw.get("label"), direction, entry),
        direction=direction,
        entry=tuple(entry),
        stop_pct=stop,
        risk_paise=risk,
        target_pct=target,
        time_exit_days=time_days,
        time_exit_hours=time_hours,
        signal_exit=tuple(signal),
        amber=frozenset(amber),
        risk_clamped=clamped,
    )
    try:
        frame = case_timeframe(case)
    except SpecError:
        problems.append(
            _Problem(Reason.TIME_OR_SESSION_NOT_YET, "I can't read those times together.")
        )
        return (case if lenient else None), ([] if lenient else problems)
    if frame != "1d":
        # On hourly or 15-minute bars an average or RSI counts bars, not days: make him see it.
        counted = {
            f"{prefix}.{i}.period"
            for prefix, group in (("entry", entry), ("signal_exit", signal))
            for i, c in enumerate(group)
            if c["type"] in {"ma", "rsi"}
        }
        case = replace(case, amber=case.amber | counted)
    if lenient:
        return case, []
    return (case if not problems else None), problems


def _path_exists(
    path: str, entry: Sequence[Mapping[str, Any]], signal: Sequence[Mapping[str, Any]]
) -> bool:
    parts = path.split(".")
    if len(parts) != 3 or not parts[1].isdigit() or parts[0] not in {"entry", "signal_exit"}:
        return False
    group = entry if parts[0] == "entry" else signal
    i = int(parts[1])
    return i < len(group) and (parts[2] in group[i] or parts[2] == "kind")


# --------------------------------------------------------------------------- the whole reply


def _quote_in(quote: str, text: str) -> str:
    """His own words only: a quote the model invented is dropped."""
    q = " ".join(quote.split())
    return q if q and q.lower() in " ".join(text.split()).lower() else ""


def _first_instrument(reply: Mapping[str, Any]) -> str | None:
    for c in reply.get("cases") or []:
        if isinstance(c, Mapping) and (inst := resolve_instrument(c.get("instrument"))):
            return inst
    return None


def _lenient_nearest(raw: object, default_inst: str | None, ctx: _Ctx) -> DraftCase | None:
    """The model's nearest rule, repaired by code, or ``None`` if it cannot be."""
    if not isinstance(raw, Mapping):
        return None
    inst = resolve_instrument(raw.get("instrument")) or default_inst
    if inst is None:
        return None
    case, _ = _build_case(raw, inst, ctx, lenient=True)
    return case


def _value_text(case: DraftCase, path: str) -> str | None:
    group, idx, param = path.split(".")
    conds = case.entry if group == "entry" else case.signal_exit
    i = int(idx)
    if i >= len(conds) or param not in conds[i]:
        return None
    return str(conds[i][param])


def _apply_confirmed(case: DraftCase, previous: Draft | None) -> DraftCase:
    """A value he confirmed or typed stays confirmed across a re-read."""
    if previous is None or not previous.confirmed:
        return case
    done = previous.confirmed
    amber = set(case.amber)
    updates: dict[str, Any] = {}
    for key, attr, cast in (
        ("stop", "stop_pct", Decimal),
        ("target", "target_pct", Decimal),
        ("risk", "risk_paise", int),
        ("time_exit", "time_exit_hours" if case.time_exit_hours else "time_exit_days", int),
    ):
        stored = done.get((case.id, key))
        if key in amber and stored is not None:
            updates[attr] = cast(stored)
            amber.discard(key)
    for path in [p for p in amber if p.count(".") == 2]:
        stored = done.get((case.id, path))
        if stored is not None and stored == _value_text(case, path):
            amber.discard(path)
    return replace(
        case,
        amber=frozenset(amber),
        risk_clamped=case.risk_clamped and "risk" in amber,
        **updates,
    )


def _dedupe(items: Sequence[Unsupported]) -> list[Unsupported]:
    """One card per distinct ask. An entry with no quote merges into one of its reason."""
    out: list[Unsupported] = []
    for u in items:
        twin = next(
            (
                (i, o)
                for i, o in enumerate(out)
                if o.reason is u.reason
                and (o.quote == u.quote or not o.quote or not u.quote)
                and (o.detail == u.detail or not o.detail or not u.detail)
            ),
            None,
        )
        if twin is None:
            out.append(u)
            continue
        i, o = twin
        out[i] = replace(
            o,
            quote=o.quote or u.quote,
            detail=o.detail or u.detail,
            nearest=o.nearest or u.nearest,
        )
    return out


def assemble(
    reply: Mapping[str, Any],
    user_text: str,
    *,
    limits: RulesLimits | None = None,
    budget_paise: int = 2_500_000,
    stop_hints: Mapping[str, Decimal] | None = None,
    previous: Draft | None = None,
    final: bool = True,
) -> Assembly:
    """Turn a schema-valid proposal into a draft, or into fixes to ask the model for.

    ``final`` is False on the first attempt: fixable range errors are returned as
    fixes (sentences written here) instead of becoming cards.
    """
    limits = limits or RulesLimits()
    ctx = _Ctx(Words(user_text), limits, budget_paise, stop_hints)
    unsupported: list[Unsupported] = []
    fixes: list[str] = []

    default_inst = _first_instrument(reply)
    for item in reply.get("unsupported") or []:
        reason = Reason(item["reason"])
        unsupported.append(
            Unsupported(
                reason=reason,
                quote=_quote_in(str(item.get("quote", "")), user_text),
                nearest=_lenient_nearest(item.get("nearest"), default_inst, ctx),
                needs_ack=reason
                not in {Reason.TIP_REQUEST, Reason.OFF_TOPIC, Reason.LINK_OR_IMAGE},
            )
        )

    refuses_stop = bool(_NO_STOP.search(user_text))
    raw_cases = [c for c in reply.get("cases") or [] if isinstance(c, Mapping)]
    if len(raw_cases) > limits.max_cases:
        raw_cases = raw_cases[: limits.max_cases]
        unsupported.append(Unsupported(Reason.TOO_MANY_CASES))

    built: list[DraftCase] = []
    instruments: list[str] = []
    question: str | None = reply.get("question")
    for n, raw in enumerate(raw_cases, start=1):
        name = raw.get("instrument")
        inst = resolve_instrument(name) if name else default_inst
        if inst is None:
            if name:
                near = NEAREST_INSTRUMENT.get(" ".join(str(name).lower().split()))
                nearest = (
                    _build_case({**raw, "instrument": near}, near, ctx, True)[0] if near else None
                )
                unsupported.append(
                    Unsupported(
                        Reason.INSTRUMENT_NOT_AVAILABLE,
                        quote=_quote_in(str(name), user_text),
                        nearest=nearest,
                    )
                )
            else:
                question = question or "instrument"
            continue
        case, problems = _build_case(raw, inst, ctx, lenient=False)
        if any(p.detail == "direction" for p in problems):
            question = question or "direction"
            continue
        if refuses_stop or problems:
            fixable = [p for p in problems if p.fixable and p.detail]
            if fixable and not final and not refuses_stop:
                fixes += [f"Case {n}: {p.detail}" for p in fixable]
                continue
            nearest = _build_case(raw, inst, ctx, lenient=True)[0]
            reasons: list[Reason] = [Reason.NO_STOP_POSSIBLE] if refuses_stop else []
            if refuses_stop:
                unsupported.append(Unsupported(Reason.NO_STOP_POSSIBLE, nearest=nearest))
            for p in problems:
                if p.reason not in reasons:
                    reasons.append(p.reason)
                    unsupported.append(Unsupported(p.reason, detail=p.detail, nearest=nearest))
            continue
        assert case is not None
        built.append(case)
        instruments.append(inst)

    if fixes:
        return Assembly(None, fixes)

    if built:  # one strategy reads one kind of bar: daily, or intraday
        daily = [case_timeframe(c) == "1d" for c in built]
        if not all(d == daily[0] for d in daily):
            keep_idx = [n for n, d in enumerate(daily) if d == daily[0]]
            unsupported.append(
                Unsupported(
                    Reason.TIME_OR_SESSION_NOT_YET,
                    detail=(
                        "A strategy reads either daily prices or intraday prices, not both. "
                        "Make the other one a second strategy."
                    ),
                )
            )
            built = [built[n] for n in keep_idx]
            instruments = [instruments[n] for n in keep_idx]

    if len(set(instruments)) > 1:  # one strategy trades one instrument
        first = instruments[0]
        keep = [c for c, i in zip(built, instruments, strict=True) if i == first]
        unsupported.append(Unsupported(Reason.ONE_INSTRUMENT_ONLY))
        built, instruments = keep, [first] * len(keep)

    cases = tuple(
        _apply_confirmed(replace(c, id=f"case_{i}"), previous) for i, c in enumerate(built, start=1)
    )
    if not cases and not unsupported and question is None:
        question = "instrument"
    return Assembly(
        Draft(
            name=" ".join(str(reply.get("strategy_name") or "My rule").split())[:120] or "My rule",
            instrument=instruments[0] if instruments else None,
            cases=cases,
            unsupported=tuple(_dedupe(unsupported)),
            question=None if cases else question,
            budget_paise=budget_paise,
            confirmed=dict(previous.confirmed) if previous else {},
        ),
        [],
    )
