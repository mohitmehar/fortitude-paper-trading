"""Strategy spec validation.

Three layers, because they fail for different reasons and the trader needs to be
told different things:

1. **Shape** - does it match the JSON Schema? Produced by a bug in the assistant.
2. **Meaning** - is it runnable? A spec can be perfectly shaped and still
   nonsense: a stop placed beyond the liquidation price, VWAP on a daily bar,
   risk-based sizing with nothing to measure risk against.
3. **Warnings** - runnable, but the trader should see it before pressing go.
   Ignoring funding is the big one.

The read-back card *is* the strategy, so anything this module rejects must be
something we can explain on that card in plain words.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError, best_match

#   .../spec/validation.py -> spec -> fortitude_engine -> src -> engine -> services -> repo root
SCHEMA_PATH = (
    Path(__file__).resolve().parents[4] / "packages" / "schemas" / "json" / "strategy_spec.v1.json"
)

#: VWAP anchors to the UTC day, so on a bar this long it merely restates the bar.
VWAP_MEANINGLESS_TIMEFRAMES = frozenset({"12h", "1d"})

#: Above this, liquidation sits within about 5% of entry. Not wrong, but the
#: trader should have said it out loud.
HIGH_LEVERAGE = 20


@dataclass(frozen=True)
class SpecProblem:
    """One reason a spec was rejected, in words the card can show."""

    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}" if self.path else self.message


@dataclass
class ValidationResult:
    problems: list[SpecProblem] = field(default_factory=list)
    warnings: list[SpecProblem] = field(default_factory=list)
    unconfirmed_assumptions: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        """Shape and meaning are both sound. Says nothing about assumptions."""
        return not self.problems

    @property
    def is_runnable(self) -> bool:
        """Valid AND every assumption confirmed. Required before any run."""
        return self.is_valid and not self.unconfirmed_assumptions


@lru_cache(maxsize=1)
def load_schema() -> dict[str, Any]:
    """The strategy spec JSON Schema. Cached - it never changes at runtime."""
    if not SCHEMA_PATH.exists():  # pragma: no cover - a packaging mistake
        raise FileNotFoundError(
            f"Strategy spec schema not found at {SCHEMA_PATH}. "
            "It lives in packages/schemas/json so TypeScript and Python share one definition."
        )
    with SCHEMA_PATH.open(encoding="utf-8") as handle:
        schema: dict[str, Any] = json.load(handle)
    return schema


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def _format_path(parts: Any) -> str:
    """Turn a jsonschema deque into entry.all[1].right."""
    out = ""
    for part in parts:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def _most_specific(error: ValidationError) -> ValidationError:
    """Descend through nested oneOf/anyOf failures to the real cause.

    Nearly everything in this schema is a oneOf, so a bad operator deep inside a
    rule surfaces at the top as "is not valid under any of the given schemas",
    pointing at `entry`. The read-back card has to highlight the exact line, so
    we follow the branch that got furthest and report that instead.
    """
    current = error
    while current.context:
        # Pick the branch that validated furthest before failing: its error sits
        # deepest in the document. `best_match`'s own heuristic is no good here,
        # because it happily picks the `any` branch of a group written with
        # `all`, and then reports "'all' was unexpected" at the group itself.
        deepest = max(len(e.absolute_path) for e in current.context)
        candidates = [e for e in current.context if len(e.absolute_path) == deepest]
        deeper = candidates[0] if len(candidates) == 1 else best_match(candidates)
        if deeper is None:
            break
        current = deeper
    return current


def _check_shape(spec: Any) -> list[SpecProblem]:
    problems: list[SpecProblem] = []
    seen: set[tuple[str, str]] = set()

    for error in sorted(_validator().iter_errors(spec), key=lambda e: list(e.absolute_path)):
        cause = _most_specific(error)
        key = (_format_path(cause.absolute_path), cause.message)
        if key in seen:
            continue
        seen.add(key)
        problems.append(SpecProblem(path=key[0], message=key[1]))

    return problems


def _walk(node: Any, predicate: Any) -> list[dict[str, Any]]:
    """Every dict anywhere in the spec for which `predicate` holds."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if predicate(node):
            found.append(node)
        for value in node.values():
            found.extend(_walk(value, predicate))
    elif isinstance(node, list):
        for item in node:
            found.extend(_walk(item, predicate))
    return found


def _exit_conditions(spec: dict[str, Any]) -> list[dict[str, Any]]:
    conditions = (spec.get("exit") or {}).get("any") or []
    return [c for c in conditions if isinstance(c, dict)]


def _stop_loss_pct(spec: dict[str, Any]) -> float | None:
    for condition in _exit_conditions(spec):
        value = condition.get("stop_loss_pct")
        if isinstance(value, int | float):
            return float(value)
    return None


def _has_any_stop(spec: dict[str, Any]) -> bool:
    keys = {"stop_loss_pct", "stop_loss_atr", "trailing_stop_pct"}
    return any(keys & condition.keys() for condition in _exit_conditions(spec))


def _check_meaning(spec: dict[str, Any]) -> list[SpecProblem]:
    """Rules the schema cannot express, because they span fields."""
    problems: list[SpecProblem] = []

    timeframe = spec.get("timeframe")
    position = spec.get("position") or {}
    leverage = position.get("leverage")

    # VWAP resets each UTC day. On a 12h or daily bar it is close to the bar's
    # own average price - a number that looks meaningful and is not.
    uses_vwap = bool(_walk(spec, lambda n: n.get("indicator") == "vwap"))
    if timeframe in VWAP_MEANINGLESS_TIMEFRAMES and uses_vwap:
        problems.append(
            SpecProblem(
                path="timeframe",
                message=(
                    f"VWAP resets every UTC day, so it says almost nothing on a "
                    f"{timeframe} bar. Use a shorter timeframe, or a moving average."
                ),
            )
        )

    # Cross margin shares collateral across positions. The engine models each
    # position in isolation, so a cross-margin backtest would liquidate at the
    # wrong price - and usually later than reality, which flatters the result.
    if position.get("margin_mode") == "cross":
        problems.append(
            SpecProblem(
                path="position.margin_mode",
                message=(
                    "Cross margin is not modelled yet, and a backtest that gets "
                    "liquidation wrong is worse than no backtest. Use isolated margin."
                ),
            )
        )

    # Risk-based sizing is derived from the distance to the stop. With no stop,
    # there is no distance, and the position size is undefined.
    if (spec.get("sizing") or {}).get("type") == "risk_per_trade" and not _has_any_stop(spec):
        problems.append(
            SpecProblem(
                path="sizing",
                message=(
                    "Risk-per-trade sizing needs a stop to measure risk against. "
                    "Add a stop loss, or size by margin instead."
                ),
            )
        )

    # The one that catches people out: at L times leverage, liquidation sits
    # roughly 1/L below entry. A stop wider than that can never fire, because
    # the position is closed by the venue first. The spec then describes a
    # strategy the trader does not have.
    stop_pct = _stop_loss_pct(spec)
    if isinstance(leverage, int | float) and leverage > 0 and stop_pct is not None:
        liquidation_distance_pct = 100.0 / leverage
        if stop_pct >= liquidation_distance_pct:
            problems.append(
                SpecProblem(
                    path="exit",
                    message=(
                        f"A {stop_pct:g}% stop sits past liquidation at {leverage:g}x, which "
                        f"is about {liquidation_distance_pct:.1f}% from entry. The stop could "
                        f"never fire. Use a tighter stop or less leverage."
                    ),
                )
            )

    # An exit that reacts to funding needs funding to be modelled.
    funding = (spec.get("costs") or {}).get("funding")
    wants_funding_exit = any("funding_exceeds_bps" in c for c in _exit_conditions(spec))
    if wants_funding_exit and funding == "ignore":
        problems.append(
            SpecProblem(
                path="costs.funding",
                message=(
                    "This strategy exits when funding gets expensive, but funding is set "
                    "to be ignored. The exit could never fire."
                ),
            )
        )

    # A crossing needs two different series. A value cannot cross itself.
    for comparison in _walk(spec, lambda n: {"left", "op", "right"} <= n.keys()):
        is_crossing = comparison.get("op") in {"crosses_above", "crosses_below"}
        if is_crossing and comparison.get("left") == comparison.get("right"):
            problems.append(
                SpecProblem(
                    path="entry",
                    message="A value cannot cross itself; the two sides are identical.",
                )
            )

    return problems


def _check_warnings(spec: dict[str, Any]) -> list[SpecProblem]:
    """Runnable, but the trader should see these before pressing go."""
    warnings: list[SpecProblem] = []

    funding = (spec.get("costs") or {}).get("funding")
    if funding == "ignore":
        warnings.append(
            SpecProblem(
                path="costs.funding",
                message=(
                    "Funding is not being charged. On a perp this is usually the largest "
                    "cost of holding a position, so these results will look better than "
                    "the strategy really is."
                ),
            )
        )
    elif isinstance(funding, dict) and "fixed_rate_per_interval" in funding:
        warnings.append(
            SpecProblem(
                path="costs.funding",
                message=(
                    "Funding is fixed at one rate rather than the rates actually paid. "
                    "Useful for a what-if, not for deciding whether this works."
                ),
            )
        )

    leverage = (spec.get("position") or {}).get("leverage")
    if isinstance(leverage, int | float) and leverage > HIGH_LEVERAGE:
        warnings.append(
            SpecProblem(
                path="position.leverage",
                message=(
                    f"At {leverage:g}x, liquidation is roughly {100.0 / leverage:.1f}% from "
                    f"entry. An ordinary move against the position closes it."
                ),
            )
        )

    if not _has_any_stop(spec):
        warnings.append(
            SpecProblem(
                path="exit",
                message=(
                    "There is no stop, so the only thing closing a losing position is liquidation."
                ),
            )
        )

    return warnings


def validate_spec(spec: Any) -> ValidationResult:
    """Check a strategy spec. Never raises for bad input - it reports."""
    result = ValidationResult()

    shape_problems = _check_shape(spec)
    result.problems.extend(shape_problems)

    # Only inspect meaning once the shape holds; otherwise we would be reading
    # fields that may not be the type we expect.
    if not shape_problems and isinstance(spec, dict):
        result.problems.extend(_check_meaning(spec))
        result.warnings.extend(_check_warnings(spec))
        result.unconfirmed_assumptions = [
            a.get("text", "(no description)")
            for a in spec.get("assumptions", [])
            if isinstance(a, dict) and not a.get("confirmed", False)
        ]

    return result


class SpecNotRunnable(ValueError):
    """Raised when a spec may not be executed. The message is shown to the trader."""


def assert_runnable(spec: Any) -> None:
    """Gate before any backtest or paper run.

    "A spec with any unconfirmed assumption can't be run." This is the only
    place that rule is enforced, so both engines inherit it.

    Warnings deliberately do not block: ignoring funding is a choice the trader
    is allowed to make, as long as the results card says so.
    """
    result = validate_spec(spec)

    if result.problems:
        details = "; ".join(str(p) for p in result.problems)
        raise SpecNotRunnable(f"Strategy spec is not valid: {details}")

    if result.unconfirmed_assumptions:
        details = "; ".join(result.unconfirmed_assumptions)
        raise SpecNotRunnable(f"Confirm these assumptions before running: {details}")
