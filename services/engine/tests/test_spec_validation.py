"""Strategy spec validation.

The read-back card is the strategy, so these tests guard the contract between
what the assistant produces, what the trader confirms and what the engines run.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from fortitude_engine.spec import SpecNotRunnable, assert_runnable, load_schema, validate_spec

# One shared example, also used by the TypeScript tests in packages/schemas/ts.
#   tests -> engine -> services -> repo root
EXAMPLES = Path(__file__).resolve().parents[3] / "packages" / "schemas" / "examples"


@pytest.fixture
def spec() -> dict[str, Any]:
    """The worked example: a BTC perp breakout on Delta."""
    with (EXAMPLES / "strategy_spec.v1.valid.json").open(encoding="utf-8") as handle:
        loaded: dict[str, Any] = json.load(handle)
    return loaded


@pytest.fixture
def runnable(spec: dict[str, Any]) -> dict[str, Any]:
    """The same spec with its assumptions accepted by the trader."""
    confirmed = copy.deepcopy(spec)
    for assumption in confirmed["assumptions"]:
        assumption["confirmed"] = True
    return confirmed


class TestTheWorkedExample:
    def test_it_is_valid(self, spec: dict[str, Any]) -> None:
        result = validate_spec(spec)
        assert result.is_valid, [str(p) for p in result.problems]

    def test_it_is_not_runnable_while_assumptions_are_unconfirmed(
        self, spec: dict[str, Any]
    ) -> None:
        result = validate_spec(spec)
        assert result.is_valid
        assert not result.is_runnable
        assert len(result.unconfirmed_assumptions) == 2

    def test_confirming_makes_it_runnable(self, runnable: dict[str, Any]) -> None:
        assert validate_spec(runnable).is_runnable

    def test_a_sensible_spec_raises_no_warnings(self, runnable: dict[str, Any]) -> None:
        """It charges real funding and carries a stop, so there is nothing to flag."""
        assert validate_spec(runnable).warnings == []


class TestTheRunGate:
    def test_it_passes_a_confirmed_spec(self, runnable: dict[str, Any]) -> None:
        assert_runnable(runnable)

    def test_it_blocks_an_unconfirmed_assumption_and_says_which(self, spec: dict[str, Any]) -> None:
        with pytest.raises(SpecNotRunnable) as caught:
            assert_runnable(spec)
        assert "5x" in str(caught.value)

    def test_it_blocks_an_invalid_spec(self) -> None:
        with pytest.raises(SpecNotRunnable, match="not valid"):
            assert_runnable({"name": "broken"})

    def test_warnings_do_not_block(self, runnable: dict[str, Any]) -> None:
        """Ignoring funding is the trader's choice, as long as the card says so."""
        runnable["costs"]["funding"] = "ignore"
        runnable["exit"]["any"] = [{"stop_loss_pct": 3}]

        result = validate_spec(runnable)
        assert result.warnings
        assert_runnable(runnable)


class TestShape:
    def test_a_missing_required_field_is_rejected(self, runnable: dict[str, Any]) -> None:
        del runnable["position"]
        assert not validate_spec(runnable).is_valid

    def test_direction_is_required(self, runnable: dict[str, Any]) -> None:
        """Perps are symmetric; defaulting to long would hide real risk."""
        del runnable["direction"]
        result = validate_spec(runnable)
        assert not result.is_valid
        assert any("direction" in str(p) for p in result.problems)

    def test_an_equity_segment_is_no_longer_accepted(self, runnable: dict[str, Any]) -> None:
        runnable["costs"]["fees"] = "equity_delivery"
        assert not validate_spec(runnable).is_valid

    def test_an_unknown_venue_is_rejected(self, runnable: dict[str, Any]) -> None:
        runnable["venue"] = "NSE"
        assert not validate_spec(runnable).is_valid

    def test_problem_paths_point_at_the_offending_line(self, runnable: dict[str, Any]) -> None:
        runnable["entry"]["all"][1]["op"] = "nonsense"
        result = validate_spec(runnable)
        assert any(p.path.startswith("entry.all[1]") for p in result.problems)

    def test_a_non_object_spec_does_not_crash_the_validator(self) -> None:
        assert not validate_spec("not a spec").is_valid
        assert not validate_spec(None).is_valid


class TestMeaning:
    """Rules that span fields, which a JSON Schema cannot express."""

    def test_a_stop_beyond_liquidation_is_rejected(self, runnable: dict[str, Any]) -> None:
        """The trap: at 20x, liquidation is ~5% away, so a 10% stop never fires.

        Left alone this produces a backtest of a strategy the trader does not
        have - every "stopped out" trade was really a liquidation.
        """
        runnable["position"]["leverage"] = 20
        runnable["exit"]["any"] = [{"stop_loss_pct": 10}]

        result = validate_spec(runnable)
        assert not result.is_valid
        assert any("past liquidation" in p.message for p in result.problems)

    def test_a_stop_inside_liquidation_is_fine(self, runnable: dict[str, Any]) -> None:
        # 5x -> liquidation about 20% away; a 3% stop fires long before it.
        runnable["position"]["leverage"] = 5
        assert validate_spec(runnable).is_valid

    def test_cross_margin_is_rejected_because_it_is_not_modelled(
        self, runnable: dict[str, Any]
    ) -> None:
        runnable["position"]["margin_mode"] = "cross"
        result = validate_spec(runnable)
        assert not result.is_valid
        assert any("Cross margin" in p.message for p in result.problems)

    def test_vwap_on_a_daily_bar_is_rejected(self, runnable: dict[str, Any]) -> None:
        runnable["timeframe"] = "1d"
        runnable["entry"]["all"][0]["right"] = {"indicator": "vwap"}
        result = validate_spec(runnable)
        assert not result.is_valid
        assert any("VWAP" in p.message for p in result.problems)

    def test_vwap_is_fine_on_an_hourly_bar(self, runnable: dict[str, Any]) -> None:
        runnable["entry"]["all"][0]["right"] = {"indicator": "vwap"}
        assert validate_spec(runnable).is_valid

    def test_risk_sizing_without_a_stop_is_rejected(self, runnable: dict[str, Any]) -> None:
        runnable["sizing"] = {"type": "risk_per_trade", "percent": 1}
        runnable["exit"]["any"] = [{"max_holding_hours": 72}]
        result = validate_spec(runnable)
        assert not result.is_valid
        assert any("stop" in p.message for p in result.problems)

    def test_risk_sizing_accepts_an_atr_stop(self, runnable: dict[str, Any]) -> None:
        runnable["sizing"] = {"type": "risk_per_trade", "percent": 1}
        runnable["exit"]["any"] = [{"stop_loss_atr": 2, "atr_period": 14}]
        assert validate_spec(runnable).is_valid

    def test_a_funding_exit_needs_funding_to_be_modelled(self, runnable: dict[str, Any]) -> None:
        runnable["costs"]["funding"] = "ignore"
        result = validate_spec(runnable)
        assert not result.is_valid
        assert any("could never fire" in p.message for p in result.problems)

    def test_a_value_cannot_cross_itself(self, runnable: dict[str, Any]) -> None:
        runnable["entry"]["all"][0] = {
            "left": {"price": "close"},
            "op": "crosses_above",
            "right": {"price": "close"},
        }
        result = validate_spec(runnable)
        assert not result.is_valid
        assert any("cross itself" in p.message for p in result.problems)


class TestWarnings:
    def test_ignoring_funding_is_allowed_but_flagged(self, runnable: dict[str, Any]) -> None:
        runnable["costs"]["funding"] = "ignore"
        runnable["exit"]["any"] = [{"stop_loss_pct": 3}]

        result = validate_spec(runnable)
        assert result.is_valid
        assert any("largest cost" in w.message for w in result.warnings)

    def test_a_fixed_funding_rate_is_flagged_as_a_what_if(self, runnable: dict[str, Any]) -> None:
        runnable["costs"]["funding"] = {"fixed_rate_per_interval": 0.0001}
        result = validate_spec(runnable)
        assert any("what-if" in w.message for w in result.warnings)

    def test_high_leverage_is_flagged(self, runnable: dict[str, Any]) -> None:
        runnable["position"]["leverage"] = 50
        runnable["exit"]["any"] = [{"stop_loss_pct": 1}]

        result = validate_spec(runnable)
        assert result.is_valid
        assert any("liquidation" in w.message for w in result.warnings)

    def test_having_no_stop_at_all_is_flagged(self, runnable: dict[str, Any]) -> None:
        runnable["exit"]["any"] = [{"max_holding_hours": 72}]
        result = validate_spec(runnable)
        assert any("liquidation" in w.message for w in result.warnings)


class TestSchemaIsShared:
    def test_the_schema_loads_from_packages_schemas(self) -> None:
        schema = load_schema()
        assert schema["$id"].endswith("strategy_spec.v1.json")
        assert "venue" in schema["properties"]

    def test_every_indicator_the_schema_offers_is_named(self) -> None:
        schema = load_schema()
        names: set[str] = set()
        for branch in schema["$defs"]["indicatorOperand"]["oneOf"]:
            indicator = branch["properties"]["indicator"]
            names.update(indicator.get("enum", []))
            if "const" in indicator:
                names.add(indicator["const"])

        assert {"sma", "ema", "rsi", "macd", "bollinger", "vwap", "atr"} <= names
