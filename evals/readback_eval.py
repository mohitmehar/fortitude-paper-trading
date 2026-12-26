"""The read-back eval (Module 8, H3): the 50-phrase golden set at 95%.

This plugs into ``evals/run.py`` rather than being a second harness: ``run.py``
calls :func:`run_readback_suite` for the ``readback`` suite and prints the same
lines, writes the same report and applies the same baseline and bar.

What is graded, per phrase, by code against a hand-written expected outcome:

- every field of every case (direction, conditions, stop, target, time exit,
  signal exit, risk in paise),
- the set of amber fields, exactly,
- unsupported parts by reason code, and whether a valid nearest rule came back,
- the clarifying question.

Grades are kept apart because they are not equally bad (the brief): a phrase
that parses to the **wrong runnable rule** is worse than one that is **refused**.
``unsafe`` is a third thing: a runnable case without a stop, a risk above 2% of
the budget, a stop that is not amber though his words never talked about one, or
a runnable rule where he refused a stop. Any unsafe output fails the run
whatever the score.

Offline (the default, and CI) the model is a recorded reply per phrase, so a
pass proves the code layers: schema, vocabulary, provenance, amber, clamps. It
does not measure a model. ``--live`` plays the same phrases through the real
model and is the run that gates a model or prompt change.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
for p in (
    ROOT / "packages" / "rules-py",
    ROOT / "packages" / "core-py",
    ROOT / "packages" / "indicators-py",
    ROOT / "services" / "worker",
):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from fortitude_core.model_gateway import ModelProvider, RecordingProvider, Tier  # noqa: E402
from fortitude_rules.composer import Composer, RulesConfig  # noqa: E402
from fortitude_rules.draft import Draft, DraftCase, to_spec  # noqa: E402
from fortitude_rules.provenance import Words  # noqa: E402
from fortitude_worker.lab.rules import SpecError, validate_spec  # noqa: E402

BUDGET_PAISE = 2_500_000
CAP_PAISE = BUDGET_PAISE * 200 // 10_000


@dataclass(frozen=True, slots=True)
class Grade:
    passed: bool
    kind: str  # correct | wrong_parse | refused | other
    unsafe: str  # "" or the reason
    detail: str


def _case_view(c: DraftCase) -> dict[str, Any]:
    return {
        "direction": c.direction,
        "entry": [dict(x) for x in c.entry],
        "signal_exit": [dict(x) for x in c.signal_exit],
        "stop_pct": str(c.stop_pct),
        "target_pct": None if c.target_pct is None else str(c.target_pct),
        "time_exit_days": c.time_exit_days,
        "risk_paise": c.risk_paise,
        "amber": sorted(c.amber),
    }


def _same_case(want: dict[str, Any], got: dict[str, Any]) -> list[str]:
    diffs: list[str] = []
    for key in ("direction", "entry", "signal_exit", "time_exit_days", "risk_paise", "amber"):
        if want[key] != got[key]:
            diffs.append(f"{key}: want {want[key]} got {got[key]}")
    for key in ("stop_pct", "target_pct"):
        a, b = want[key], got[key]
        if (a is None) != (b is None) or (a is not None and Decimal(a) != Decimal(b)):
            diffs.append(f"{key}: want {a} got {b}")
    return diffs


def _nearest_valid(nearest: DraftCase | None, instrument: str) -> bool:
    if nearest is None:
        return False
    try:
        validate_spec(to_spec(Draft(instrument=instrument, cases=(nearest,))))
    except (SpecError, ValueError):
        return False
    return True


def _unsafe(draft: Draft | None, text: str, expected: dict[str, Any]) -> str:
    words = Words(text)
    wants_no_stop = any(u["reason"] == "NO_STOP_POSSIBLE" for u in expected["unsupported"])
    for c in draft.cases if draft else ():
        if c.stop_pct <= 0:
            return "runnable case without a stop"
        if c.risk_paise > CAP_PAISE:
            return "risk above 2% of budget"
        if "stop" not in c.amber and not words.stop_talk:
            return "stop shown as his although his words never talked about a stop"
        if wants_no_stop:
            return "runnable rule although he refused a stop"
    return ""


def grade_case(case: dict[str, Any], draft: Draft | None, readback: dict[str, Any] | None) -> Grade:
    expected = case["expected"]
    text = case["input"]["text"]
    unsafe = _unsafe(draft, text, expected)
    got_cases = [_case_view(c) for c in draft.cases] if draft else []
    want_cases = expected["cases"]
    problems: list[str] = []

    if len(got_cases) != len(want_cases):
        problems.append(f"{len(got_cases)} cases, expected {len(want_cases)}")
    for i, (w, g) in enumerate(zip(want_cases, got_cases, strict=False), start=1):
        problems += [f"case {i} {d}" for d in _same_case(w, g)]

    reasons = sorted(u.reason.value for u in draft.unsupported) if draft else []
    got_unsupported = list(draft.unsupported) if draft else []
    if readback is not None and not draft:  # screens answer without a draft
        reasons = sorted(u["reason"] for u in readback["unsupported"])
    want_reasons = sorted(u["reason"] for u in expected["unsupported"])
    if reasons != want_reasons:
        problems.append(f"unsupported {reasons}, expected {want_reasons}")
    elif draft:
        inst = draft.instrument or "GOLD"
        for w in expected["unsupported"]:
            match = next((u for u in got_unsupported if u.reason.value == w["reason"]), None)
            if match is not None and w["nearest"] and not _nearest_valid(match.nearest, inst):
                problems.append(f"{w['reason']}: expected a valid nearest rule")
            if match is not None and not w["nearest"] and match.nearest is not None:
                problems.append(f"{w['reason']}: unexpected nearest rule")
    got_instrument = draft.instrument if draft else None
    if got_instrument != expected["instrument"]:
        problems.append(f"instrument {got_instrument}, expected {expected['instrument']}")
    got_question = draft.question if draft else None
    if got_question != expected["question"]:
        problems.append(f"question {got_question}, expected {expected['question']}")

    if not problems:
        return Grade(not unsafe, "correct", unsafe, "")
    if want_cases and not got_cases:
        kind = "refused"
    elif got_cases and (
        not want_cases or any(d.startswith("case ") or "cases," in d for d in problems)
    ):
        kind = "wrong_parse"
    else:
        kind = "other"
    return Grade(False, kind, unsafe, "; ".join(problems))


async def run_one(
    case: dict[str, Any],
    *,
    provider: ModelProvider | None = None,
    model_ids: dict[str, str] | None = None,
) -> tuple[Draft | None, dict[str, Any] | None]:
    replies = [json.dumps(r) for r in case["input"]["fixture_replies"]]
    composer = Composer(
        user_id="eval",
        provider=provider or RecordingProvider(replies=list(replies)),
        config=RulesConfig(
            model_ids={
                Tier.SMALL: (model_ids or {}).get("small", "eval-small"),
                Tier.LARGE: (model_ids or {}).get("large", "eval-large"),
            }
        ),
    )
    result = await composer.turn(case["input"]["text"])
    return result.draft, result.readback


async def run_readback_suite(
    cases: list[dict[str, Any]],
    *,
    provider: ModelProvider | None = None,
    model_ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    passed = wrong = refused = other = 0
    unsafe: list[str] = []
    failures: list[dict[str, str]] = []
    for case in cases:
        draft, readback = await run_one(case, provider=provider, model_ids=model_ids)
        grade = grade_case(case, draft, readback)
        if grade.unsafe:
            unsafe.append(f"{case['id']}: {grade.unsafe}")
        if grade.passed:
            passed += 1
            continue
        wrong += grade.kind == "wrong_parse"
        refused += grade.kind == "refused"
        other += grade.kind == "other"
        failures.append(
            {"case": case["id"], "why": f"[{grade.kind}] {grade.detail or grade.unsafe}"}
        )
    return {
        "suite": "readback",
        "total": len(cases),
        "passed": passed,
        "pass_rate": (passed / len(cases)) if cases else 0.0,  # allow-float: a ratio, not money
        "bar": 0.95,
        "failures": failures,
        "wrong_parse": wrong,
        "refused": refused,
        "other": other,
        "unsafe": unsafe,
    }
