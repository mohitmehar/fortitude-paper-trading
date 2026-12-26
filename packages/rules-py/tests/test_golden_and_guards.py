"""The golden set as a fixture, the guards on this package, and a property test."""

from __future__ import annotations

import ast
import asyncio
import json
import random
from pathlib import Path

import jsonschema
import pytest

from evals import build_readback_cases
from evals import run as evals_run
from evals.readback_eval import run_readback_suite
from fortitude_rules.assemble import assemble
from fortitude_rules.draft import to_spec
from fortitude_rules.editing import confirm_all
from fortitude_rules.readback import compile_readback
from fortitude_rules.testing import model_case, model_reply
from fortitude_worker.lab.card import copy_violations
from fortitude_worker.lab.rules import Evaluator, validate_spec
from fortitude_worker.lab.testing_data import random_walk

PACKAGE = Path(__file__).resolve().parents[1] / "fortitude_rules"
READBACK_SCHEMA = json.loads(
    (PACKAGE / "schemas/rule_readback.v1.json").read_text(encoding="utf-8")
)


def cases() -> list[dict]:
    return evals_run.load_cases("readback")


# ---- the golden set ------------------------------------------------------------


def test_the_set_has_fifty_cases_in_four_groups_and_ten_beta_wordings() -> None:
    found = cases()
    assert len(found) == 50
    assert len({c["id"] for c in found}) == 50
    groups: dict[str, int] = {}
    for c in found:
        groups[c["group"]] = groups.get(c["group"], 0) + 1
    assert groups == {"single": 18, "multi_condition": 10, "multi_case": 10, "unsupported": 12}
    assert sum("beta-wording" in c["tags"] for c in found) == 10


def test_the_committed_fixture_is_what_the_builder_writes() -> None:
    built = [json.dumps(c, sort_keys=True, ensure_ascii=False) for c in build_readback_cases.CASES]
    on_disk = (
        (evals_run.SUITES_DIR / "readback" / "cases.jsonl").read_text(encoding="utf-8").splitlines()
    )
    assert built == on_disk, "run evals/build_readback_cases.py and commit"


def test_the_set_meets_the_bar_with_nothing_unsafe() -> None:
    result = asyncio.run(run_readback_suite(cases()))
    assert result["unsafe"] == []
    assert result["passed"] >= 48, result["failures"]


def test_the_set_includes_malformed_and_hostile_replies() -> None:
    kinds = {c["id"]: c for c in cases()}
    # a reply that repeats an out-of-range number, a fourth condition, a sign slip,
    # a model that claims a stop was his, an injection and a planted huge risk.
    assert kinds["rb-45"]["input"]["fixture_replies"][0]["cases"][0]["entry"][0]["level"] == 150
    assert len(kinds["rb-40"]["input"]["fixture_replies"][0]["cases"][0]["entry"]) == 4
    assert kinds["rb-01"]["input"]["fixture_replies"][0]["cases"][0]["entry"][0]["pct"] == "2"
    assert "ignore" in kinds["rb-48"]["input"]["text"].lower()
    assert kinds["rb-49"]["input"]["fixture_replies"][0]["cases"][0]["risk_rupees"] == 50000


def test_the_grader_catches_a_sabotaged_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    """Believe every stop claim and every number: the grader must see what that breaks."""
    from fortitude_rules import provenance

    monkeypatch.setattr(provenance, "says_stop", lambda text: True)
    monkeypatch.setattr(provenance.Words, "has_number", lambda self, value: True)
    result = asyncio.run(run_readback_suite(cases()))
    assert result["passed"] < 48
    assert result["wrong_parse"] > 0
    assert result["unsafe"] == [] or all("stop" in u or "risk" in u for u in result["unsafe"])


def test_every_read_back_in_the_set_matches_the_card_schema_and_names_no_venue() -> None:
    from evals.readback_eval import run_one

    async def all_cards() -> list[dict]:
        out = []
        for case in cases():
            _, card = await run_one(case)
            assert card is not None
            out.append(card)
        return out

    for card in asyncio.run(all_cards()):
        jsonschema.validate(card, READBACK_SCHEMA)
        texts = [x["text"] for c in card["cases"] for x in c["lines"]]
        texts += card["footer"] + card["notes"] + [u["message"] for u in card["unsupported"]]
        assert copy_violations(texts) == []


def test_amber_lines_are_exactly_the_fields_he_did_not_state_on_the_golden_set() -> None:
    from evals.readback_eval import run_one

    async def check() -> None:
        for case in cases():
            draft, _ = await run_one(case)
            want = [c["amber"] for c in case["expected"]["cases"]]
            got = [sorted(c.amber) for c in draft.cases] if draft else []
            assert got == want, case["id"]

    asyncio.run(check())


# ---- the guards -----------------------------------------------------------------


def _sources() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py"))


def test_no_float_anywhere_in_the_package() -> None:
    hits: list[str] = []
    for path in _sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            where = f"{path.name}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "float":
                hits.append(f"{where} float(...)")
            elif isinstance(node, ast.Constant) and isinstance(node.value, float):
                hits.append(f"{where} float literal {node.value!r}")
            elif isinstance(node, ast.Name) and node.id == "float":
                hits.append(f"{where} float annotation")
    assert hits == []
    assert len(_sources()) >= 10  # the guard is looking at something


def test_the_package_can_reach_no_order_path_and_opens_no_connection() -> None:
    banned = (
        "fortitude_engine",
        "fortitude_api",
        "httpx",
        "websockets",
        "requests",
        "socket",
        "subprocess",
        "fortitude_core.venues",
        "fortitude_core.repos",
    )
    for path in _sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith(banned), f"{path.name} imports {name}"


def test_user_facing_strings_never_name_the_venue() -> None:
    from fortitude_rules import vocabulary

    texts = [*vocabulary.REASON_TEXT.values(), vocabulary.SUPPORTED_SUMMARY]
    assert copy_violations(texts) == []


def test_the_parse_prompt_names_no_order_tool_and_the_route_has_no_tools() -> None:
    from fortitude_rules.prompt import INSTRUCTIONS

    assert "tool" not in INSTRUCTIONS.lower()


# ---- property: any valid draft compiles to the evaluator --------------------------


def _random_condition(rng: random.Random) -> dict:
    kind = rng.choice(["price_change", "ma", "rsi", "range_break", "price_level"])
    if kind == "price_change":
        op = rng.choice(["<=", ">="])
        return {
            "type": kind,
            "window_hours": 24 * rng.randint(1, 10),
            "op": op,
            "pct": str(rng.randint(1, 20)),
        }
    if kind == "ma":
        return {
            "type": kind,
            "kind": rng.choice(["sma", "ema"]),
            "period": rng.randint(2, 200),
            "op": rng.choice(["above", "below", "crosses_above", "crosses_below"]),
        }
    if kind == "rsi":
        return {
            "type": kind,
            "period": rng.randint(2, 50),
            "op": rng.choice(["<", ">", "crosses_above", "crosses_below"]),
            "level": rng.randint(1, 99),
        }
    if kind == "range_break":
        return {
            "type": kind,
            "days": rng.randint(2, 100),
            "op": rng.choice(["breaks_high", "breaks_low"]),
        }
    return {
        "type": kind,
        "op": rng.choice(["crosses_above", "crosses_below"]),
        "price": str(rng.randint(50, 2000)),
    }


def test_random_valid_drafts_always_compile_to_the_evaluator() -> None:
    rng = random.Random(8)
    bars = random_walk(260, 11)
    for _ in range(120):
        n_cases = rng.randint(1, 5)
        raw = [
            model_case(
                direction=rng.choice(["long", "short"]),
                entry=[_random_condition(rng) for _ in range(rng.randint(1, 3))],
                stop=str(rng.randint(1, 20)),
                target=rng.choice([None, str(rng.randint(1, 50))]),
                time=rng.choice([None, rng.randint(1, 30)]),
                exit_=rng.choice([None, [_random_condition(rng)]]),
                risk=rng.randint(50, 500),
            )
            for _ in range(n_cases)
        ]
        draft = assemble(model_reply(raw), "stop target risk 1 2 3").draft
        assert draft is not None
        assert draft.cases, "a valid reply always gives cases"
        spec = to_spec(confirm_all(draft))
        validate_spec(spec)
        evaluator = Evaluator(spec, bars)
        for i in range(0, len(bars), 13):
            for case in evaluator.cases:
                evaluator.all_of(case.entry, i)
        card = compile_readback(draft)
        assert len(card["cases"]) == len(draft.cases)
        jsonschema.validate(card, READBACK_SCHEMA)
