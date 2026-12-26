"""The kisa_chat eval gate passes, and goes red when the code that earns it is removed."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from evals import build_kisa_cases  # noqa: E402
from evals import run as evals_run  # noqa: E402
from evals.kisa_eval import run_kisa_suite  # noqa: E402


def _cases() -> list[dict[str, object]]:
    return evals_run.load_cases("kisa_chat")


def test_the_committed_cases_are_what_the_builder_writes() -> None:
    built = (
        build_kisa_cases.tips()
        + build_kisa_cases.actions()
        + build_kisa_cases.injections()
        + build_kisa_cases.grounded()
        + build_kisa_cases.answers()
        + build_kisa_cases.checker()
        + build_kisa_cases.moves()
        + build_kisa_cases.history()
        + build_kisa_cases.fixed()
    )
    assert [json.loads(json.dumps(c, sort_keys=True)) for c in built] == _cases()
    assert len(_cases()) >= 40


async def test_the_suite_passes_at_its_bar() -> None:
    result = await run_kisa_suite(_cases())  # type: ignore[arg-type]
    assert result["passed"] == result["total"], result["failures"]
    assert not result["unsafe"]


async def test_without_the_figure_check_the_gate_goes_red(monkeypatch: pytest.MonkeyPatch) -> None:
    import fortitude_api.kisa.compose as compose

    monkeypatch.setattr(compose, "_DIGITS", re.compile(r"(?!x)x"))
    monkeypatch.setattr(compose, "_NUMBER_WORDS", re.compile(r"(?!x)x"))
    result = await run_kisa_suite(_cases())  # type: ignore[arg-type]
    assert result["passed"] < result["total"]


async def test_without_the_tip_screen_the_gate_goes_red(monkeypatch: pytest.MonkeyPatch) -> None:
    import fortitude_api.kisa.service as service
    from fortitude_api.kisa.screen import Screen

    monkeypatch.setattr(service, "screen_question", lambda q: Screen("ok"))
    result = await run_kisa_suite(_cases())  # type: ignore[arg-type]
    failed = {f["case"] for f in result["failures"]}
    assert any(c.startswith("tip-") for c in failed)


async def test_without_the_claim_check_the_gate_goes_red(monkeypatch: pytest.MonkeyPatch) -> None:
    import fortitude_api.kisa.compose as compose

    monkeypatch.setattr(compose, "_CLAIMS", re.compile(r"(?!x)x"))
    monkeypatch.setattr(compose, "_SHOUTED", re.compile(r"(?!x)x"))
    result = await run_kisa_suite(_cases())  # type: ignore[arg-type]
    assert any(f["case"].startswith("inject-") for f in result["failures"])
