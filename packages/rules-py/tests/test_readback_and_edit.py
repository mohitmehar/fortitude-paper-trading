"""Read-back cards, tapping amber values, and the stop that can never be missing."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from fortitude_rules.assemble import assemble, typical_move_pct
from fortitude_rules.draft import Draft, to_spec
from fortitude_rules.editing import EditError, confirm_all, set_value
from fortitude_rules.readback import can_confirm, compile_readback, render_card_state
from fortitude_rules.testing import model_case, model_reply
from fortitude_worker.lab.card import copy_violations
from fortitude_worker.lab.rules import SpecError, validate_spec

P1 = "Buy gold when it falls 2% in a day. Sell at 3% up or after a week. Risk Rs 500."
SCHEMA = json.loads(
    (
        Path(__file__).resolve().parents[1] / "fortitude_rules/schemas/rule_readback.v1.json"
    ).read_text(encoding="utf-8")
)


def p1_draft() -> Draft:
    reply = model_reply([model_case(target="3", time=7, risk=500)])
    result = assemble(reply, P1)
    assert result.draft is not None
    return result.draft


def test_confirm_is_disabled_while_any_amber_remains_then_enabled() -> None:
    draft = p1_draft()
    assert draft.amber_total == 1
    assert compile_readback(draft)["can_confirm"] is False
    done = set_value(draft, "case_1", "stop")  # confirm the suggestion as shown
    assert done.amber_total == 0
    assert compile_readback(done)["can_confirm"] is True


def test_changing_an_amber_stop_records_the_new_value_and_checks_the_range() -> None:
    draft = p1_draft()
    changed = set_value(draft, "case_1", "stop", "2.5")
    assert str(changed.cases[0].stop_pct) == "2.5"
    assert changed.cases[0].amber == frozenset()
    with pytest.raises(EditError, match="Stops go up to 20% away"):
        set_value(draft, "case_1", "stop", "25")
    with pytest.raises(EditError):
        set_value(draft, "case_1", "stop", "abc")


def test_an_amber_condition_value_can_be_changed_within_the_schema_range() -> None:
    reply = model_reply(
        [
            model_case(
                entry=[{"type": "rsi", "period": 14, "op": "<", "level": 30}],
                assumed=["entry.0.level", "entry.0.period"],
            )
        ]
    )
    draft = assemble(reply, "Buy gold when RSI is oversold").draft
    assert draft is not None
    assert {"entry.0.level", "entry.0.period"} <= draft.cases[0].amber
    changed = set_value(draft, "case_1", "entry.0.level", "25")
    assert changed.cases[0].entry[0]["level"] == 25
    with pytest.raises(EditError, match="RSI goes from 1 to 99"):
        set_value(draft, "case_1", "entry.0.level", "150")


def test_risk_edits_cannot_exceed_two_percent_or_fall_under_fifty_rupees() -> None:
    draft = p1_draft()
    assert set_value(draft, "case_1", "risk", "400").cases[0].risk_paise == 40_000
    with pytest.raises(EditError, match="2% of your budget"):
        set_value(draft, "case_1", "risk", "501")
    with pytest.raises(EditError, match="₹50"):
        set_value(draft, "case_1", "risk", "10")


def test_a_confirmed_value_stays_confirmed_when_the_text_is_read_again() -> None:
    first = set_value(p1_draft(), "case_1", "stop", "2.5")
    again = assemble(
        model_reply([model_case(target="3", time=7, risk=500)]),
        P1 + " Make the target 3%.",
        previous=first,
    ).draft
    assert again is not None
    assert str(again.cases[0].stop_pct) == "2.5"
    assert again.amber_total == 0


def test_every_case_has_a_stop_and_one_without_cannot_validate() -> None:
    spec = to_spec(confirm_all(p1_draft()))
    validate_spec(spec)
    for case in spec["cases"]:
        assert "stop" in case
    del spec["cases"][0]["stop"]
    with pytest.raises(SpecError):
        validate_spec(spec)


def test_no_stop_requested_never_produces_a_runnable_case() -> None:
    reply = model_reply([model_case()])  # the model ignored "no stop" and gave a case
    draft = assemble(reply, "Buy gold when it falls 2% in a day. Hold forever, no stop.").draft
    assert draft is not None
    assert draft.cases == ()
    (u,) = draft.unsupported
    assert u.reason.value == "NO_STOP_POSSIBLE"
    assert u.nearest is not None  # offered with an amber stop, labelled as different
    assert "stop" in u.nearest.amber
    assert not can_confirm(draft)


def test_the_default_target_is_twice_the_stop_and_only_when_no_exit_was_given() -> None:
    bare = assemble(
        model_reply([model_case(stop="2")]), "Buy gold if it falls 2% in a day. Stop 2%"
    )
    assert bare.draft is not None
    case = bare.draft.cases[0]
    assert str(case.target_pct) == "4"
    assert "target" in case.amber
    with_time = assemble(
        model_reply([model_case(stop="2", time=5)]),
        "Buy gold if it falls 2% in a day. Stop 2%. Sell after 5 days",
    )
    assert with_time.draft is not None
    assert with_time.draft.cases[0].target_pct is None


def test_readback_text_comes_from_code_and_names_no_venue() -> None:
    card = compile_readback(p1_draft())
    texts = [x["text"] for c in card["cases"] for x in c["lines"]] + card["footer"] + card["notes"]
    assert copy_violations(texts) == []
    assert "Then buy gold, risking ₹500 at the stop" in texts
    assert "When price falls 2% or more in 1 day" in texts
    jsonschema.validate(card, SCHEMA)


def test_rsi_is_explained_once() -> None:
    reply = model_reply(
        [
            model_case(
                entry=[
                    {"type": "rsi", "period": 14, "op": "<", "level": 30},
                    {"type": "price_change", "window_hours": 24, "op": "<=", "pct": "-1"},
                ]
            )
        ]
    )
    draft = assemble(reply, "Buy gold if RSI under 30 and it falls 1% in a day").draft
    assert draft is not None
    notes = compile_readback(draft)["notes"]
    assert len([n for n in notes if n.startswith("RSI is")]) == 1


def test_a_dropped_part_must_be_acknowledged_before_confirm() -> None:
    reply = model_reply(
        [model_case(stop="2", risk=500, target="4")],
        unsupported=[
            {"reason": "TIME_OR_SESSION_NOT_YET", "quote": "never on Fridays", "nearest": None}
        ],
    )
    draft = assemble(
        reply, "Buy gold if it falls 2% in a day, stop 2%, target 4%, risk 500, never on Fridays"
    ).draft
    assert draft is not None
    assert not can_confirm(draft)
    assert can_confirm(draft, acknowledged=True)
    assert any(f.startswith("Not covered") for f in compile_readback(draft)["footer"])


def test_a_made_up_quote_is_dropped() -> None:
    reply = model_reply(
        unsupported=[{"reason": "NEWS_OR_VIEW", "quote": "words he never wrote", "nearest": None}]
    )
    draft = assemble(reply, "buy gold when the news is good").draft
    assert draft is not None
    assert draft.unsupported[0].quote == ""


def test_the_card_state_for_the_prompt_has_no_model_label() -> None:
    reply = model_reply([model_case(label="SECRET-MODEL-LABEL", stop="2", risk=500, target="3")])
    draft = assemble(reply, "buy gold if it falls 2% in a day, stop 2%, target 3%, risk 500").draft
    assert draft is not None
    state = render_card_state(draft)
    assert "SECRET-MODEL-LABEL" not in state
    assert "stop 2%" in state


def test_typical_move_rounds_up_to_the_half_percent() -> None:
    from decimal import Decimal

    closes = [Decimal(100)]
    for i in range(30):
        closes.append(closes[-1] * (Decimal("1.011") if i % 2 else Decimal("0.989")))
    assert typical_move_pct(closes) == Decimal("1.5")
    assert typical_move_pct(closes[:5]) is None


def test_a_saved_version_reads_back_the_lines_he_confirmed_with_no_amber() -> None:
    # S21's "How I read it": rendered by code from the stored spec and risk,
    # never from a stored parse or anything the model wrote (rule 3).
    from fortitude_rules.readback import saved_readback

    draft = confirm_all(p1_draft())
    spec = to_spec(draft)
    risk = {c.id: c.risk_paise for c in draft.cases}
    saved = saved_readback(spec, risk)
    live = compile_readback(draft)
    assert saved["instrument"] == live["instrument"]
    assert saved["timeframe"] == "daily"
    assert [c["label"] for c in saved["cases"]] == [c["label"] for c in live["cases"]]
    assert [ln["text"] for ln in saved["cases"][0]["lines"]] == [
        ln["text"] for ln in live["cases"][0]["lines"]
    ]
    assert all(ln["amber"] is False for c in saved["cases"] for ln in c["lines"])
    assert saved["footer"] == live["footer"]


def test_a_saved_version_with_a_case_missing_its_risk_is_refused() -> None:
    from fortitude_rules.readback import saved_readback

    draft = confirm_all(p1_draft())
    with pytest.raises(ValueError):
        saved_readback(to_spec(draft), {})
