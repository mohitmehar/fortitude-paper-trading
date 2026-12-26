"""Rules in plain words, rendered by code from the validated spec (R4).

No model writes any of this. One line per rule, in the order the trader reads
them, and the same lines feed the version diff, so "what changed" is worded
exactly as the card is.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any


def _pct(text: str) -> str:
    value = Decimal(text).copy_abs().normalize()
    return f"{value:f}%"


def _window(hours: int) -> str:
    if hours % 24 == 0:
        days = hours // 24
        return "1 day" if days == 1 else f"{days} days"
    return f"{hours} hours"


_ZONE_NAMES = {"UTC": "UTC", "Asia/Kolkata": "India time", "America/New_York": "New York time"}
_DAY_NAMES = {
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
    "sat": "Saturday",
    "sun": "Sunday",
}
_SESSION_WORDS = {
    "opens": "the US market opens",
    "closes": "the US market closes",
    "is_open": "the US market is open",
    "is_shut": "the US market is shut",
}


def _average_name(kind: str, period: int, timeframe: str) -> str:
    word = "average" if kind == "sma" else "exponential average"
    if timeframe == "1h":
        return f"{period}-hour {word}"
    if timeframe == "15m":
        return f"{word} of the last {period} fifteen-minute bars"
    return f"{period}-day {word}"


def _day_list(days: list[str]) -> str:
    names = [_DAY_NAMES[d] for d in _ORDER if d in days]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


_ORDER = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def condition_words(cond: Mapping[str, Any], timeframe: str = "1d") -> str:
    """One condition in plain words. ``timeframe`` only changes what an average is called."""
    kind = cond["type"]
    if kind == "price_change":
        verb = "falls" if cond["op"] == "<=" else "rises"
        return f"price {verb} {_pct(cond['pct'])} or more in {_window(cond['window_hours'])}"
    if kind == "ma":
        name = _average_name(cond["kind"], cond["period"], timeframe)
        phrase = {
            "above": f"price is above the {name}",
            "below": f"price is below the {name}",
            "crosses_above": f"price crosses above the {name}",
            "crosses_below": f"price crosses below the {name}",
        }
        return phrase[cond["op"]]
    if kind == "rsi":
        phrase = {
            "<": "is below",
            ">": "is above",
            "crosses_above": "crosses above",
            "crosses_below": "crosses below",
        }
        return f"RSI({cond['period']}) {phrase[cond['op']]} {cond['level']}"
    if kind == "range_break":
        side = "high" if cond["op"] == "breaks_high" else "low"
        return f"price closes at a new {cond['days']}-day {side}"
    if kind == "price_level":
        direction = "above" if cond["op"] == "crosses_above" else "below"
        return f"price crosses {direction} {cond['price']}"
    if kind == "time_of_day":
        zone = _ZONE_NAMES[cond["tz"]]
        phrase = {
            "at": f"it is {cond['time']} {zone}",
            "after": f"it is {cond['time']} {zone} or later",
            "before": f"it is before {cond['time']} {zone}",
        }
        return phrase[cond["op"]]
    if kind == "weekday":
        return f"it is {_day_list(cond['days'])} ({_ZONE_NAMES[cond['tz']]})"
    if kind == "us_session":
        return _SESSION_WORDS[cond["state"]]
    raise ValueError(f"unknown condition {kind!r}")


def _all(conds: list[Mapping[str, Any]], timeframe: str = "1d") -> str:
    return " and ".join(condition_words(c, timeframe) for c in conds)


def case_lines(case: Mapping[str, Any], timeframe: str = "1d") -> dict[str, str]:
    """Keyed lines for one case: When, Then, Stop, Target, Leave after, Also leave when."""
    long = case["direction"] == "long"
    lines = {
        "when": "When " + _all(case["entry"]["all_of"], timeframe),
        "then": f"Then {'buy' if long else 'sell'}, sized from the rupees you are willing to lose",
        "stop": f"Stop {_pct(case['stop']['pct_from_entry'])} {'below' if long else 'above'} entry",
    }
    if "target" in case:
        lines["target"] = (
            f"Take profit {_pct(case['target']['pct_from_entry'])} "
            f"{'above' if long else 'below'} entry"
        )
    if "time_exit" in case:
        exit_ = case["time_exit"]
        if "after_hours" in exit_:
            hours = exit_["after_hours"]
            lines["time_exit"] = f"Leave after {hours} hour{'s' if hours != 1 else ''}"
        else:
            days = exit_["after_days"]
            lines["time_exit"] = f"Leave after {days} day{'s' if days != 1 else ''}"
    if "signal_exit" in case:
        lines["signal_exit"] = "Also leave when " + _all(case["signal_exit"]["all_of"], timeframe)
    return lines


def spec_lines(spec: Mapping[str, Any]) -> list[str]:
    """Every rule of the spec, one line each, with the case label as a lead-in."""
    out: list[str] = []
    for case in spec["cases"]:
        out.append(f"{case['label']}:")
        out.extend(f"  {line}" for line in case_lines(case, spec.get("timeframe", "1d")).values())
    return out


def history_span(days: int) -> str:
    """How long a backtest ran, in words: "6 years", "1 year", or "7 months" under a year."""
    if days >= 365:
        years = days // 365
        return f"{years} year" if years == 1 else f"{years} years"
    months = max(1, days // 30)
    return f"{months} month" if months == 1 else f"{months} months"
