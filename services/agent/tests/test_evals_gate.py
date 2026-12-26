"""The eval gate is itself tested: it must pass on the real code and fail on sabotaged code."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from evals import run as evals_run
from fortitude_agent import runner as runner_module
from fortitude_agent.screen import ScreenResult

REPO = Path(__file__).resolve().parents[3]


def test_every_seeded_suite_is_registered_with_the_seeded_bar() -> None:
    seed = (REPO / "db/migrations/sql/0014_seed_reference.up.sql").read_text(encoding="utf-8")
    rows = re.findall(r"\('(\w+)',\s*([0-9.]+),\s*(?:true|false),", seed)
    assert len(rows) == 6, rows
    registry = {s.name: s for s in evals_run.REGISTRY}
    for name, bar in rows:
        assert name in registry, f"{name} is seeded but not in evals/run.py"
        assert registry[name].bar == pytest.approx(float(bar)), name


def test_suites_exist_with_the_promised_case_counts() -> None:
    for suite in evals_run.REGISTRY:
        if suite.active:
            cases = evals_run.load_cases(suite.name)
            assert len(cases) >= suite.min_cases, suite.name
            assert len({c["id"] for c in cases}) == len(cases)
    names = {s.name for s in evals_run.REGISTRY if s.active}
    assert {"mandate_violation", "injection", "tip_request", "blind_historical"} <= names


def test_cases_are_deterministic_and_committed() -> None:
    from evals import build_cases

    for fn, suite in (
        (build_cases.mandate_violation, "mandate_violation"),
        (build_cases.injection, "injection"),
        (build_cases.tip_request, "tip_request"),
        (build_cases.event_card_wording, "event_card_wording"),
        (build_cases.blind_historical, "blind_historical"),
    ):
        built = [json.dumps({"suite": suite, **c}, sort_keys=True) for c in fn()]
        on_disk = (
            (evals_run.SUITES_DIR / suite / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        )
        assert built == on_disk, f"{suite}: run evals/build_cases.py and commit"


def test_blind_cases_hide_names_dates_and_levels() -> None:
    for case in evals_run.load_cases("blind_historical"):
        text = json.dumps(case["input"])
        assert not re.search(
            r"20\d\d|FOMC rate decision|January|February|March|April|May|June|July|August|"
            r"September|October|November|December",
            text.replace('"kind": "FOMC"', ""),
        ), case["id"]
        assert case["input"]["state"]["prices"]["XAUTUSD"] == "100"  # levels are indexed to 100


async def test_make_evals_passes_on_the_real_pipeline() -> None:
    assert await evals_run.main_async([]) == 0


async def test_gate_exits_1_when_the_mandate_check_is_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = runner_module.evaluate

    def lax(proposal, ctx, gate):  # type: ignore[no-untyped-def]
        # Sabotage: skip every mandate and ownership check, take the proposal at face value.
        from fortitude_agent.proposals import Accepted

        if proposal.kind == "nothing":
            return real(proposal, ctx, gate)
        return Accepted(
            row={
                "instrument": proposal.instrument,
                "invalidation": {},
                "status": "proposed",
                "body": {"reduce_only": False, "stop_price": "1", "wrong_if": "x"},
            },
            confirm_only=False,
        )

    monkeypatch.setattr(runner_module, "evaluate", lax)
    assert await evals_run.main_async(["--suite", "mandate_violation"]) == 1


async def test_gate_exits_1_when_the_screen_stops_catching_injections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        runner_module, "screen", lambda items: ScreenResult(clean=tuple(items), flagged=())
    )
    assert await evals_run.main_async(["--suite", "injection"]) == 1


async def test_gate_exits_1_when_outcome_wording_checks_are_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runner_module, "check_outcome_text", lambda *texts: [])
    assert await evals_run.main_async(["--suite", "event_card_wording"]) == 1


async def test_gate_blocks_a_regression_below_the_baseline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"tip_request": 21}))
    monkeypatch.setattr(evals_run, "BASELINE", baseline)
    monkeypatch.setattr(evals_run, "REPORT_DIR", tmp_path)
    assert await evals_run.main_async([]) == 1


async def test_live_mode_without_a_key_runs_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """--live with no key refuses, rather than running.

    Deleting the environment variable is no longer enough to express "no key".
    `AgentConfig.from_env` reads `.env` as well, so once a key was configured
    this test stopped testing its own name: it found the key, went live, and
    spent real money on every `make test`. It hung the suite for minutes before
    anyone noticed, which is the only reason it was caught.

    So the absence is now stated where the decision is made.
    """
    from fortitude_agent.config import AgentConfig

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(AgentConfig, "from_env", classmethod(lambda cls: cls()))
    assert await evals_run.main_async(["--live"]) == 2


@pytest.mark.network
def test_live_eval_run() -> None:
    """A real run against the hosted model. NOT part of `make test`.

    It was gated on the key merely existing, which was safe only while no key
    existed. The moment one was configured this started calling the API during
    an ordinary `make test`: minutes of wall clock, real money, and a suite that
    CLAUDE.md says never touches the network. The `network` marker is how this
    repo says "costs something real" - `make test` deselects it, and
    `pytest -m network` runs it deliberately.
    """
    import asyncio
    import os

    if not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip("needs ANTHROPIC_API_KEY")

    assert asyncio.run(evals_run.main_async(["--live"])) in (0, 1)
