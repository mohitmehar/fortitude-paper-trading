"""Load, validate and evaluate a strategy written in the rule vocabulary.

The same ``Evaluator`` is what the backtester walks and what the paper runner
must call (PRD test 8: signals match), so there is one place that says what
"price falls 2% in a day" means. Conditions are evaluated on **closed** bars;
a signal formed at a bar's close fills at the next bar's open.

Indicators come from ``fortitude_indicators``, the same package the charts are
checked against (D7).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo

import jsonschema

from fortitude_core.market_hours import MarketHolidays, market_status
from fortitude_indicators import ema, rsi, sma
from fortitude_worker.lab.models import HUNDRED, DailyBar

#: Minutes in one bar of each timeframe the vocabulary allows.
BAR_MINUTES: Final[Mapping[str, int]] = {"1d": 1440, "1h": 60, "15m": 15}
_WEEKDAYS: Final = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
#: Two dates, one each side of both daylight-saving changes, to read a zone's offsets.
_OFFSET_PROBES: Final = (
    datetime(2026, 1, 15, 12, tzinfo=UTC),
    datetime(2026, 7, 15, 12, tzinfo=UTC),
)
_SESSION_OPEN_NY: Final = time(9, 30)
_SESSION_CLOSE_NY: Final = (time(16, 0), time(13, 0))  # regular, and the half day

_SCHEMA_PATH = (
    Path(__file__).resolve().parents[4] / "packages" / "schemas" / "json" / "rules_spec.v1.json"
)


class SpecError(ValueError):
    """The spec is outside the vocabulary. Nothing runs."""


@cache
def _schema() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    return loaded


def _offsets_minutes(tz: str) -> set[int]:
    zone = ZoneInfo(tz)
    out: set[int] = set()
    for probe in _OFFSET_PROBES:
        offset = probe.astimezone(zone).utcoffset()
        assert offset is not None
        out.add(int(offset.total_seconds()) // 60)
    return out


def _on_bar_boundary(minute_of_day: int, tz: str, bar_minutes: int) -> bool:
    """Can a bar of ``bar_minutes`` close at this local clock time in every season?"""
    return all((minute_of_day - off) % bar_minutes == 0 for off in _offsets_minutes(tz))


def _check_condition(cond: Mapping[str, Any], timeframe: str) -> None:
    kind, bar = cond["type"], BAR_MINUTES[timeframe]
    intraday = timeframe != "1d"
    if kind == "price_change":
        if (cond["window_hours"] * 60) % bar:
            raise SpecError(
                "the daily engine reads price changes in whole days (24, 48, ...); "
                "use hourly or 15-minute bars for shorter windows"
                if not intraday
                else f"this window is not a whole number of {timeframe} bars"
            )
    elif kind in {"time_of_day", "us_session"} and not intraday:
        raise SpecError("a time of day or the US session needs hourly or 15-minute bars")
    elif kind == "time_of_day" and cond["op"] == "at":
        hh, mm = (int(x) for x in cond["time"].split(":"))
        if not _on_bar_boundary(hh * 60 + mm, cond["tz"], bar):
            raise SpecError(
                f"{timeframe} bars cannot close at {cond['time']} {cond['tz']}; "
                "use 15-minute bars or a time on the hour"
            )
    elif kind == "us_session" and cond["state"] in {"opens", "closes"}:
        clocks = (_SESSION_OPEN_NY,) if cond["state"] == "opens" else _SESSION_CLOSE_NY
        for clock in clocks:
            if not _on_bar_boundary(clock.hour * 60 + clock.minute, "America/New_York", bar):
                raise SpecError(
                    f"{timeframe} bars cannot close at the US "
                    f"{'open' if cond['state'] == 'opens' else 'close'}; use 15-minute bars"
                )


@cache
def _validator() -> jsonschema.Draft202012Validator:
    """Compiled once: validating a spec happens many times a second while a draft is assembled."""
    validator = jsonschema.Draft202012Validator(_schema())
    validator.check_schema(_schema())
    return validator


def validate_spec(spec: Mapping[str, Any]) -> None:
    """Schema-check a spec; also refuse what the chosen timeframe cannot honour."""
    error = jsonschema.exceptions.best_match(_validator().iter_errors(spec))
    if error is not None:
        raise SpecError(f"{'/'.join(str(p) for p in error.absolute_path)}: {error.message}")
    timeframe = str(spec["timeframe"])
    for case in spec["cases"]:
        groups = [case["entry"], *([case["signal_exit"]] if "signal_exit" in case else [])]
        for group in groups:
            for cond in group["all_of"]:
                _check_condition(cond, timeframe)
        if "time_exit" in case and "after_hours" in case["time_exit"] and timeframe == "1d":
            raise SpecError("holding for a number of hours needs hourly or 15-minute bars")
        for key in ("stop", "target"):
            if key in case and Decimal(case[key]["pct_from_entry"]) <= 0:
                raise SpecError(f"{key} distance must be above zero")
        if Decimal(case["stop"]["pct_from_entry"]) >= HUNDRED:
            raise SpecError("a stop of 100% or more is not a stop")


def coarsest_timeframe(spec: Mapping[str, Any]) -> str:
    """The coarsest bar (``1d``, then ``1h``, then ``15m``) this spec's rules can be read on.

    The spec's own ``timeframe`` is ignored: this is how code (never the model) picks
    it. Raises :class:`SpecError` if not even 15-minute bars can see the rules.
    """
    last: SpecError | None = None
    for timeframe in ("1d", "1h", "15m"):
        try:
            validate_spec({**spec, "timeframe": timeframe})
        except SpecError as error:
            last = error
            continue
        return timeframe
    assert last is not None
    raise last


def uses_session(spec: Mapping[str, Any]) -> bool:
    """Does any condition read the US session (so the exchange calendar matters)?"""
    return any(
        cond["type"] == "us_session"
        for case in spec["cases"]
        for group in (case["entry"], case.get("signal_exit", {"all_of": []}))
        for cond in group["all_of"]
    )


#: Markets new trades stop on when their exchange shuts (the gate's ``us_equity`` hours).
_SHUTS_WITH_THE_US_SESSION: Final = frozenset({"NASDAQ100", "SP500", "NVIDIA", "TESLA", "APPLE"})


def enters_only_when_shut(spec: Mapping[str, Any]) -> bool:
    """True when every entry comes while its market takes no new trades (ADR 0015).

    A US stock on daily bars decides at 00:00 UTC, hours after the close, and a
    case that waits for the close enters into a shut market. The risk engine
    refuses both every time, so such a run could only ever do nothing.
    """
    if spec.get("instrument") not in _SHUTS_WITH_THE_US_SESSION:
        return False
    if spec.get("timeframe", "1d") == "1d":
        return True
    return all(
        any(
            cond["type"] == "us_session" and cond["state"] in {"closes", "is_shut"}
            for cond in case["entry"]["all_of"]
        )
        for case in spec["cases"]
    )


def spec_hash(spec: Mapping[str, Any]) -> str:
    import hashlib

    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    label: str
    direction: Literal["long", "short"]
    entry: tuple[Mapping[str, Any], ...]
    signal_exit: tuple[Mapping[str, Any], ...]
    stop_pct: Decimal
    target_pct: Decimal | None
    time_exit_days: int | None
    time_exit_hours: int | None = None


class Evaluator:
    """Conditions over a fixed list of closed bars (daily, hourly or 15-minute).

    A condition is true "at bar ``i``" when it holds at the close of that bar. Clock
    conditions read that closing instant (``ends[i]``), which is also the moment the
    next bar opens and the fill happens.

    ``holidays`` is the exchange calendar the US-session conditions use. Without
    it every Monday-to-Friday is a trading day, which the caller should say out
    loud (the backtest adds a warning).
    """

    def __init__(
        self,
        spec: Mapping[str, Any],
        bars: Sequence[DailyBar],
        holidays: MarketHolidays | None = None,
    ) -> None:
        validate_spec(spec)
        self.spec = spec
        self.bars = bars
        self.timeframe = str(spec["timeframe"])
        self.bar_minutes = BAR_MINUTES[self.timeframe]
        self.bar_delta = timedelta(minutes=self.bar_minutes)
        self.intraday = self.timeframe != "1d"
        self.holidays = holidays or MarketHolidays()
        self.ends = [b.ts + self.bar_delta for b in bars]
        self._open_cache: dict[datetime, bool] = {}
        self.cases: tuple[Case, ...] = tuple(
            Case(
                id=c["id"],
                label=c["label"],
                direction=c["direction"],
                entry=tuple(c["entry"]["all_of"]),
                signal_exit=tuple(c["signal_exit"]["all_of"]) if "signal_exit" in c else (),
                stop_pct=Decimal(c["stop"]["pct_from_entry"]),
                target_pct=Decimal(c["target"]["pct_from_entry"]) if "target" in c else None,
                time_exit_days=c.get("time_exit", {}).get("after_days"),
                time_exit_hours=c.get("time_exit", {}).get("after_hours"),
            )
            for c in spec["cases"]
        )
        self._closes = [b.close for b in bars]
        self._cache: dict[tuple[str, int], list[Decimal | None]] = {}

    def _ma(self, kind: str, period: int) -> list[Decimal | None]:
        key = (kind, period)
        if key not in self._cache:
            self._cache[key] = (sma if kind == "sma" else ema)(self._closes, period)
        return self._cache[key]

    def _rsi(self, period: int) -> list[Decimal | None]:
        key = ("rsi", period)
        if key not in self._cache:
            self._cache[key] = rsi(self._closes, period)
        return self._cache[key]

    def condition(self, cond: Mapping[str, Any], i: int) -> bool:
        """Is this condition true on the close of bar ``i``? Unknown history is false."""
        kind = cond["type"]
        bars = self.bars
        if kind == "price_change":
            back = cond["window_hours"] * 60 // self.bar_minutes
            if i < back or self._gap(i, back, timedelta(hours=cond["window_hours"])):
                return False
            change = (bars[i].close / bars[i - back].close - 1) * HUNDRED
            threshold = Decimal(cond["pct"])
            return bool(change <= threshold if cond["op"] == "<=" else change >= threshold)
        if kind == "ma":
            line = self._ma(cond["kind"], cond["period"])
            return _compare_series(cond["op"], self._closes, line, i)
        if kind == "rsi":
            line = self._rsi(cond["period"])
            level: list[Decimal | None] = [Decimal(cond["level"])] * len(bars)
            op = {"<": "below", ">": "above"}.get(cond["op"], cond["op"])
            return _compare_series(op, line, level, i)
        if kind == "range_break":
            days = cond["days"]
            back = days * 1440 // self.bar_minutes
            if i < back or self._gap(i, back, timedelta(days=days)):
                return False
            if cond["op"] == "breaks_high":
                return bars[i].close > max(b.high for b in bars[i - back : i])
            return bars[i].close < min(b.low for b in bars[i - back : i])
        if kind == "price_level":
            level_price = Decimal(cond["price"])
            if i < 1:
                return False
            if cond["op"] == "crosses_above":
                return bars[i].close > level_price >= bars[i - 1].close
            return bars[i].close < level_price <= bars[i - 1].close
        if kind == "time_of_day":
            local = self.ends[i].astimezone(ZoneInfo(cond["tz"]))
            hh, mm = (int(x) for x in cond["time"].split(":"))
            now, target = local.time().replace(tzinfo=None), time(hh, mm)
            if cond["op"] == "at":
                return now == target
            return now >= target if cond["op"] == "after" else now < target
        if kind == "weekday":
            local = self.ends[i].astimezone(ZoneInfo(cond["tz"]))
            return _WEEKDAYS[local.weekday()] in cond["days"]
        if kind == "us_session":
            now_open = self._us_open(self.ends[i])
            state = cond["state"]
            if state == "is_open":
                return now_open
            if state == "is_shut":
                return not now_open
            was_open = self._us_open(self.ends[i] - timedelta(seconds=1))
            return (now_open and not was_open) if state == "opens" else (was_open and not now_open)
        raise SpecError(f"unknown condition {kind!r}")

    def _gap(self, i: int, back: int, span: timedelta) -> bool:
        """Intraday only: the bars ``back`` apart must really be ``span`` apart (no hole)."""
        return self.intraday and self.bars[i].ts - self.bars[i - back].ts != span

    def _us_open(self, instant: datetime) -> bool:
        """Is the US cash session open at ``instant``? The one definition: ``market_hours``."""
        if instant not in self._open_cache:
            self._open_cache[instant] = market_status("us_equity", instant, self.holidays).open
        return self._open_cache[instant]

    def all_of(self, conds: Sequence[Mapping[str, Any]], i: int) -> bool:
        return bool(conds) and all(self.condition(c, i) for c in conds)


def _compare_series(
    op: str,
    left: Sequence[Decimal | None],
    right: Sequence[Decimal | None],
    i: int,
) -> bool:
    """``left`` against ``right`` at bar ``i``: close vs average, or RSI vs a level."""
    left_now, right_now = left[i], right[i]
    if left_now is None or right_now is None:
        return False
    if op == "above":
        return left_now > right_now
    if op == "below":
        return left_now < right_now
    left_prev, right_prev = (left[i - 1], right[i - 1]) if i > 0 else (None, None)
    if left_prev is None or right_prev is None:
        return False
    if op == "crosses_above":
        return left_now > right_now and left_prev <= right_prev
    if op == "crosses_below":
        return left_now < right_now and left_prev >= right_prev
    raise SpecError(f"unknown comparison {op!r}")
