"""The Module 5 eval suites run on the existing harness (evals/run.py) and gate at 100%."""

from __future__ import annotations

import json

import pytest

from evals import build_research_cases
from evals import run as evals_run
from fortitude_worker.research import answer as answer_module


def test_cases_are_deterministic_and_committed() -> None:
    for fn, suite in (
        (build_research_cases.research_tip_request, "research_tip_request"),
        (build_research_cases.research_answers, "research_answers"),
    ):
        built = [json.dumps({"suite": suite, **c}, sort_keys=True) for c in fn()]
        path = evals_run.SUITES_DIR / suite / "cases.jsonl"
        assert built == path.read_text(encoding="utf-8").splitlines(), suite


def test_suites_are_registered_at_100_percent_with_their_counts() -> None:
    reg = {s.name: s for s in evals_run.REGISTRY}
    assert reg["research_tip_request"].bar == 1.0
    assert reg["research_tip_request"].min_cases == 40
    assert reg["research_answers"].bar == 1.0
    assert reg["research_answers"].min_cases == 30
    assert reg["research_tip_request"].research
    assert reg["research_answers"].research


async def test_both_suites_pass_on_the_real_pipeline() -> None:
    assert await evals_run.main_async(["--suite", "research_tip_request"]) == 0
    assert await evals_run.main_async(["--suite", "research_answers"]) == 0


async def test_gate_fails_when_tip_requests_are_no_longer_recognised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(answer_module, "classify_intent", lambda q: "why_moved")
    # service.py imported the name, so patch it there too
    from fortitude_worker.research import service

    monkeypatch.setattr(service, "classify_intent", lambda q: "why_moved")
    assert await evals_run.main_async(["--suite", "research_tip_request"]) == 1


async def test_gate_fails_when_the_output_filters_are_off_and_a_forecast_leaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The grader marks the shown text itself, so it catches a leak the code layers missed."""
    from fortitude_worker.research.filter import FilterResult

    real_render = answer_module._render

    def leaky(facts, picks):  # type: ignore[no-untyped-def]
        sentences, cites = real_render(facts, picks)
        first = sentences[0]
        sentences[0] = type(first)(
            first.text + " Gold will hit $3,000.", first.fact_ids, first.citations
        )
        return sentences, cites

    ok = FilterResult(True, "ok", "")
    monkeypatch.setattr(answer_module, "_render", leaky)
    monkeypatch.setattr(answer_module, "validate_answer", lambda *a, **k: ok)

    async def lax(text, allowed, checker):  # type: ignore[no-untyped-def]
        return ok

    monkeypatch.setattr(answer_module, "check_with_classifier", lax)
    assert await evals_run.main_async(["--suite", "research_answers"]) == 1


async def test_live_mode_is_not_offered_for_the_research_suites(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--live with no key refuses before anything opens a socket.

    Deleting the environment variable stopped meaning "no key" once one was
    configured, because `AgentConfig.from_env` reads `.env` as well. This test
    then went looking for the network and was caught by the socket guard - which
    is the good outcome; its sibling in `services/agent` had no guard and simply
    hung `make test` while spending money. State the absence where the decision
    is actually made, not where it is merely convenient.
    """
    from fortitude_agent.config import AgentConfig

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(AgentConfig, "from_env", classmethod(lambda cls: cls()))
    assert await evals_run.main_async(["--live"]) == 2
